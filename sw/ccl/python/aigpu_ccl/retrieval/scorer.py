# SPDX-License-Identifier: Apache-2.0
"""Owner backend selection and memory-aware table tile planning."""

from __future__ import annotations

from dataclasses import dataclass, replace
import struct

from aigpu_drm.tensor import Footprint, Layout

from .. import owner
from .._abi import CollectiveError, Status
from .._util import TYPES, choice, instance, integer, sequence
from ..managed import Budget
from .exchange import Exchange, Work
from .request import Limits


@dataclass(frozen=True, slots=True)
class Scorer:
    """Borrow a process-local owner engine for the duration of each operation.

    fit permits smaller table tiles when a fixed maximum would exceed
    a transfer, host array or device array limit. verify independently
    ranks every scanned tile and checks all bits of the owner reply
    before it can participate in a candidate exchange.

    compact keeps the table's storage format through scoring. Set
    queries to accept already encoded sources and gather their raw
    scalars. Neither setting rounds caller data to another precision.
    """

    engine: owner.Engine
    fit: bool = False
    verify: bool = False
    compact: bool = False
    queries: str = "f32"

    def __post_init__(self):
        instance(self.engine, owner.Engine, "owner engine")
        if type(self.fit) is not bool or type(self.verify) is not bool:
            raise TypeError("fit and verify must be bool")
        if type(self.compact) is not bool:
            raise TypeError("compact must be bool")
        object.__setattr__(self, "queries", TYPES[choice(self.queries, TYPES, "query scalar")])
        if (self.compact or self.queries != "f32") and not self.engine.typed:
            raise CollectiveError(Status.UNSUPPORTED, "owner library lacks typed input support")


def signature(scorer):
    """Keep default signatures stable, including for older Python-only callers."""
    if scorer is None:
        return b""
    engine = instance(scorer, Scorer, "scorer").engine
    if engine.closed:
        raise CollectiveError(Status.INVALID_HANDLE, "owner engine closed")
    tag = {"host": 1, "simx": 2}[engine.backend]
    # Tiling policy, local budgets and thread counts do not affect the
    # scores or packet shape. Agreement binds arithmetic and auditing.
    if not scorer.compact and scorer.queries == "f32":
        return struct.pack("<4sB?", b"RSC1", tag, scorer.verify)
    return struct.pack("<4sB??B", b"RSC2", tag, scorer.verify, scorer.compact,
                       TYPES.index(scorer.queries))


@dataclass(frozen=True, slots=True)
class Forecast:
    """One rank's admitted scan over a single global query batch.

    The owner plan covers the standalone backend. work.arrays also
    includes query gathering, the table reader, candidate exchange,
    optional Python verification and final merge. Callers that retain
    other arrays should reserve that space before planning.
    """

    rank: int
    backend: str
    block_threads: int
    verify: bool
    shape: owner.Shape
    plan: owner.Plan
    work: Work
    requested: int
    minimum_tile: int
    tile_bytes: int
    tile_span: int
    tile_segments: int
    attempts: int

    @property
    def adapted(self):
        return self.plan.maximum_tile < self.requested

    @property
    def launches(self):
        return self.plan.minimum_pushes if self.backend == "simx" else 0

    @property
    def issued_threads(self):
        blocks = (self.shape.queries + self.block_threads - 1) // self.block_threads
        return blocks * self.block_threads * self.launches

    @property
    def reply_bytes(self):
        return self.work.reply_bytes

    @property
    def volume(self):
        """Logical payload including the device selected for this unexecuted proposal."""
        value = self.work.volume
        value.check_device(self.plan)
        return value

    def tiles(self):
        """Yield (global row, height) windows without leaving a short inadmissible tail.

        A transposed or overlapping input may require several adjacent
        rows to join physical column runs. Fill the first tile while
        reserving enough rows for each remaining tile.
        """
        first = self.shape.first
        rows = self.plan.scan_rows
        for count in range(self.plan.minimum_pushes, 0, -1):
            height = min(self.plan.maximum_tile, rows - (count - 1) * self.minimum_tile)
            yield first, height
            first += height
            rows -= height


def _layout(index, rank, layout):
    expected = index.table.field.local(rank)
    if layout is None:
        return expected
    actual = instance(layout, Layout, "table layout")
    if expected is None or (actual.shape, actual.scalar) != (expected.shape, expected.scalar):
        raise ValueError("layout does not describe this rank's table shard")
    return actual


def _minimum(layout, limits):
    """Determine the lower endpoint of feasible heights for an affine matrix.

    In increasing stride order, singleton and zero-stride axes need
    no expansion. When neither axis is contiguous, candidate runs
    increase with height. A contiguous feature axis may absorb the
    row stride, but its own length is fixed. A contiguous row axis
    can absorb the feature stride only above a particular height.
    This matters when expansion by the width alone exceeds the cap.
    """
    row, feature = map(abs, layout.strides)
    element = layout.scalar.width
    if row == element and feature > element and layout.shape[1] > limits.runs:
        return feature // element
    return 1


class _Limit(ValueError):
    """Tile-dependent resource violation for the monotone search."""


