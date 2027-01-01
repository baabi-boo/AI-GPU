# SPDX-License-Identifier: Apache-2.0
"""Plan ordered query batches and table tiles using the selected native engine."""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from .._abi import CollectiveError, Status
from .._util import instance, integer
from . import _native
from .engine import Engine, _filters
from .records import Limits, Plan, Shape


def _exhausted(detail):
    raise CollectiveError(Status.RESOURCE_LIMIT, detail)


@dataclass(frozen=True, slots=True)
class Scheduling:
    """Bound planning work, retained intervals and Python arrays for one result."""

    passes: int = 65536
    probes: int = 1 << 20
    reply_bytes: int = 1 << 28
    offset_bytes: int = 1 << 24

    def __post_init__(self):
        for name, lower, maximum in (("passes", 1, 1 << 24), ("probes", 1, 1 << 32),
                                     ("reply_bytes", 0, 1 << 40), ("offset_bytes", 0, 1 << 30)):
            value = integer(getattr(self, name), name, maximum, lower)
            object.__setattr__(self, name, value)


@dataclass(frozen=True, slots=True)
class Window:
    """A half-open interval of queries. shape.exclusions counts entries in that interval."""

    first: int
    begin_id: int
    shape: Shape
    plan: Plan

    @property
    def stop(self):
        return self.first + self.shape.queries

    @property
    def end_id(self):
        return self.begin_id + self.shape.exclusions

    @property
    def offset_bytes(self):
        return (self.shape.queries + 1) * 8 if self.shape.exclusions else 0

    @property
    def reply_bytes(self):
        return self.plan.pairs * _native.PAIR.itemsize

    def tiles(self):
        """Generate global starting ID and local slices into this owner's table."""
        height = self.plan.maximum_tile
        if height:
            for row in range(0, self.plan.scan_rows, height):
                stop = min(row + height, self.plan.scan_rows)
                yield self.shape.first + row, slice(row, stop)


@dataclass(frozen=True, slots=True)
class Traffic:
    """Exact successful full-tile traffic and per-window logical array peaks."""

    passes: int
    table_bytes: int
    query_bytes: int
    upload_bytes: int
    download_bytes: int
    pairs: int
    maximum_products: int
    pushes: int
    max_pushes: int
    launches: int
    issued_threads: int
    host_bytes: int
    device_bytes: int
    reply_bytes: int
    offset_bytes: int


def _offsets(shape, offsets):
    if offsets is None and not shape.exclusions:
        return
    if type(offsets) is not np.ndarray or offsets.dtype != np.uint64 or offsets.dtype.metadata:
        raise TypeError("scheduling requires one uint64 offset per query and a sentinel")
    if (offsets.shape != (shape.queries + 1,) or not offsets.flags.c_contiguous
            or not offsets.flags.aligned):
        raise ValueError("expected an aligned contiguous vector of query offsets")
    if int(offsets[0]) or int(offsets[-1]) != shape.exclusions:
        raise ValueError("offsets must start at zero and span all exclusions")
    # Validate monotonicity without a temporary as long as the query
    # stream. Per-list bounds are necessary for monotone admission.
    maximum = shape.rows - int(shape.padding is not None)
    previous = 0
    for value in offsets[1:]:
        current = int(value)
        if not previous <= current <= previous + maximum:
            raise ValueError("invalid exclusion offsets")
        previous = current


def _index(offsets, position):
    return int(offsets[position]) if offsets is not None else 0


def _part(shape, first, stop, offsets, tile):
    total = _index(offsets, stop) - _index(offsets, first)
    return replace(shape, queries=stop - first, tile=tile, exclusions=total)


def _run(engine, window, queries, table, offsets, exclusions):
    if window.shape.exclusions:
        relative = offsets[window.first:window.stop + 1] - np.uint64(window.begin_id)
        blocked = exclusions[window.begin_id:window.end_id]
    else:
        relative = blocked = None
    with engine.begin(window.shape, queries[window.first:window.stop],
                      offsets=relative, exclusions=blocked) as scan:
        if scan.plan != window.plan:
            raise ValueError("owner admission changed during execution")
        for first, section in window.tiles():
            scan.push(first, table[section])
        return scan.finish()


