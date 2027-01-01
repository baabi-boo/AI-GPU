# SPDX-License-Identifier: Apache-2.0
"""Negotiate bounded multi-round scans over one coherent catalog generation."""

from __future__ import annotations

from bisect import bisect_left
from contextlib import contextmanager
from dataclasses import dataclass, replace
import struct

import numpy as np

from .._abi import CollectiveError, Status
from .._util import instance, integer
from ..embedding.inputs import immutable
from ..group import Group
from ..managed import Budget, Receipt, Shard
from ..sparse import State
from ..transport import Call
from . import activity, scorer
from .exchange import Exchange, Work
from .program import Index, Matches
from .request import Batch, Limits


@dataclass(frozen=True, slots=True)
class Proposal:
    """An owner's local ceiling for the next dataset, before peer agreement.

    forecast uses the largest possible number of local source queries
    and the highest observed number of canonical exclusions per query
    for every source. It describes a conservative admission case, not
    an actual round or the selected peer minimum.
    """

    capacity: int
    retained: int
    attempts: int
    forecast: scorer.Forecast


@dataclass(frozen=True, slots=True, eq=False)
class Pages:
    """One merged answer in original local order, including the admission decision."""

    matches: Matches
    counts: tuple[int, ...]
    exclusions: tuple[int, ...]
    peak: int
    proposal: Proposal
    capacities: tuple[int, ...]
    rounds: tuple[Work, ...]
    receipt: Receipt
    context: bytes

    @property
    def capacity(self):
        return min(self.capacities)

    @property
    def bottlenecks(self):
        """Ranks that proposed the minimum, including ties."""
        bound = self.capacity
        return tuple(i for i, capacity in enumerate(self.capacities) if capacity == bound)

    def profile(self, *, group=False):
        """Activity across all page scans. Empty datasets have no launches or profile."""
        return activity.Profile.summarize(self.rounds, group=group)


class _Retention:
    """Assemble a sequence of rank-local windows into one immutable dense answer."""

    def __init__(self, index, count):
        self.index = index
        self.ids = np.empty((count, index.k), dtype="i8")
        self.scores = np.empty((count, index.k), dtype="f8")
        self.counts = np.empty(count, dtype=np.intp)

    def add(self, window, matches):
        self.ids[window.local] = matches.ids
        self.scores[window.local] = matches.scores
        self.counts[window.local] = matches.counts

    def finish(self):
        return Matches(immutable(self.ids), immutable(self.scores), immutable(self.counts),
                       self.index.metric, self.index.table)


_DATASET = struct.Struct("<4sIII")
_CAPACITY = struct.Struct("<4sI")


def _retained(index, queries, exclusions):
    # Borrowed queries, offsets/count workspace, canonical exclusion
    # pairs and an active slice. Reserve two copies of final answers
    # while sealing the public arrays behind immutable byte owners.
    row = index.encoding.query_bytes * index.table.width
    return queries * (row + 32 * index.k + 32) + 24 * exclusions


def _peak(batch):
    if not len(batch.pairs):
        return 0
    return int(np.bincount(batch.pairs[:, 0]).max())


def _section(batch, window):
    """Slice the sorted filters and rebase their local query IDs."""
    owners = batch.pairs[:, 0]
    # Avoid NumPy materializing a widened copy of the entire filter
    # list for every Python integer key in a long sequence of passes.
    start = bisect_left(owners, window.start)
    stop = bisect_left(owners, window.stop, start)
    pairs = batch.pairs[start:stop].copy(order="C")
    if len(pairs):
        pairs[:, 0] -= window.start
    return Batch(batch.queries[window.local], pairs, None)


def _records(tx, kind, spec, magic, *values):
    data = spec.pack(magic, *values)
    records = tx._gather(kind, data)
    if len(records) != tx.size or records[tx.rank] != data:
        raise ValueError(f"inconsistent local record for {kind}")
    for record in records:
        if len(record) != spec.size or record[:4] != magic:
            raise ValueError(f"malformed {kind} record")
        yield spec.unpack(record)[1:]


def _bounds(index, queries, excluded, peak):
    active = index.table.rows - (index.padding is not None)
    integer(peak, "maximum exclusions per query", active)
    if not peak <= excluded <= queries * peak:
        raise ValueError("exclusion total and maximum are inconsistent")


