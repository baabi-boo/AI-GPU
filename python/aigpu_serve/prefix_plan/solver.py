# SPDX-License-Identifier: Apache-2.0
"""Bounded tree knapsack and lazy marginal-gain search for a prompt inventory."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import heapq

from ..errors import ResourceLimit, check, integer, state


class SearchLimit(ResourceLimit):
    """Search reached a caller-visible computation or state limit."""


@dataclass(frozen=True, slots=True)
class Budget:
    archive_bytes: int
    slots: int | None = None

    def __post_init__(self):
        object.__setattr__(self, "archive_bytes", integer(self.archive_bytes, "archive budget", 0, 1 << 47))
        if self.slots is not None:
            object.__setattr__(self, "slots", integer(self.slots, "archive slots", 0, 1 << 18))

    def accepts(self, size, count):
        return size <= self.archive_bytes and (self.slots is None or count <= self.slots)


@dataclass(frozen=True, slots=True)
class SearchLimits:
    combinations: int = 2_000_000
    states: int = 100_000
    frontier: int = 16_384
    demand_visits: int = 8_000_000

    def __post_init__(self):
        for label, maximum in (("combinations", 1 << 28), ("states", 1 << 22),
                               ("frontier", 1 << 19), ("demand_visits", 1 << 29)):
            object.__setattr__(self, label, integer(getattr(self, label), label, 1, maximum))


@dataclass(frozen=True, slots=True)
class Choice:
    size: int = 0
    count: int = 0
    saving: int = 0
    mask: int = 0

    @property
    def order(self):
        # Prefer fewer stored bytes, then fewer files, then the lower
        # preorder bit mask among equal-scoring solutions.
        return -self.saving, self.size, self.count, self.mask

    def join(self, other):
        state(not self.mask & other.mask, "overlapping subproblems")
        return Choice(self.size + other.size, self.count + other.count,
                      self.saving + other.saving, self.mask | other.mask)


@dataclass(frozen=True, slots=True)
class Search:
    choice: Choice
    bound: int
    algorithm: str
    combinations: int = 0
    states: int = 0
    demand_visits: int = 0
    fallback: str | None = None


class _Best:
    """Fenwick maximum over the number of occupied slots."""

    def __init__(self, maximum):
        self._data = [-1] * (maximum + 2)

    def through(self, slots):
        result = -1
        i = slots + 1
        while i:
            result = max(result, self._data[i])
            i -= i & -i
        return result

    def update(self, slots, value):
        i = slots + 1
        while i < len(self._data):
            self._data[i] = max(value, self._data[i])
            i += i & -i


class Exact:
    """Select an optimal subset or fail explicitly on resource exhaustion.

    For each subtree a table is conditioned on the nearest selected
    ancestor. Only its token length can affect demand that terminates
    in this subtree. Choosing the current archive resets that boundary
    for every child. Siblings have disjoint demand and share the budget.
    """

    def __init__(self, profile, budget, limits):
        self.options = profile.prefixes
        self.budget = budget
        self.limits = limits
        self.states = self.combinations = 0
        self._use_slots = budget.slots is not None and budget.slots < len(self.options)

    def _charge(self, amount):
        self.combinations += amount
        check(self.combinations <= self.limits.combinations,
              "exact combination budget exceeded", SearchLimit)

    def _prune(self, choices):
        """Eliminate solutions dominated on bytes, slots and token savings."""
        if len(choices) < 2:
            return choices
        if self._use_slots:
            choices.sort(key=lambda c: (c.size, c.count, -c.saving, c.mask))
            best = _Best(max(c.count for c in choices))
        else:
            choices.sort(key=lambda c: (c.size, -c.saving, c.count, c.mask))
            best = _Best(0)
        kept = []
        for option in choices:
            count = option.count if self._use_slots else 0
            if option.saving > best.through(count):
                best.update(count, option.saving)
                kept.append(option)
                check(len(kept) <= self.limits.frontier, "exact frontier exhausted", SearchLimit)
        return kept

    def _combine(self, left, right):
        self._charge(len(left) * len(right))
        values = []
        for a in left:
            for b in right:
                if self.budget.accepts(a.size + b.size, a.count + b.count):
                    values.append(a.join(b))
                    if len(values) == 2 * self.limits.frontier:
                        values = self._prune(values)
        return self._prune(values)

    def _descend(self, initial, children, owner, tables):
        scores = [initial]
        for child in children:
            scores = self._combine(scores, tables[child][owner])
        return scores

    def _solve(self, i, children, tables):
        current = self.options[i]
        select = []
        if self.budget.accepts(current.cost, 1):
            value = Choice(current.cost, 1, current.demand.saving(current.length), 1 << i)
            select = self._descend(value, children, i, tables)

        frontier = {}
        ancestor = current.parent
        while True:
            self._charge(1 + len(select))
            length = self.options[ancestor].length if ancestor >= 0 else 0
            initial = Choice(saving=current.demand.saving(length))
            skip = self._descend(initial, children, ancestor, tables)
            scores = self._prune(skip + select)
            self.states += len(scores)
            check(self.states <= self.limits.states, "exact state budget exceeded", SearchLimit)
            frontier[ancestor] = scores
            if ancestor < 0:
                break
            ancestor = self.options[ancestor].parent
        return frontier

    def run(self):
        roots = []
        children = [[] for _ in self.options]
        for i, option in enumerate(self.options):
            if option.parent < 0:
                roots.append(i)
            else:
                children[option.parent].append(i)
        tables = {}
        for i in reversed(range(len(self.options))):
            tables[i] = self._solve(i, children[i], tables)
            for child in children[i]:
                del tables[child]
        candidates = self._descend(Choice(), roots, -1, tables)
        best = min(candidates, key=lambda c: c.order)
        return Search(best, best.saving, "exact", self.combinations, self.states)


class Greedy:
    """Lazy density ordering with an independent best-single-file trial.

    Increasing the best prefix for any demand group can only decrease
    another file's marginal savings. Cached gains are therefore upper
    bounds. An item at the head of the heap is reconsidered against the
    current coverage before committing its storage.
    """

    def __init__(self, profile, budget, limits):
        self.options = profile.prefixes
        self.available = profile.available
        self.profile = profile
        self.budget = budget
        self.limits = limits
        self.visits = 0
        self.current = [0] * len(self.options)

    def _gain(self, index, *, apply=False):
        candidate = self.options[index]
        self.visits += candidate.stop - index
        check(self.visits <= self.limits.demand_visits,
              "marginal demand visit budget exceeded", SearchLimit)
        increase = 0
        for i in range(index, candidate.stop):
            value = self.options[i].demand.saving(candidate.length)
            if value > self.current[i]:
                increase += value - self.current[i]
                if apply:
                    self.current[i] = value
        return increase

    @staticmethod
    def _priority(index, cost, gain, epoch):
        return -Fraction(gain, cost), -gain, cost, index, epoch

    def _bound(self, entries):
        # Ignore overlapping prompts and allow a fractional last file.
        remaining = self.budget.archive_bytes
        total = 0
        for _, negative, cost, _, _ in sorted(entries):
            if cost > remaining:
                total += (-negative * remaining) // cost
                break
            total -= negative
            remaining -= cost
        limit = min(self.available, total)
        if self.budget.slots is not None:
            gains = (-item[1] for item in entries)
            limit = min(limit, sum(heapq.nlargest(self.budget.slots, gains)))
        return limit

    def run(self):
        heap = []
        single = Choice()
        for i, option in enumerate(self.options):
            if self.budget.accepts(option.cost, 1):
                value = self._gain(i)
                if value:
                    heap.append(self._priority(i, option.cost, value, 0))
                    choice = Choice(option.cost, 1, value, 1 << i)
                    if choice.order < single.order:
                        single = choice
        bound = self._bound(heap)
        heapq.heapify(heap)
        solution = Choice()
        while heap:
            _, negative, cost, index, epoch = heapq.heappop(heap)
            if not self.budget.accepts(solution.size + cost, solution.count + 1):
                continue
            if epoch != solution.count:
                value = self._gain(index)
                state(value <= -negative, "marginal gains increased")
                if value:
                    heapq.heappush(heap, self._priority(index, cost, value, solution.count))
                continue
            gain = self._gain(index, apply=True)
            state(gain == -negative, "stale marginal gain")
            solution = solution.join(Choice(cost, 1, gain, 1 << index))
        # A later, deeper selection can supersede every request for
        # a cheap parent. Exclude such files from the published set.
        usage = iter(self.profile.usage(solution.mask))
        selected = Choice()
        for i, option in enumerate(self.options):
            if solution.mask & (1 << i):
                used = next(usage)
                state(used.ticket == option.ticket, "usage order mismatch")
                if used.requests:
                    selected = selected.join(Choice(option.cost, 1, used.saved_tokens, 1 << i))
        state(selected.saving == solution.saving, "greedy attribution mismatch")
        best = min(single, selected, key=lambda c: c.order)
        return Search(best, bound, "greedy", demand_visits=self.visits)