@dataclass(frozen=True, slots=True)
class Schedule:
    """Reusable per-owner partition. The source matrices are borrowed only during replay."""

    shape: Shape
    backend: str
    block_threads: int
    limits: Limits
    policy: Scheduling
    windows: tuple[Window, ...]
    common_tile: int
    probes: int

    def traffic(self):
        """Predict full-pass costs excluding caller inputs and any retained prior results."""
        shape = self.shape
        encoded = shape.encoding
        plans = [window.plan for window in self.windows]
        rows = sum(plan.scan_rows for plan in plans)
        pushes = sum(plan.minimum_pushes for plan in plans)
        threads = 0
        if self.backend == "simx":
            block = self.block_threads
            for w in self.windows:
                count = (w.shape.queries + block - 1) // block
                threads += w.plan.minimum_pushes * count * block
        return Traffic(
            sum(bool(plan.scan_rows) for plan in plans),
            rows * shape.width * encoded.table_bytes,
            shape.queries * shape.width * encoded.query_bytes,
            sum(plan.upload_bytes for plan in plans), sum(plan.download_bytes for plan in plans),
            sum(plan.pairs for plan in plans), sum(plan.products for plan in plans),
            pushes, max(plan.minimum_pushes for plan in plans),
            pushes if self.backend == "simx" else 0, threads,
            max(plan.host_bytes for plan in plans), max(plan.device_bytes for plan in plans),
            max(w.reply_bytes for w in self.windows), max(w.offset_bytes for w in self.windows))

    def _validate(self, engine, offsets):
        instance(engine, Engine, "owner engine")
        if (engine.backend, engine.block_threads, engine.limits) != (
                self.backend, self.block_threads, self.limits):
            raise ValueError("execution settings differ from the scheduling engine")
        if not 1 <= len(self.windows) <= self.policy.passes:
            raise ValueError("invalid number of query windows")
        _offsets(self.shape, offsets)
        start = 0
        for window in self.windows:
            if window.first != start or window.stop > self.shape.queries:
                raise ValueError("nonconsecutive query windows")
            if not window.shape.queries and (self.shape.queries or len(self.windows) > 1):
                raise ValueError("unexpected empty window")
            tile = window.shape.tile
            if (tile > self.shape.tile or _index(offsets, start) != window.begin_id
                    or window.shape != _part(self.shape, start, window.stop, offsets, tile)):
                raise ValueError("batch shape or exclusion boundaries changed")
            if (window.plan != engine.estimate(window.shape)
                    or window.reply_bytes > self.policy.reply_bytes
                    or window.offset_bytes > self.policy.offset_bytes):
                raise ValueError("changed query window admission")
            start = window.stop
        if start != self.shape.queries:
            raise ValueError("schedule does not cover the query matrix")

    def replay(self, engine, queries, table, *, offsets=None, exclusions=None):
        """Yield (window, result) in query order, with no token spanning a yield.

        The caller owns each returned result. Keep the source arrays
        unchanged until the iterator is exhausted or closed. An invalid
        value in a later batch need not prevent earlier yields.
        """
        shape = self.shape
        shape.encoding.check_queries(queries, (shape.queries, shape.width))
        shape.encoding.check_table(table, (shape.owned, shape.width))
        _filters(shape, offsets, exclusions)
        self._validate(engine, offsets)
        for window in self.windows:
            yield window, _run(engine, window, queries, table, offsets, exclusions)


