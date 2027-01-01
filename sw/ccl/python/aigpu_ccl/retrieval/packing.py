# SPDX-License-Identifier: Apache-2.0
"""Exchange exclusion counts once and budget every striped scan before its first launch."""

from __future__ import annotations

from dataclasses import dataclass, replace
import struct

import numpy as np

from .._util import instance, integer
from ..managed import Budget, Receipt
from ..transport import Call
from . import activity
from .batching import Batches, _Retention, _bounds, _peak, _records, _retained, _section
from .exchange import Work, _gather
from .program import Matches
from .request import Limits
from .stripes import Choice, Frontier, Load
from .volume import Volume

_SOURCE = struct.Struct("<4sIII")
_OFFER = struct.Struct("<4sIII")


@dataclass(frozen=True, slots=True, eq=False)
class Packed:
    """Original local answers and the preflight decisions for every global query pass."""

    matches: Matches
    counts: tuple[int, ...]
    exclusions: tuple[int, ...]
    choices: tuple[Choice, ...]
    retained: int
    planning_bytes: int
    rounds: tuple[Work, ...]
    receipt: Receipt
    context: bytes

    @property
    def probes(self):
        """Count intervals tested locally, including final peer-selected prefixes."""
        return sum(choice.probes for choice in self.choices)

    @property
    def passes(self):
        return len(self.rounds)

    @property
    def volume(self):
        """Scan payloads only. Planning traffic is separate."""
        return Volume.summarize(self.rounds)

    def profile(self, *, group=False):
        return activity.Profile.summarize(self.rounds, group=group)

    @property
    def stripes(self):
        """Retain just the immutable global shape and pass endpoints for replay."""
        from .replay import Stripes

        return Stripes(self.counts, tuple(choice.accepted.end for choice in self.choices))


def _sizes(batches, tx, batch):
    local = batch.size
    denied = len(batch.pairs)
    tx.budget.admit(_retained(batches.index, local, denied))
    values = _records(tx, "striped_sources", _SOURCE, b"RXS1", local, denied, _peak(batch))
    rows = tuple(values)
    for count, total, peak in rows:
        _bounds(batches.index, count, total, peak)
    counts, exclusions, peaks = zip(*rows)
    integer(sum(counts), "total queries", batches.queries)
    integer(sum(exclusions), "total exclusions", batches.exclusions)
    return counts, exclusions, peaks


def _lengths(tx, counts, totals, peaks, batch, retained):
    # A dense vector of counts, no row IDs. If nobody has a filter
    # the initial summaries are sufficient and this call disappears.
    if not any(totals):
        return None
    # Reserve the input slice, local intp counts, wire vector,
    # gathered words and global 64-bit prefix sums. A source-side
    # integer normalization in bincount can touch every pair.
    tx.budget.admit(retained + 16 * batch.size + 8 * len(batch.pairs) + 12 * sum(counts) + 8)
    counts_local = np.bincount(batch.pairs[:, 0], minlength=batch.size)
    local = counts_local.astype("<u4")
    packet = local.reshape(-1, 1).view(np.int8)
    lengths = _gather(tx, counts, packet).view("<u4").reshape(-1)
    first = 0
    for rank, count in enumerate(counts):
        values = lengths[first:first + count]
        if int(values.sum(dtype=np.uint64)) != totals[rank] or int(values.max(initial=0)) != peaks[rank]:
            raise ValueError("gathered exclusion lengths differ from source totals or peak")
        if rank == tx.rank and memoryview(values) != memoryview(local):
            raise ValueError("local filter lengths changed during distribution")
        first += count
    return lengths


def _capacity(tx, ordinal, position, offered):
    records = _records(tx, "striped_capacity", _OFFER, b"RXC1", ordinal, position, offered)
    for index, first, value in records:
        if (index, first) != (ordinal, position):
            raise ValueError("peer disagrees on striped window boundary")
        yield value


