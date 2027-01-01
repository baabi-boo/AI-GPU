# SPDX-License-Identifier: Apache-2.0
"""Fixed-order contiguous scheduling with nonlinear lookup and reply terms."""

from __future__ import annotations

from array import array
from bisect import bisect_left, bisect_right
from collections import deque
from dataclasses import replace

from .. import embedding, sparse
from ..rankbench.planning import _size_owner
from ..rankbench.scans import check_capacity
from .policy import Worker


def _fits(study, trainer, phase, rank, rows):
    """Probe the actual tensor layout, page packer and rankbench admission path."""
    model = study.model
    other = model.rows - rows
    split = (other, rows) if rank else (rows, other)
    try:
        table = embedding.Table.split(split, model.width, dtype=model.dtype)
        storage = sparse.Optimizer(table, study.optimizer, padding=model.padding).storage(rank)
        _size_owner(study, trainer, phase.first_update, phase.next_update, rank, 0, storage)
        check_capacity(study, trainer, phase, rows)
    except ValueError:
        return False
    return True


def _maximum(study, trainer, phase, rank):
    lo, hi = 0, study.model.rows
    if len(phase.owners) == 1 or _fits(study, trainer, phase, rank, hi):
        return hi
    # The baseline already established all fixed charges unrelated
    # to row count. Page packing, frame counts and scan bounds are
    # monotone in the size of a single local table.
    while lo + 1 < hi:
        middle = (lo + hi) // 2
        if _fits(study, trainer, phase, rank, middle):
            lo = middle
        else:
            hi = middle
    return lo


def capacities(study, trainer, phase, workers):
    """Only rank zero retains the shared optimizer control field.

    Nonzero ranks have an identical row cap. Their different local
    source counts enter separately admitted fixed charges, which
    have already passed the baseline preflight.
    """
    control = _maximum(study, trainer, phase, 0)
    ordinary = _maximum(study, trainer, phase, 1) if len(workers) > 1 else control
    result = []
    for rank, worker in enumerate(workers):
        bound = ordinary if rank else control
        size = bound if worker.rows is None else min(worker.rows, bound)
        result.append(Worker(size, worker.rate))
    if sum(worker.rows for worker in result) < study.model.rows:
        raise ValueError("the rank capacities cannot hold the catalog")
    return tuple(result)


def intervals(phase, edges):
    """Map existing placement anchors back to the shared candidate grid."""
    placements = []
    for owner in phase.owners:
        start = bisect_left(edges, owner.start)
        stop = bisect_left(edges, owner.stop)
        if edges[start] != owner.start or edges[stop] != owner.stop:
            raise RuntimeError("an existing partition is absent from the cut grid")
        placements.append((start, stop))
    return tuple(placements)