class _Solver:
    def __init__(self, engine, shape, offsets, policy):
        self.engine = instance(engine, Engine, "owner engine")
        self.shape = instance(shape, Shape, "shape")
        self.policy = instance(policy, Scheduling, "policy")
        _offsets(shape, offsets)
        self.offsets = offsets
        self.probes = 0
        padded = shape.padding is not None and shape.first <= shape.padding < shape.first + shape.owned
        capacity = min(shape.k, shape.owned - int(padded))
        self.maximum = min(shape.tile, shape.owned) if capacity and shape.queries else 0
        bound = shape.queries
        if capacity:
            bound = min(bound, engine.limits.products // (shape.owned * shape.width),
                        policy.reply_bytes // (capacity * _native.PAIR.itemsize))
        self.bound = bound

    def probe(self, first, stop, tile):
        if self.probes == self.policy.probes:
            _exhausted("query partition search exhausted its probe budget")
        self.probes += 1
        part = _part(self.shape, first, stop, self.offsets, tile)
        if part.exclusions and (part.queries + 1) * 8 > self.policy.offset_bytes:
            return None
        try:
            plan = self.engine.estimate(part)
        except CollectiveError as error:
            if error.status != Status.RESOURCE_LIMIT:
                raise
            return None
        if plan.pairs * _native.PAIR.itemsize > self.policy.reply_bytes:
            return None
        return Window(first, _index(self.offsets, first), part, plan)

    def longest(self, start, tile):
        # For a fixed tile, appending a query cannot reduce any
        # admission charge, including rebasing nonempty filter lists.
        high = min(start + self.bound, self.shape.queries)
        if high == start:
            return None
        success = self.probe(start, high, tile)
        if success is not None:
            return success
        low = start
        while high - low > 1:
            middle = (high + low) // 2
            item = self.probe(start, middle, tile)
            if item is not None:
                success = item
                low = middle
            else:
                high = middle
        return success

    def cover(self, tile, count):
        # Removing a prefix from any feasible segment preserves
        # feasibility. Greedily taking the longest prefix therefore
        # minimizes the number of ordered windows at this tile height.
        covered = []
        first = 0
        while first < self.shape.queries:
            if len(covered) == count:
                return None
            item = self.longest(first, tile)
            if item is None:
                return None
            covered.append(item)
            first = item.stop
        return tuple(covered)

    def widen(self, window):
        # The common minimum was optimized across all passes. Spend
        # slack in this pass without changing the chosen query ranges.
        low, high = window.shape.tile, self.maximum
        if low >= high:
            return window
        item = self.probe(window.first, window.stop, high)
        if item is not None:
            return item
        while high - low > 1:
            middle = (low + high) // 2
            item = self.probe(window.first, window.stop, middle)
            if item is not None:
                low = middle
                window = item
            else:
                high = middle
        return window

    def partition(self):
        if not self.shape.queries:
            # Preserve normal engine validation and one empty result.
            item = self.probe(0, 0, 1)
            if item is None:
                _exhausted("empty query batch cannot be admitted")
            return (item,), 0
        windows = self.cover(1, self.policy.passes)
        if windows is None:
            _exhausted("cannot cover owner queries within the selected limits")
        if self.maximum <= 1:
            return windows, self.maximum
        low, high = 1, self.maximum
        # A larger common height can only reduce the feasible set.
        # Maximize this height at the minimum number of passes before
        # widening individual windows. This also minimizes the largest
        # per-window push count among minimum-pass schedules.
        choice = self.cover(high, len(windows))
        if choice is not None:
            return choice, high
        while high - low > 1:
            middle = (high + low) // 2
            choice = self.cover(middle, len(windows))
            if choice is None:
                high = middle
            else:
                windows = choice
                low = middle
        return tuple(self.widen(window) for window in windows), low


def schedule(engine, shape, *, offsets=None, policy=Scheduling()):
    """Minimize ordered table passes, then the worst number of pushes per pass.

    No query or table contents are read. A filtered shape requires
    the complete canonical offsets vector for estimating snapshot
    storage and byte traffic. The original order of queries is fixed.
    """
    solver = _Solver(engine, shape, offsets, policy)
    windows, common = solver.partition()
    return Schedule(shape, engine.backend, engine.block_threads, engine.limits, policy,
                    windows, common, solver.probes)