def _execute(index, tx, frozen, requests, limits, retained, intervals):
    work = []
    with tx.reserve(retained):
        output = _Retention(index, requests.size)
        for interval in intervals:
            part = _section(requests, interval)
            matches, actual = index._search(tx, frozen, part, limits, None)
            if (actual.execution.forecast != interval.forecast
                    or replace(actual, execution=None) != interval.forecast.work
                    or actual.volume != interval.forecast.volume):
                raise ValueError("actual striped scan differs from the agreed schedule")
            output.add(interval, matches)
            work.append(actual)
            del matches, part
        return output.finish(), tuple(work)


@dataclass(frozen=True, slots=True)
class Packing:
    """Exact per-query admission in the round-robin order used by Batches.

    A single uint32 length per query allows a member to plan its
    real local concentration and exact canonical exclusion load.
    Each member computes a maximal feasible interval independently.
    Taking their common prefix minimizes passes for this fixed order.
    """

    batches: Batches
    probes: int = 1 << 20
    planning_bytes: int = 64 << 20

    def __post_init__(self):
        instance(self.batches, Batches, "batches")
        for name in ("probes", "planning_bytes"):
            value = integer(getattr(self, name), name, 1 << 32, 1)
            object.__setattr__(self, name, value)

    def _admit(self, counts, filtered, windows):
        # Per-member visible payload, inclusive of its own summary
        # and proposal, excluding session framing and handshakes.
        source = _SOURCE.size * len(counts)
        answers = _OFFER.size * windows * len(counts)
        identifiers = sum(counts) * 4 if filtered else 0
        return integer(source + identifiers + answers, "striped planning bytes", self.planning_bytes)

    def propose(self, rank, counts, *, lengths=None, position=0, layout=None,
                limits=Limits(), budget=Budget()):
        """Forecast a maximal local window without opening a session.

        Supply source-ordered uint32 lengths after exclusion
        deduplication, with padding removed. Omit for no filters.
        The first position is in the striped global order. The
        separate transport preparation limits are checked on search.
        """
        load = Load(self.batches, rank, counts, lengths, limits, budget)
        self._admit(load.counts, any(load.exclusions), 1)
        model = Frontier(load, layout, self.probes)
        return model.at(position).propose()

    def _admission(self, tx, frozen, requests, limits):
        counts, totals, peaks = _sizes(self.batches, tx, requests)
        filtered = any(totals)
        planning = self._admit(counts, filtered, 0)
        retained = _retained(self.batches.index, requests.size, len(requests.pairs))
        lengths = _lengths(tx, counts, totals, peaks, requests, retained)
        load = Load(self.batches, tx.rank, counts, lengths, limits, tx.budget)
        del lengths
        if load.exclusions != totals:
            raise ValueError("exclusion prefix changed source boundaries")
        with frozen.capture(limits=tx.budget.image) as image:
            layout = None if image is None else image.schema[load.index.table.name]
        model = Frontier(load, layout, self.probes)
        position = 0
        intervals = []
        while position < load.total:
            ordinal = len(intervals)
            integer(ordinal + 1, "striped window count", self.batches.rounds)
            planning = self._admit(counts, filtered, ordinal + 1)
            decision = model.at(position)
            size = decision.propose().size
            choice = decision.choose(_capacity(tx, ordinal, position, size))
            intervals.append(choice)
            position = choice.accepted.end
        # A peer can reject the agreed size due to a planning probe
        # cap. Commit no scans until all positions are admitted.
        tx.barrier("striped_admitted")
        return load.retained, counts, totals, tuple(intervals), planning

    def search(self, group, source, queries, *, exclude=None, versions=None, context=b"",
               limits=Limits(), budget=Budget(), call=Call()):
        """Plan and run an exact striped schedule from one frozen snapshot per owner."""
        with self.batches._open(group, source, queries, exclude, versions, context, limits,
                                budget, call, detailed=True) as session:
            tx, frozen, requests, identity = session
            data = self._admission(tx, frozen, requests, limits)
            retained, counts, totals, choices, planning = data
            intervals = (decided.accepted for decided in choices)
            answers, work = _execute(self.batches.index, tx, frozen, requests, limits,
                                     retained, intervals)
        return Packed(answers, counts, totals, choices, retained, planning, work,
                      tx.receipt(), identity)
