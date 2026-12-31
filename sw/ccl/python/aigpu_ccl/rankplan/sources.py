# SPDX-License-Identifier: Apache-2.0
"""Inspect the actual scheduled examples without evaluating a learned ranking."""

from __future__ import annotations

from array import array
from bisect import bisect_right
from dataclasses import dataclass

import numpy as np

from .._util import integer
from ..ranker.schedule import partition

# A row histogram has one spare zero cell for the empty prefix.
# Its counters cover at most the admitted numbers of history events
# and examples, even when the table itself has billions of rows.


def counters(count):
    return array("Q", [0]) * count


def prefix(counts):
    data = np.frombuffer(counts, dtype=np.uint64)
    np.cumsum(data, dtype=np.uint64, out=data)


class Occurrences:
    """Sum over sources for one range of rows, before coalescing requests."""

    __slots__ = ("context", "positive", "excluded", "validation", "hidden")

    def __init__(self, cells):
        for key in self.__slots__:
            setattr(self, key, counters(cells))

    def close(self):
        for name in self.__slots__:
            prefix(getattr(self, name))


class Requests:
    """One histogram per lookup, counting rows once per source or owner transaction."""

    __slots__ = ("context", "positive", "validation")

    def __init__(self, cells):
        self.context = counters(cells)
        self.positive = counters(cells)
        self.validation = counters(cells)

    def close(self):
        prefix(self.context)
        prefix(self.positive)
        prefix(self.validation)

    def add(self, other):
        for name in self.__slots__:
            target = np.frombuffer(getattr(self, name), dtype=np.uint64)
            target += np.frombuffer(getattr(other, name), dtype=np.uint64)


@dataclass(frozen=True, slots=True)
class Source:
    """Exact assignment and prediction sizes for an input process."""

    rank: int
    targets: int
    context_items: int
    repeated_targets: int
    negatives: int
    unopposed: int
    holdout: int
    holdout_items: int
    holdout_repeats: int
    impressions: int


@dataclass(slots=True)
class _Examples:
    targets: int = 0
    context_items: int = 0
    repeated_targets: int = 0
    negatives: int = 0
    unopposed: int = 0
    holdout: int = 0
    holdout_items: int = 0
    holdout_repeats: int = 0
    impressions: int = 0

    def record(self, rank):
        return Source(rank, self.targets, self.context_items, self.repeated_targets,
                      self.negatives, self.unopposed, self.holdout, self.holdout_items,
                      self.holdout_repeats, self.impressions)


