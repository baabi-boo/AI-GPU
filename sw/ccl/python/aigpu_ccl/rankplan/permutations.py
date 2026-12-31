# SPDX-License-Identifier: Apache-2.0
"""Search all rank orders for a small process group without enumerating permutations."""

from __future__ import annotations

from array import array
from itertools import combinations

from .partition import Search


def _subsets(order, count):
    """Enumerate a single layer so earlier score arrays can be discarded."""
    for group in combinations(order, count):
        yield sum(1 << rank for rank in group), group


class Permutations(Search):
    """Minimax solutions indexed by the subset of already assigned physical ranks."""

    def _possible(self, threshold):
        # For any subset of ranks there is a longest prefix that
        # some ordering can fit. It dominates every shorter prefix
        # independently of how the complement will be ordered.
        prior = {0: 0}
        for count in range(1, len(self.order) + 1):
            next_layer = {}
            for subset, members in _subsets(self.order, count):
                longest = 0
                for rank in members:
                    start = prior[subset ^ (1 << rank)]
                    stop = self._largest(start, rank, threshold)
                    if stop == self.bins:
                        return True
                    longest = max(longest, stop)
                next_layer[subset] = longest
            prior = next_layer
        return False

    def _append(self, subset, members, prior, threshold):
        """Combine ordered predecessor scores for each feasible last worker."""
        cells = len(self.edges)
        trace = array("i", [-1]) * cells
        scores = [None] * cells
        # Give later original ranks priority on exact ties so the
        # original order is kept when all its suffixes are optimal.
        for rank in reversed(members):
            prefix = prior[subset ^ (1 << rank)]
            local, cuts = self._layer(rank, threshold, prefix)
            for stop, value in enumerate(local):
                if value is not None and (scores[stop] is None or value > scores[stop]):
                    scores[stop] = value
                    trace[stop] = rank * cells + cuts[stop]
        return scores, trace

    def _best(self, threshold):
        prior = {0: [0] + [None] * self.bins}
        traces = {}
        for count in range(1, len(self.order) + 1):
            next_layer = {}
            for subset, members in _subsets(self.order, count):
                next_layer[subset], traces[subset] = self._append(subset, members, prior, threshold)
            prior = next_layer
        subset = (1 << len(self.order)) - 1
        best = prior[subset][-1]
        stop = self.bins
        order = []
        intervals = [None] * len(self.order)
        while subset:
            parent = traces[subset][stop]
            if parent < 0:
                raise RuntimeError("missing rank-order predecessor")
            rank, start = divmod(parent, len(self.edges))
            if not (subset & (1 << rank)) or start > stop:
                raise RuntimeError("invalid rank-order predecessor")
            intervals[rank] = (start, stop)
            subset ^= 1 << rank
            order.append(rank)
            stop = start
        if stop or best is None:
            raise RuntimeError("rank-order proof and reconstruction disagree")
        return intervals, tuple(reversed(order)), best