class _Capacity:
    """Maximize batch size subject to a per-source and per-query upper envelope."""

    def __init__(self, index, rank, layout, counts, peak, limits, budget):
        self.index = index
        self.rank = rank
        self.layout = layout
        self.counts = counts
        self.peak = peak
        self.limits = limits
        self.budget = budget
        self.attempts = 0

    def _ceiling(self):
        n = min(sum(self.counts), self.limits.queries)
        if self.peak:
            n = min(n, self.limits.exclusions // self.peak)
        first, stop = self.index.table.interval(self.rank)
        if first < stop:
            row_products = (stop - first) * self.index.table.width
            n = min(n, self.limits.products // row_products)
            if stop > first + 1 or self.index.padding != first:
                n = min(n, self.index.scorer.engine.limits.products // row_products)
        if not n and any(self.counts):
            raise ValueError("a single query exceeds the scan product or exclusion ceiling")
        return n

    def _probe(self, n):
        self.attempts += 1
        # For a given total, Exchange.work depends on this source's
        # count and the total exclusion count. Concentrate as many
        # queries as possible here. Other sources fill the remainder
        # in cyclic order. Heap sizes and ingress bytes then bound all
        # less concentrated schedules with the same per-query limit.
        size = len(self.counts)
        left = n
        counts = [0] * size
        for offset in range(size):
            rank = (self.rank + offset) % size
            counts[rank] = min(self.counts[rank], left)
            left -= counts[rank]
        counts = tuple(counts)
        filtered = tuple(self.peak * count for count in counts)
        exchange = Exchange.prepare(self.index, counts, filtered, self.rank)
        return scorer.plan(self.index, exchange, self.layout, self.budget, self.limits)

    def _try(self, n):
        try:
            return self._probe(n)
        except scorer._Limit:
            return None
        except CollectiveError as issue:
            if issue.status != Status.RESOURCE_LIMIT:
                raise
            return None

    def solve(self):
        high = self._ceiling()
        if high < 2:
            return self._probe(high)
        best = self._try(high)
        if best is not None:
            return best
        # Ensure impossible cases raise the specific failure for one
        # query. More queries can only tighten every storage bound.
        low = 1
        best = self._probe(low)
        while high - low > 1:
            middle = (high + low) // 2
            forecast = self._try(middle)
            if forecast is None:
                high = middle
            else:
                low = middle
                best = forecast
        return best


@dataclass(frozen=True, slots=True)
class Batches:
    """Search many queries through one frozen generation and a bounded working batch.

    Limits here apply to the whole dataset. The call's Limits govern
    each individual round. An owner computes a conservative proposal
    for its own host, engine and snapshot budgets. The group uses the
    smallest proposal and stripes queries fairly across sources.
    """

    index: Index
    queries: int = 1 << 20
    exclusions: int = 1 << 22
    products: int = 1 << 32
    rounds: int = 8192

    def __post_init__(self):
        instance(self.index, Index, "index")
        if self.index.scorer is None:
            raise ValueError("batched owner search requires an explicit scorer")
        for name, bound in (("queries", 1 << 22), ("exclusions", 1 << 27),
                            ("products", 1 << 48), ("rounds", 65536)):
            object.__setattr__(self, name, integer(getattr(self, name), name, bound, 1))

    def estimate(self, rank, counts, *, exclusions=None, peak=0, layout=None,
                 limits=Limits(), budget=Budget()):
        """Compute this rank's proposal without a group, board or table contents.

        Set peak to the global maximum canonical exclusions of one
        query. Set exclusions to each source's canonical totals. The
        result excludes input preparation and transport admission.
        """
        instance(limits, Limits, "limits")
        instance(budget, Budget, "budget")
        scorer.signature(self.index.scorer)
        size = self.index.table.size
        rank = integer(rank, "rank", size - 1)
        counts = scorer._counts(counts, size, "queries", self.queries)
        excluded = ((0,) * size if exclusions is None else
                    scorer._counts(exclusions, size, "exclusions", self.exclusions))
        peak = integer(peak, "maximum exclusions per query", max(excluded))
        _bounds(self.index, sum(counts), sum(excluded), peak)
        if any(n > q * peak for n, q in zip(excluded, counts)):
            raise ValueError("one source has too many exclusions for the requested peak")
        first, end = self.index.table.interval(rank)
        total = sum(counts) * (end - first) * self.index.table.width
        integer(total, "total owner coordinate products", self.products)
        held = _retained(self.index, counts[rank], excluded[rank])
        budget.admit(held + 1)
        working = replace(budget, arrays=budget.arrays - held)
        planner = _Capacity(self.index, rank, layout, counts, peak, limits, working)
        forecast = planner.solve()
        capacity = forecast.shape.queries
        minimum = (sum(counts) + self.rounds - 1) // self.rounds
        if capacity < minimum:
            raise ValueError("local capacity would exceed the dataset round limit")
        return Proposal(capacity, held, planner.attempts, forecast)

    def _negotiate(self, tx, source, requests, limits):
        size = requests.size
        tx.budget.admit(_retained(self.index, size, len(requests.pairs)))
        records = tuple(_records(tx, "source_load", _DATASET, b"RDS1",
                                 size, len(requests.pairs), _peak(requests)))
        for count, excluded, peak in records:
            _bounds(self.index, count, excluded, peak)
        counts, lengths, peaks = zip(*records)
        maximum = max(peaks)
        with source.capture(limits=tx.budget.image) as image:
            layout = None if image is None else image.schema[self.index.table.name]
            offer = self.estimate(tx.rank, counts, exclusions=lengths, peak=maximum,
                                  layout=layout, limits=limits, budget=tx.budget)
        ceilings = _records(tx, "owner_capacity", _CAPACITY, b"RCP1", offer.capacity)
        total = sum(counts)
        capacities = tuple(integer(value, "peer capacity", total, int(total > 0))
                           for value, in ceilings)
        return counts, lengths, maximum, offer, capacities

    def _run(self, tx, frozen, requests, limits):
        # Use the same round-robin policy as quality evaluation.
        from ..evaluation import Schedule

        data = self._negotiate(tx, frozen, requests, limits)
        counts, _, _, offer, capacities = data
        schedule = Schedule(counts, min(capacities) or 1)
        integer(schedule.rounds, "collective search rounds", self.rounds)
        with tx.reserve(offer.retained):
            output = _Retention(self.index, requests.size)
            work = []
            for window in schedule.windows(tx.rank):
                part = _section(requests, window)
                matches, record = self.index._search(tx, frozen, part, limits, None)
                if (record.total_queries != window.size
                        or record.local_queries != window.stop - window.start):
                    raise ValueError("source counts differ from the negotiated window")
                output.add(window, matches)
                work.append(record)
                del matches, part
            answers = output.finish()
        return answers, data, tuple(work)

    @contextmanager
    def _open(self, group, source, queries, exclude, versions, context, limits, budget, call,
              *, detailed=False, schedule=None):
        with instance(group, Group, "group")._transaction() as comm:
            if isinstance(source, State):
                if versions is not None or type(context) is not bytes or context:
                    raise ValueError("sealed states carry their own identity and versions")
                self.index._state(source, group.rank)
                shard, context = source._weights, source.identity
                kind = b"RPXV" if detailed else b"RPGV"
            else:
                shard = instance(source, Shard, "source")
                if shard.local != self.index.table.local(group.rank):
                    raise ValueError("retrieval source has the wrong owner or layout")
                kind = b"RPXQ" if detailed else b"RPGQ"
            settings = ()
            if schedule is not None:
                kind = b"RPRV" if isinstance(source, State) else b"RPRQ"
                settings = (schedule,)
            tx = self.index._begin(group, comm, call, budget, kind, context, *settings)
            activity.room(tx)
            instance(limits, Limits, "limits")
            overall = Limits(queries=self.queries, exclusions=self.exclusions)
            requests = Batch.prepare(self.index.table, self.index.padding, queries, exclude, None,
                                     False, overall, tx.budget, self.index.encoding)
            with shard.freeze(versions=versions, limits=tx.budget.image) as frozen:
                yield tx, frozen, requests, context
            tx.barrier("pages_ready")

    def search(self, group, source, queries, *, exclude=None, versions=None, context=b"",
               limits=Limits(), budget=Budget(), call=Call()):
        """Return answers in original local order from a managed shard or a sealed state."""
        with self._open(group, source, queries, exclude, versions, context, limits, budget,
                        call) as session:
            tx, frozen, requests, identity = session
            answers, data, work = self._run(tx, frozen, requests, limits)
        return Pages(answers, *data, work, tx.receipt(), identity)
