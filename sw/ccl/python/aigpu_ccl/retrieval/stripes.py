# SPDX-License-Identifier: Apache-2.0
"""Monotone search on the exact filtered load of a fair source sequence."""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from .._abi import CollectiveError, Status
from .._util import instance, integer
from ..managed import Budget
from . import scorer
from .batching import _Capacity, _retained
from .exchange import Exchange
from .request import Limits


@dataclass(frozen=True, slots=True)
class Offer:
    """One locally admissible contiguous interval of the global round-robin sequence.

    position indexes the striped sequence. start and stop index the
    queries of this source alone. Within the interval, the actual
    scoring order groups the participating queries by source.
    """

    position: int
    start: int
    counts: tuple[int, ...]
    exclusions: tuple[int, ...]
    forecast: scorer.Forecast

    @property
    def stop(self):
        return self.start + self.counts[self.forecast.rank]

    @property
    def local(self):
        return slice(self.start, self.stop)

    @property
    def size(self):
        return self.forecast.shape.queries

    @property
    def end(self):
        return self.position + self.size


@dataclass(frozen=True, slots=True)
class Choice:
    """Maximal local offer and the accepted common prefix at this boundary."""

    requested: Offer
    accepted: Offer
    capacities: tuple[int, ...]
    probes: int

    @property
    def bottlenecks(self):
        size = self.accepted.size
        return tuple(rank for rank, ceiling in enumerate(self.capacities) if ceiling == size)


def _boundaries(lengths, total, active):
    if lengths is None:
        return None
    if (type(lengths) is not np.ndarray or lengths.shape != (total,)
            or lengths.dtype != np.uint32 or lengths.dtype.metadata is not None
            or not lengths.flags.c_contiguous or not lengths.flags.aligned):
        raise TypeError("expected one aligned contiguous uint32 exclusion count per query")
    peak = int(lengths.max(initial=0))
    if peak > active:
        raise ValueError("one exclusion count exceeds the searchable catalog")
    if not peak:
        return None
    offsets = np.empty(total + 1, dtype=np.uint64)
    offsets[0] = 0
    offsets[1:] = lengths
    np.cumsum(offsets, out=offsets)
    return offsets


class Load:
    """Snapshot the per-source prefix sums. No matrix values or excluded IDs are needed."""

    def __init__(self, batches, rank, counts, lengths, limits, budget):
        self.batches = batches
        self.index = batches.index
        table = self.index.table
        self.rank = integer(rank, "rank", table.size - 1)
        self.limits = instance(limits, Limits, "limits")
        instance(budget, Budget, "budget")
        self.counts = scorer._counts(counts, table.size, "queries", batches.queries)
        self.total = sum(self.counts)
        if lengths is not None:
            budget.admit((self.total + 1) * 8 + self.total * 4)
        self.offsets = _boundaries(lengths, self.total, table.rows - int(self.index.padding is not None))
        self.exclusions = self.filters((0,) * table.size, self.counts)
        integer(sum(self.exclusions), "canonical exclusion count", batches.exclusions)
        first, stop = table.interval(self.rank)
        products = (stop - first) * self.total * table.width
        integer(products, "total owner coordinate products", batches.products)
        retained = _retained(self.index, self.counts[self.rank], self.exclusions[self.rank])
        self.retained = retained + (self.offsets.nbytes if self.offsets is not None else 0)
        budget.admit(self.retained + 1)
        self.working = replace(budget, arrays=budget.arrays - self.retained)

    def filters(self, first, stop):
        """Count canonical exclusions in each source's half-open interval."""
        if self.offsets is None:
            return (0,) * len(self.counts)
        start = 0
        totals = []
        for rank, count in enumerate(self.counts):
            left = int(self.offsets[start + first[rank]])
            right = int(self.offsets[start + stop[rank]])
            totals.append(right - left)
            start += count
        return tuple(totals)

    def prefix(self, position):
        # Also used by evaluation.Schedule, including unequal lengths
        # and sources which have run out of rows in prior rounds.
        from ..evaluation.settings import _prefix

        return _prefix(self.counts, position)


class Frontier:
    """Find the last admissible query using this rank's original limits."""

    def __init__(self, load, layout, probes):
        self.load = load
        self.layout = layout
        self.maximum = probes
        self.probes = 0
        upper = _Capacity(load.index, load.rank, layout, load.counts, 0, load.limits, load.working)
        self.capacity = upper._ceiling()

    def at(self, position):
        start = integer(position, "first query", self.load.total - 1)
        return _Interval(self, start)


class _Interval:
    def __init__(self, frontier, first):
        self.frontier = frontier
        self.load = frontier.load
        self.first = first
        self.start = self.load.prefix(first)
        self.initial = frontier.probes
        self.best = None

    def _probe(self, size):
        if self.frontier.probes >= self.frontier.maximum:
            raise ValueError("striped search exhausted its planning probes")
        self.frontier.probes += 1
        load = self.load
        stop = load.prefix(self.first + size)
        counts = tuple(b - a for a, b in zip(self.start, stop))
        lengths = load.filters(self.start, stop)
        if sum(lengths) > load.limits.exclusions:
            raise scorer._Limit("exclusion limit exceeded by striped query interval")
        exchange = Exchange.prepare(load.index, counts, lengths, load.rank)
        forecast = scorer.plan(load.index, exchange, self.frontier.layout, load.working, load.limits)
        return Offer(self.first, self.start[load.rank], counts, lengths, forecast)

    def _try(self, size):
        try:
            return self._probe(size)
        except scorer._Limit:
            return None
        except CollectiveError as exc:
            if exc.status != Status.RESOURCE_LIMIT:
                raise
            return None

    def propose(self):
        if self.best is not None:
            return self.best
        high = min(self.frontier.capacity, self.load.total - self.first)
        if high == 1:
            self.best = self._probe(1)
            return self.best
        self.best = self._try(high)
        if self.best is not None:
            return self.best
        # The rightmost feasible endpoint is found without changing
        # the start. All resources grow weakly with each next query.
        low = 1
        best = self._probe(low)
        while high - low > 1:
            middle = (low + high) // 2
            value = self._try(middle)
            if value is None:
                high = middle
            else:
                best = value
                low = middle
        self.best = best
        return best

    def choose(self, ceilings):
        offer = self.propose()
        room = self.load.total - self.first
        allowed = tuple(integer(n, "peer striped capacity", room, 1) for n in ceilings)
        if len(allowed) != len(self.load.counts) or allowed[self.load.rank] != offer.size:
            raise ValueError("inconsistent striped capacity agreement")
        size = min(allowed)
        actual = offer if size == offer.size else self._probe(size)
        return Choice(offer, actual, allowed, self.frontier.probes - self.initial)
