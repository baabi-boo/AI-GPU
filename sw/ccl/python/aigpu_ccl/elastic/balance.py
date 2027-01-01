# SPDX-License-Identifier: Apache-2.0
"""Capacity-aware contiguous partitioning for sparse table owners."""

from __future__ import annotations

from array import array
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass
from fractions import Fraction
from itertools import accumulate

from .. import _abi, sparse
from .._util import instance, integer, sequence
from ..embedding import Table
from .cohort import Cohort
from .profile import Profile
from .schedule import Limits


@dataclass(frozen=True, slots=True)
class Worker:
    """Physical worker, maximum number of rows and relative work per unit time."""

    physical: int
    capacity: int
    rate: int = 1

    def __post_init__(self):
        worker = integer(self.physical, "physical worker", _abi.MAX_RANKS - 1)
        capacity = integer(self.capacity, "row capacity", (1 << 31) - 1)
        rate = integer(self.rate, "worker rate", 1 << 20, 1)
        object.__setattr__(self, "physical", worker)
        object.__setattr__(self, "capacity", capacity)
        object.__setattr__(self, "rate", rate)


@dataclass(frozen=True, slots=True)
class Assignment:
    worker: Worker
    first: int
    end: int
    visits: int
    work: int
    retained: int

    @property
    def rows(self):
        return self.end - self.first

    @property
    def time(self):
        """Predicted time as an exact rational in the caller's work units."""
        return Fraction(self.work, self.worker.rate)


class _Partition:
    def __init__(self, profile, workers, row_cost, visit_cost):
        self.workers = workers
        self.rows = profile.edges
        self.visits = tuple(accumulate(profile.counts, initial=0))
        self.work = tuple(row_cost * row + visit_cost * count
                          for row, count in zip(self.rows, self.visits))
        self.bins = len(profile.counts)
        # Distinct rational loads with denominators at most M differ
        # by at least 1/M^2. Rounding UP to this integer grid preserves
        # their order and lets us compare thresholds without floats.
        self.scale = max(worker.rate for worker in workers) ** 2

    def _reaches_end(self, ticks):
        # Taking the longest admissible prefix leaves a suffix of
        # every other feasible assignment. Later owners can only
        # benefit from dropping earlier rows, even at a short tail.
        start = 0
        for worker in self.workers:
            allowance = ticks * worker.rate // self.scale
            by_space = bisect_right(self.rows, self.rows[start] + worker.capacity, start)
            by_time = bisect_right(self.work, self.work[start] + allowance, start)
            start = min(by_space, by_time) - 1
            if start == self.bins:
                return True
        return False

    def minimum(self):
        low = 0
        high = self.work[-1] * self.scale
        if not self._reaches_end(high):
            raise ValueError("worker capacities cannot fit the profile bins")
        while low < high:
            middle = (low + high) // 2
            if self._reaches_end(middle):
                high = middle
            else:
                low = middle + 1
        return low

    def _extend(self, worker, interval, ticks, scores):
        """Maximize retained rows by a moving range maximum over predecessor cuts."""
        first, end = interval
        allowance = ticks * worker.rate // self.scale
        candidates = deque()
        parents = array("i", [-1]) * (self.bins + 1)
        next_scores = [-1] * (self.bins + 1)
        for stop, row in enumerate(self.rows):
            prior = max(0, min(row, end) - first)
            if scores[stop] >= 0:
                # Keeping [start, stop) contributes the difference of
                # the overlap prefix at these two boundaries.
                score = scores[stop] - prior
                while candidates and candidates[-1][1] < score:
                    candidates.pop()
                candidates.append((stop, score))
            while candidates:
                cut, value = candidates[0]
                if (row - self.rows[cut] <= worker.capacity
                        and self.work[stop] - self.work[cut] <= allowance):
                    next_scores[stop] = prior + value
                    parents[stop] = cut
                    break
                candidates.popleft()
        return next_scores, parents

    def solve(self, existing):
        ticks = self.minimum()
        # No owner has been assigned to a nonempty prefix yet.
        scores = [0] + [-1] * self.bins
        predecessors = []
        for worker in self.workers:
            interval = existing.get(worker.physical, (0, 0))
            scores, parents = self._extend(worker, interval, ticks, scores)
            predecessors.append(parents)
        assignments = []
        stop = self.bins
        for worker, parents in zip(reversed(self.workers), reversed(predecessors)):
            cut = parents[stop]
            if cut < 0:
                raise RuntimeError("no owner assignment at the optimal threshold")
            first, end = self.rows[cut], self.rows[stop]
            visits = self.visits[stop] - self.visits[cut]
            work = self.work[stop] - self.work[cut]
            prior, last = existing.get(worker.physical, (0, 0))
            local = max(0, min(end, last) - max(first, prior))
            assignments.append(Assignment(worker, first, end, visits, work, local))
            stop = cut
        if stop or sum(item.retained for item in assignments) != scores[-1]:
            raise RuntimeError("owner assignment does not realize predicted retention")
        return tuple(reversed(assignments))


@dataclass(frozen=True, slots=True, init=False)
class Balance:
    """Choose contiguous split points for a fixed order of destination workers.

    Minimize the largest work-to-rate ratio under per-worker row
    capacities, then maximize rows retained locally among the optima.
    All splits occur at profile edges. Zero-row workers are allowed.
    """

    before: Cohort
    after: Cohort
    profile: Profile
    assignments: tuple[Assignment, ...]
    row_cost: int
    visit_cost: int

    def __init__(self, before, profile, workers, *, row_cost=1, visit_cost=1, cells=1 << 20):
        plan = instance(before, Cohort, "current cohort").optimizer
        table = instance(plan, sparse.Optimizer, "sparse optimizer").table
        if instance(profile, Profile, "profile").rows != table.rows:
            raise ValueError("profile does not cover the table")
        workers = sequence(workers, "worker resources", minimum=1)
        members = tuple(instance(worker, Worker, "worker").physical for worker in workers)
        if len(set(members)) != len(members):
            raise ValueError("duplicate destination worker")
        limit = integer(cells, "partition cells", 1 << 23, 1)
        if (len(profile.counts) + 1) * len(workers) > limit:
            raise ValueError("partition exceeds cell limit")
        row_charge = integer(row_cost, "row cost", (1 << 31) - 1)
        visit_charge = integer(visit_cost, "visit cost", (1 << 31) - 1)
        if not (row_charge or visit_charge):
            raise ValueError("at least one cost must be positive")
        existing = {physical: table.interval(i) for i, physical in enumerate(before.workers)}
        problem = _Partition(profile, workers, row_charge, visit_charge)
        assignments = problem.solve(existing)
        split = Table.split(tuple(item.rows for item in assignments), table.width,
                            dtype=table.scalar, name=table.name)
        target = sparse.Optimizer(split, plan.policy, padding=plan.layout.padding)
        object.__setattr__(self, "before", before)
        object.__setattr__(self, "after", Cohort(target, members))
        object.__setattr__(self, "profile", profile)
        object.__setattr__(self, "assignments", assignments)
        object.__setattr__(self, "row_cost", row_charge)
        object.__setattr__(self, "visit_cost", visit_charge)

    @property
    def peak(self):
        return max(item.time for item in self.assignments)

    @property
    def retained(self):
        return sum(item.retained for item in self.assignments)

    @property
    def moved(self):
        return self.profile.rows - self.retained

    def transition(self, *, limits=Limits()):
        """Compile a union transfer and compute exact optimizer traffic and storage."""
        return self.before.transition(self.after, limits=limits)