class Search:
    """Lexicographic minimax solution with idle workers and unequal service rates."""

    def __init__(self, model, workers, specification):
        self.model = model
        self.workers = workers
        self.specification = specification
        self.edges = model.profile.edges
        if specification.permutation is None:
            self.order = tuple(range(len(workers)))
        else:
            # The input maps a rank to its ordinal interval. The
            # optimization visits workers in increasing row order.
            self.order = tuple(sorted(range(len(workers)), key=specification.permutation.__getitem__))
        self.bins = len(self.edges) - 1
        # p/r and q/s can be as close as 1/(r*s). Therefore rounding
        # each normalized charge UP on this grid preserves ordering.
        self.scale = max(worker.rate for worker in workers) ** 2

    def _largest(self, start, rank, threshold):
        worker = self.workers[rank]
        allowance = threshold * worker.rate // self.scale
        last = bisect_right(self.edges, self.edges[start] + worker.rows, start) - 1
        if last == start or self.model.work(start, last) <= allowance:
            return last
        low = start
        high = last
        while low + 1 < high:
            middle = (low + high) // 2
            if self.model.work(start, middle) <= allowance:
                low = middle
            else:
                high = middle
        return low

    def _possible(self, threshold):
        # Giving this worker the longest valid prefix cannot make
        # the remaining workers' job harder. Intersect any feasible
        # suffix placement with the unassigned rows and keep empties.
        cut = 0
        for rank in self.order:
            cut = self._largest(cut, rank, threshold)
            if cut == self.bins:
                return True
        return False

    def _minimum(self):
        low = 0
        high = self.model.work(0, self.bins) * self.scale
        if not self._possible(high):
            raise ValueError("rank capacities cannot fit the grid, try finer bins")
        while low < high:
            middle = (low + high) // 2
            if self._possible(middle):
                high = middle
            else:
                low = middle + 1
        return low

    def _prefix(self, rank, index):
        previous = self.model.profile.phase.owners[rank]
        retained = max(0, min(self.edges[index], previous.stop) - previous.start)
        # No placement can retain more than rows total. A single
        # extra local byte thus takes priority over all overlap.
        return (self.edges[-1] + 1) * self.model.locality(rank, index) + retained

    def _layer(self, rank, threshold, prior):
        worker = self.workers[rank]
        limit = threshold * worker.rate // self.scale
        parents = array("i", [-1]) * len(self.edges)
        scores = [None] * len(self.edges)
        window = deque()
        for stop, end in enumerate(self.edges):
            reward = self._prefix(rank, stop)
            if prior[stop] is not None:
                # A predecessor contributes its best score plus the
                # interval's additive locality and retention. Later
                # starts stay feasible at least as long as earlier
                # ones, so they permanently dominate weaker starts.
                value = prior[stop] - reward
                while window and window[-1][1] < value:
                    window.pop()
                window.append((stop, value))
            while window:
                cut, value = window[0]
                if (end - self.edges[cut] <= worker.rows
                        and self.model.work(cut, stop) <= limit):
                    parents[stop] = cut
                    scores[stop] = reward + value
                    break
                window.popleft()
        return scores, parents

    def _best(self, threshold):
        scores = [0] + [None] * self.bins
        trace = []
        for rank in self.order:
            scores, parents = self._layer(rank, threshold, scores)
            trace.append(parents)
        placed = [None] * len(self.order)
        stop = self.bins
        for rank, parents in zip(reversed(self.order), reversed(trace), strict=True):
            start = parents[stop]
            if start < 0:
                raise RuntimeError("capacity proof has no matching partition")
            placed[rank] = (start, stop)
            stop = start
        if stop:
            raise RuntimeError("partition omitted a prefix of the catalog")
        return placed, self.order, scores[-1]

    def _solution(self, threshold, exact):
        placed, order, score = self._best(threshold)
        result = self.model.placement(self.workers, placed)
        peak = result.peak * self.scale
        reached = (peak.numerator + peak.denominator - 1) // peak.denominator
        if not result.fits or reached > threshold or (exact and reached != threshold):
            raise RuntimeError("owner partition does not realize the declared bound")
        if result.locality * (self.edges[-1] + 1) + result.retained != score:
            raise RuntimeError("owner locality prediction failed")
        lengths = tuple(result.owners[rank].rows for rank in order)
        if order == self.order:
            return result, replace(self.specification, lengths=lengths)
        inverse = [0] * len(order)
        for ordinal, rank in enumerate(order):
            inverse[rank] = ordinal
        return result, replace(self.specification, lengths=lengths, permutation=tuple(inverse))

    def solve(self, slack_bps):
        """Optionally trade peak headroom for additional guaranteed locality.

        Convert the true optimum back to an exact rational before
        applying slack. A rounded threshold could otherwise admit a
        placement that just exceeds the requested relative limit.
        """
        minimum = self._minimum()
        placement, phase = self._solution(minimum, True)
        peak = placement.peak
        allowance = peak * (10000 + slack_bps) / 10000
        if slack_bps and peak:
            # The search grid can distinguish any two possible
            # loads, but a budget need not be on that grid. Raise
            # precision to make the budget exactly representable.
            scale = self.scale
            try:
                self.scale *= allowance.denominator
                threshold = int(allowance * self.scale)
                candidate, alternative = self._solution(threshold, False)
            finally:
                self.scale = scale
            if (candidate.remote, -candidate.retained) < (placement.remote, -placement.retained):
                placement, phase = candidate, alternative
        return placement, phase, peak, allowance
