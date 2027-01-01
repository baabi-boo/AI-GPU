# SPDX-License-Identifier: Apache-2.0
"""Logical rank membership and physical worker assignment during a live handoff."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .. import _abi
from .._util import instance, integer, sequence


def _workers(values, label, count=None):
    items = sequence(values, label, count or _abi.MAX_RANKS, count or 1)
    workers = tuple(integer(rank, label, _abi.MAX_RANKS - 1) for rank in items)
    if len(set(workers)) != len(workers):
        raise ValueError(f"{label} contains duplicate workers")
    return workers


def _rank(workers, physical):
    if physical in workers:
        return workers.index(physical)
    return None


@dataclass(frozen=True, slots=True)
class Member:
    """One physical worker. None means absence rather than an empty logical shard."""

    physical: int
    source: int | None
    destination: int | None

    @property
    def joining(self):
        return self.source is None

    @property
    def leaving(self):
        return self.destination is None


@dataclass(frozen=True, slots=True)
class Bridge:
    """The worker union, in the physical rank space of a separate CCL session.

    Each tuple lists the workers of one optimizer or tensor layout in
    logical rank order. Ranks can leave, join or exchange identities
    during a single redistribution.
    """

    before: tuple[int, ...]
    after: tuple[int, ...]

    def __post_init__(self):
        start = _workers(self.before, "source workers")
        target = _workers(self.after, "destination workers")
        workers = set(start).union(target)
        if max(workers) + 1 != len(workers):
            raise ValueError("the combined worker set must be numbered from zero without gaps")
        object.__setattr__(self, "before", start)
        object.__setattr__(self, "after", target)

    @property
    def size(self):
        return max(max(self.before), max(self.after)) + 1

    @classmethod
    def prefix(cls, first, second):
        """Keep existing ranks, dropping from or appending to the end."""
        start = integer(first, "source rank count", _abi.MAX_RANKS, 1)
        target = integer(second, "destination rank count", _abi.MAX_RANKS, 1)
        return cls(tuple(range(start)), tuple(range(target)))

    def check(self, source, destination):
        if len(self.before) != source or len(self.after) != destination:
            raise ValueError("bridge membership differs from ownership rank counts")
        return self

    def member(self, rank):
        index = integer(rank, "physical rank", self.size - 1)
        return Member(index, _rank(self.before, index), _rank(self.after, index))

    def reverse(self):
        return Bridge(self.after, self.before)

    def encode(self):
        return bytes((len(self.before), len(self.after), *self.before, *self.after))


def constraints(hosts, allowed):
    if allowed is None:
        return {}
    instance(allowed, Mapping, "eligible worker sets")
    if len(allowed) > len(hosts):
        raise ValueError("too many destination rank constraints")
    restrictions = {}
    for owner, choices in allowed.items():
        index = integer(owner, "destination rank", len(hosts) - 1)
        workers = frozenset(_workers(choices, "eligible workers"))
        if not workers.issubset(hosts):
            raise ValueError("eligible workers must belong to the next group")
        if index in restrictions:
            raise ValueError("duplicate destination rank constraint")
        restrictions[index] = workers
    return restrictions


class Infeasible(ValueError):
    """A set of destination ranks cannot fit into its eligible workers."""

    def __init__(self, ranks, workers):
        self.ranks = tuple(sorted(ranks))
        self.workers = tuple(sorted(workers))
        super().__init__(f"ranks {self.ranks} compete for only workers {self.workers}")


def _costs(bridge, counts, eligible):
    # Losing one byte dominates every possible assignment tie break.
    # Among optima preserve as many logical rank numbers as possible.
    old = {worker: rank for rank, worker in enumerate(bridge.before)}
    scale = len(bridge.after) + 1
    costs = []
    for destination in range(len(bridge.after)):
        options = eligible.get(destination)
        row = []
        for worker in bridge.after:
            if options is not None and worker not in options:
                row.append(None)
                continue
            prior = old.get(worker)
            local = counts[prior][destination] if prior is not None else 0
            row.append(-scale * local - int(prior == destination))
        costs.append(row)
    return costs


class _Matching:
    """Successive shortest augmenting paths for a square assignment.

    Feasible edges use Python integer costs. A forbidden edge stays
    absent even when element counts exceed a fixed-width sentinel.
    """

    def __init__(self, hosts, costs):
        self.hosts = hosts
        self.costs = costs
        self.size = len(hosts)
        self.columns = range(1, self.size + 1)
        self.dual = [0] * (self.size + 1)
        self.price = [0] * (self.size + 1)
        self.owner = [0] * (self.size + 1)

    def _extend(self, root):
        # Column zero temporarily owns this unmatched root. On
        # success the predecessor chain ends at a free real column.
        self.owner[0] = root
        current = 0
        visited = set()
        slack = [None] * (self.size + 1)
        previous = [None] * (self.size + 1)
        while self.owner[current]:
            visited.add(current)
            row = self.owner[current]
            best = None
            for column in self.columns:
                if column in visited:
                    continue
                cost = self.costs[row - 1][column - 1]
                if cost is not None:
                    reduced = cost - self.dual[row] - self.price[column]
                    if slack[column] is None or reduced < slack[column]:
                        slack[column] = reduced
                        previous[column] = current
                if slack[column] is not None and (best is None or slack[column] < slack[best]):
                    best = column
            if best is None:
                # No edge leaves the alternating tree. Its owner set
                # has one more member than the reachable worker set.
                raise Infeasible((self.owner[i] - 1 for i in visited),
                                 (self.hosts[i - 1] for i in visited if i))
            delta = slack[best]
            for column in visited:
                self.dual[self.owner[column]] += delta
                self.price[column] -= delta
            for column in self.columns:
                if column not in visited and slack[column] is not None:
                    slack[column] -= delta
            current = best
        while current:
            parent = previous[current]
            self.owner[current] = self.owner[parent]
            current = parent

    def run(self):
        for rank in self.columns:
            self._extend(rank)
        assignment = [None] * self.size
        for column in self.columns:
            assignment[self.owner[column] - 1] = self.hosts[column - 1]
        return tuple(assignment)


def choose(counts, before, hosts, allowed):
    first, second = len(counts), len(counts[0])
    before = range(first) if before is None else before
    hosts = range(second) if hosts is None else hosts
    bridge = Bridge(before, hosts).check(first, second)
    eligible = constraints(bridge.after, allowed)
    costs = _costs(bridge, counts, eligible)
    assignment = _Matching(bridge.after, costs).run()
    return Bridge(bridge.before, assignment)