class _Planner:
    def __init__(self, index, exchange, layout, budget, limits):
        self.index = index
        self.exchange = exchange
        self.scorer = instance(index.scorer, Scorer, "scorer")
        self.budget = instance(budget, Budget, "budget")
        self.layout = _layout(index, exchange.rank, layout)
        self.attempts = 0
        table = index.table
        first, stop = table.interval(exchange.rank)
        rows = stop - first
        # An empty query set or an owner with only the padding row
        # still enters the engine, but requires no table transfer.
        self.requested = min(index.block_rows, rows) if exchange.sent else 0
        self.minimum = _minimum(self.layout, budget.tensor) if self.requested else 0
        if self.minimum > self.requested:
            raise ValueError("tile height cannot satisfy tensor run limit")
        self.shape = owner.Shape(
            rows=table.rows, first=first, owned=rows, width=table.width,
            queries=exchange.total, k=index.k, tile=self.requested or 1,
            metric=index.metric, padding=index.padding, exclusions=sum(exchange.blocked),
            encoding=index.encoding)
        upper = exchange.total * rows * table.width
        integer(upper, "owner coordinate products", limits.products)
        if self.requested and upper > self.scorer.engine.limits.products:
            raise CollectiveError(Status.RESOURCE_LIMIT, "owner scan product limit exceeded")
        # None of the directional link totals depends on tile size.
        # Batch search can retry with a smaller query count.
        baseline = exchange.work(index, tile=self.requested)
        traffic = baseline.volume
        try:
            limits.links.admit(traffic)
        except ValueError as exc:
            raise _Limit(str(exc)) from exc
        self.traffic = traffic

    def _transfer(self, tile):
        if not tile:
            return 0, 0, 0
        # Translation of a fixed row window only shifts all addresses
        # by a common constant. Its footprint covers every full tile,
        # even for transposed or reversed storage.
        layout = self.layout[:tile]
        try:
            footprint = Footprint(layout, self.budget.tensor)
        except ValueError as exc:
            raise _Limit(str(exc)) from exc
        return layout.nbytes, layout.span, len(footprint.segments)

    def probe(self, tile):
        self.attempts += 1
        shape = replace(self.shape, tile=tile or 1)
        engine = self.scorer.engine
        plan = engine.estimate(shape)
        self.traffic.check_device(plan)
        if (plan.capacity != self.exchange.cap or plan.pairs != self.exchange.sent
                or plan.maximum_tile != tile):
            raise ValueError("owner plan disagrees with collective reply dimensions")
        size, span, segments = self._transfer(tile)
        baseline = self.exchange.work(self.index, tile=tile)
        # The C candidate array belongs to the engine and is charged
        # in plan.host_bytes. Without verification omit Python owner
        # heaps. Verification packs a second independent output.
        extra = (16 if self.scorer.verify else -128) * baseline.candidates_sent
        # Staging the snapshot's bounding interval also covers gaps.
        arrays = baseline.arrays + extra + plan.host_bytes + span
        try:
            self.budget.admit(arrays)
        except ValueError as exc:
            raise _Limit(str(exc)) from exc
        work = replace(baseline, arrays=arrays)
        return Forecast(self.exchange.rank, engine.backend, engine.block_threads, self.scorer.verify,
                        shape, plan, work, self.requested, self.minimum, size, span, segments,
                        self.attempts)

    def solve(self):
        result = self._largest()
        if result.plan.scan_rows < result.plan.minimum_pushes * self.minimum:
            raise _Limit("cannot partition the shard without violating the tensor run limit")
        return result

    def _largest(self):
        try:
            return self.probe(self.requested)
        except CollectiveError as issue:
            if (issue.status != Status.RESOURCE_LIMIT or not self.scorer.fit
                    or self.requested <= self.minimum):
                raise
        except _Limit:
            if not self.scorer.fit or self.requested <= self.minimum:
                raise
        # After imposing the minimum, admission is monotone. If the
        # largest feasible height leaves too few rows to reserve the
        # minimum for all pushes, smaller heights cannot improve it.
        best = self.probe(self.minimum)
        below = self.minimum
        above = self.requested
        while above - below > 1:
            middle = (below + above) // 2
            try:
                best = self.probe(middle)
            except CollectiveError as issue:
                if issue.status != Status.RESOURCE_LIMIT:
                    raise
                above = middle
            except _Limit:
                above = middle
            else:
                below = middle
        return replace(best, attempts=self.attempts)


def plan(index, exchange, layout, budget, limits):
    """Plan against an actual or proposed physical layout using the selected engine."""
    return _Planner(index, exchange, layout, budget, limits).solve()


def _counts(values, size, name, limit):
    counts = sequence(values, name, size, size)
    counts = tuple(integer(value, name, limit) for value in counts)
    integer(sum(counts), f"total {name}", limit)
    return counts


def forecast(index, rank, counts, exclusions, layout, limits, budget):
    """Plan without opening a CCL transaction or consulting any table data."""
    instance(limits, Limits, "limits")
    size = index.table.size
    rank = integer(rank, "rank", size - 1)
    counts = _counts(counts, size, "queries", limits.queries)
    lengths = ((0,) * size if exclusions is None else
               _counts(exclusions, size, "exclusions", limits.exclusions))
    exchange = Exchange.prepare(index, counts, lengths, rank)
    return plan(index, exchange, layout, budget, limits)