class Admission:
    """Account across the complete study. A held-out prefix is read once per phase."""

    def __init__(self, program, limits):
        self.limits = limits
        self.events = 0
        self.cells = 0
        steps = sum(phase.updates for phase in program.phases)
        queries = sum(phase.training_targets + program.validation for phase in program.phases)
        pairs = sum(len(phase.owners) ** 2 for phase in program.phases)
        integer(steps, "scheduled updates", limits.steps)
        integer(queries, "profile queries", limits.queries)
        integer(pairs, "profile routes", limits.routes)

    def grid(self, phase, rows, grain, reorder):
        """Include every supplied cut, even at an unaligned or zero-length interval."""
        workers = len(phase.owners)
        anchors = {row for owner in phase.owners for row in (owner.start, owner.stop)}
        if reorder and workers > 10:
            raise ValueError("exact rank permutations require at most ten workers")
        layers = workers * (1 << (workers - 1)) if reorder else workers
        room = min(self.limits.bins, self.limits.cells // layers - 1)
        if grain is None:
            # Leave room for every interior anchor in case it is not
            # already on the regular grid. The endpoints are shared.
            regular = room - (len(anchors) - 2)
            if regular <= 0:
                raise ValueError("profile bin limit cannot contain the existing intervals")
            grain = (rows + regular - 1) // regular
        if (rows + grain - 1) // grain > room:
            raise ValueError("regular partition exceeds the profile bin or cell limit")
        anchors.update(range(0, rows, grain))
        edges = tuple(sorted(anchors))
        integer(len(edges) - 1, "profile bins", room, 1)
        self.cells = max(self.cells, layers * len(edges))
        return grain, edges

    def history(self, count):
        self.events += count
        if self.events > self.limits.contexts:
            raise ValueError("profile traversed too many context items")


class _Seen:
    """Deduplicate a lookup over all sources and independently on each one."""

    __slots__ = ("_last", "_limit")

    def __init__(self, limit):
        self._last = {}
        self._limit = limit

    def insert(self, row, rank, bin_index, owner, source):
        # Ranks are visited consecutively within a lookup. Keeping the
        # last issuer per ID is sufficient for both deduplication sets.
        previous = self._last.get(row)
        if previous is None:
            if len(self._last) >= self._limit:
                raise ValueError("too many distinct rows in a profiled lookup")
            owner[bin_index] += 1
        if previous != rank:
            source[bin_index] += 1
            self._last[row] = rank


class Profile:
    """Prefix counters for one schedule, discarded before profiling the next phase."""

    def __init__(self, study, phase, trainer, admission, edges):
        self.edges = edges
        self.phase = phase
        self.padding = study.model.padding
        self.width = study.model.width
        self.bytes_per_row = self.width * trainer.table.scalar.width
        self.negatives = trainer.negatives
        self.top = study.cutoffs[-1]
        self.active = trainer.table.rows - int(self.padding is not None)
        self.workers = len(phase.owners)
        self.repetitions = 1 + int(bool(phase.updates))
        self.totals = Occurrences(len(edges))
        self.owner = Requests(len(edges))
        self.requests = Requests(len(edges))
        self.origins = tuple(Requests(len(edges)) for _ in phase.owners)
        self._events = trainer.sessions.items
        self._offsets = trainer.sessions.offsets
        self._context = study.objective.context
        self._admission = admission
        self._samples = tuple(_Examples() for _ in phase.owners)
        self._scan(trainer)
        self._finish(trainer)

    def _scan(self, trainer):
        limit = self._admission.limits.distinct
        for step in range(self.phase.first_update, self.phase.next_update):
            contexts = _Seen(limit)
            labels = _Seen(limit)
            for rank in range(self.workers):
                indices = trainer.schedule.ordinals(step, rank, self.workers)
                self._read(trainer.sessions, indices, rank, contexts, labels)
        labels = None
        contexts = _Seen(limit)
        for rank in range(self.workers):
            start, stop = partition(trainer.sessions.validation, rank, self.workers)
            for offset in range(start, stop, 32768):
                indices = np.arange(offset, min(stop, offset + 32768), dtype="<u4")
                self._read(trainer.sessions, indices, rank, contexts, None)

    def _read(self, corpus, indices, rank, contexts, labels):
        if not len(indices):
            return
        # Vectorized position decoding is bounded even if training
        # allows a very large source batch.
        for start in range(0, len(indices), 32768):
            part = indices[start:start + 32768]
            sessions, positions = corpus.positions(part, validation=labels is None)
            for session, position in zip(sessions, positions, strict=True):
                self._query(rank, int(session), int(position), contexts, labels)

    def _query(self, rank, session, position, contexts, labels):
        row = int(self._events[position])
        first = max(int(self._offsets[session]), position - self._context.width)
        length = position - first
        self._admission.history(length)
        demand = self.totals
        origin = self.origins[rank]
        count = self._samples[rank]
        if labels is None:
            occurrences = demand.validation
            incoming, outgoing = self.owner.validation, origin.validation
        else:
            occurrences = demand.context
            incoming, outgoing = self.owner.context, origin.context
        recent = set()
        for prior in self._events[first:position]:
            item = int(prior)
            index = bisect_right(self.edges, item)
            occurrences[index] += 1
            contexts.insert(item, rank, index, incoming, outgoing)
            recent.add(item)
        repeated = row in recent
        if not self._context.exclude_seen:
            recent.clear()
        if labels is None:
            count.holdout += 1
            count.holdout_items += length
            count.holdout_repeats += repeated
            count.impressions += min(self.top, self.active - len(recent))
            blocked = demand.hidden
        else:
            index = bisect_right(self.edges, row)
            demand.positive[index] += 1
            labels.insert(row, rank, index, self.owner.positive, origin.positive)
            # The positive always enters the exclusion set. Neither
            # repeated context events nor repeated labels duplicate it.
            recent.add(row)
            available = min(self.negatives, self.active - len(recent))
            count.targets += 1
            count.context_items += length
            count.repeated_targets += repeated
            count.negatives += available
            count.unopposed += available == 0
            blocked = demand.excluded
        for item in recent:
            blocked[bisect_right(self.edges, item)] += 1

    def _finish(self, trainer):
        for histogram in self.origins:
            self.requests.add(histogram)
            histogram.close()
        self.totals.close()
        self.owner.close()
        self.requests.close()
        self.sources = tuple(row.record(i) for i, row in enumerate(self._samples))
        self.training = self.phase.training_targets
        self.validation = trainer.sessions.validation
        self.selected = sum(row.negatives for row in self.sources)
        self.eligible = self.active * self.training - self.totals.excluded[-1]
        self.holdout_eligible = self.active * self.validation - self.totals.hidden[-1]
        if (sum(row.targets for row in self.sources) != self.training
                or sum(row.holdout for row in self.sources) != self.validation
                or sum(row.context_items for row in self.sources) != self.totals.context[-1]
                or sum(row.holdout_items for row in self.sources) != self.totals.validation[-1]
                or self.selected > self.eligible):
            raise RuntimeError("profile disagrees with the experiment schedule")
        if any(src.targets != owner.targets for src, owner in zip(self.sources, self.phase.owners)):
            raise RuntimeError("profile disagrees with the source intervals")

    def inside(self, start, stop):
        """Count active table rows in a bin interval."""
        first, end = self.edges[start], self.edges[stop]
        return end - first - int(self.padding is not None and first <= self.padding < end)

    def bounds(self, start, stop):
        """Conservative lower and upper numbers of selected negatives from an interval."""
        active = self.inside(start, stop)
        removed = self.totals.excluded[stop] - self.totals.excluded[start]
        local = active * self.training - removed
        outside = self.eligible - local
        return max(0, self.selected - outside), min(self.selected, local)
