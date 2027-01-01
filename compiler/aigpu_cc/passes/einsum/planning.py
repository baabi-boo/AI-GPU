# SPDX-License-Identifier: Apache-2.0
"""Search bounded contraction trees without allocating the tensors being planned."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from itertools import combinations

from ...ir import InvalidIR
from ...ir.types import MAX_ADDRESS, MAX_RANK, integer

from .equation import Equation
from .lowering import contract, operand
from .recipe import Cost, Precision, Recipe


class SearchExhausted(InvalidIR):
    """The search itself exceeded a caller-specified limit."""


class Infeasible(InvalidIR):
    """No explored plan satisfied the shape and payload constraints."""


class Strategy(str, Enum):
    EXACT = "exact"
    GREEDY = "greedy"


class Objective(str, Enum):
    FLOPS = "flops"
    TRAFFIC = "traffic"
    PEAK = "peak"

    def key(self, cost):
        if self == Objective.PEAK:
            return cost.peak, cost.flops, cost.traffic
        if self == Objective.TRAFFIC:
            return cost.traffic, cost.flops, cost.peak
        return cost.flops, cost.traffic, cost.peak


@dataclass(frozen=True, slots=True)
class Limits:
    """Logical intermediate payload and explicit search limits, all inclusive."""

    largest: int = 1 << 30
    peak: int = 4 << 30
    traffic: int = 64 << 30
    flops: int = 1 << 46
    splits: int = 65536
    trials: int = 262144
    comparisons: int = 1 << 21
    states: int = 65536

    def __post_init__(self):
        for name, maximum in (
                ("largest", MAX_ADDRESS), ("peak", 1 << 56), ("traffic", 1 << 60),
                ("flops", 1 << 100), ("splits", 1 << 22), ("trials", 1 << 24),
                ("comparisons", 1 << 29), ("states", 1 << 20)):
            integer(getattr(self, name), name, 1, maximum)

    def rejection(self, cost: Cost):
        for name in ("largest", "peak", "traffic", "flops"):
            observed = getattr(cost, name)
            limit = getattr(self, name)
            if observed > limit:
                return f"{name} {observed} exceeds {limit}"
        return None


@dataclass(frozen=True, slots=True)
class Policy:
    strategy: Strategy = Strategy.EXACT
    objective: Objective = Objective.FLOPS
    precision: Precision = Precision.AUTO
    limits: Limits = Limits()

    def __post_init__(self):
        if type(self.limits) is not Limits:
            raise InvalidIR("expected contraction limits")
        for name, kind in (("strategy", Strategy), ("objective", Objective), ("precision", Precision)):
            try:
                object.__setattr__(self, name, kind(getattr(self, name)))
            except (ValueError, TypeError) as exc:
                raise InvalidIR(f"unknown contraction {name}") from exc

    def describe(self):
        return {
            "strategy": self.strategy.value, "objective": self.objective.value,
            "precision": self.precision.value, "limits": asdict(self.limits),
        }


@dataclass(frozen=True, slots=True)
class Step:
    """One normalized operand or a pair of children evaluated exactly once each."""

    mask: int
    recipe: Recipe
    cost: Cost
    left: Step | None = None
    right: Step | None = None
    right_first: bool = False

    @property
    def leaf(self):
        return self.left is None

    @property
    def path(self):
        if self.leaf:
            return self.mask.bit_length()-1
        return self.left.path, self.right.path

    def ordered(self):
        """Yield a legal serial program, retaining at most one child across its sibling."""
        if not self.leaf:
            first, second = (self.right, self.left) if self.right_first else (self.left, self.right)
            yield from first.ordered()
            yield from second.ordered()
        yield self

    def describe(self, *, details=False):
        pair = () if self.leaf else (self.left.mask, self.right.mask)
        return {
            "mask": self.mask, "inputs": pair, "right_first": self.right_first,
            "subtree": self.cost.describe(),
            **self.recipe.describe(details=details),
        }


@dataclass(slots=True)
class _Stats:
    subsets: int = 0
    splits: int = 0
    failed_shapes: int = 0
    trials: int = 0
    rejected: int = 0
    comparisons: int = 0
    discarded: int = 0
    states: int = 0
    widest: int = 0


def _dominates(a: Cost, b: Cost):
    return a.flops <= b.flops and a.traffic <= b.traffic and a.peak <= b.peak


def _joins(mask):
    """Each nontrivial split, in both orientations, exactly once."""
    part = (mask-1) & mask
    while part:
        yield mask ^ part, part
        part = (part-1) & mask


def _step(left: Step, right: Step, recipe: Recipe):
    # Both orientations of the matrix operation are separate trials.
    # Evaluation order within an orientation changes only the live peak.
    ab = left.cost.follow(right.cost, recipe.cost)
    ba = right.cost.follow(left.cost, recipe.cost)
    reverse = ba.peak < ab.peak
    return Step(left.mask | right.mask, recipe, ba if reverse else ab, left, right, reverse)


def _validate_path(path, count):
    """Accept nested binary pairs and a single zero-based operand index per leaf."""
    visited = set()

    def node(item, depth):
        if depth >= count:
            raise InvalidIR("contraction path is deeper than a binary tree over the inputs")
        if type(item) in (list, tuple) and len(item) == 2:
            return tuple(node(child, depth+1) for child in item)
        index = integer(item, "path operand", 0, count-1)
        if index in visited:
            raise InvalidIR(f"operand {index} appears twice in path")
        visited.add(index)
        return index

    result = node(path, 0)
    if len(visited) != count:
        raise InvalidIR("path does not consume every operand")
    return result


class Planner:
    """One-shot optimizer. Retained alternatives are immutable and share child trees."""

    def __init__(self, equation: Equation, policy: Policy):
        if type(equation) is not Equation or type(policy) is not Policy:
            raise InvalidIR("expected an equation and a contraction policy")
        self.equation = equation
        self.policy = policy
        self.stats = _Stats()
        self.failure = ""
        self._leaves = []

    def _increment(self, name):
        value = getattr(self.stats, name)+1
        limit = getattr(self.policy.limits, name)
        if value > limit:
            raise SearchExhausted(f"contraction search exceeded {name} limit {limit}")
        setattr(self.stats, name, value)

    def _leaf(self, index):
        try:
            recipe = operand(self.equation, index)
        except InvalidIR as exc:
            raise Infeasible(f"cannot process operand {index}: {exc}") from exc
        reason = self.policy.limits.rejection(recipe.cost)
        if reason is not None:
            raise Infeasible(f"operand {index} fails limits: {reason}")
        self._increment("states")
        return Step(1 << index, recipe, recipe.cost)

    def _join(self, left, right):
        """Generate all child combinations from one ordered subset partition."""
        self._increment("splits")
        a = left[0]
        b = right[0]
        axes = self.equation.boundary(a.mask | b.mask)
        try:
            if len(axes) > MAX_RANK:
                raise InvalidIR(f"intermediate needs {len(axes)} axes")
            op = contract(axes, a.recipe, b.recipe, self.policy.precision)
        except InvalidIR as exc:
            self.stats.failed_shapes += 1
            self.failure = str(exc)
            return
        for x in left:
            for y in right:
                self._increment("trials")
                alternative = _step(x, y, op)
                reason = self.policy.limits.rejection(alternative.cost)
                if reason is not None:
                    self.failure = reason
                    self.stats.rejected += 1
                    continue
                yield alternative

    def _retain(self, frontier, trial):
        """All trees of this subset present identical axes, dtype and retained bytes.

        Thus any parent has the same local recipe regardless of which
        tree produced the operand. Parent costs are monotone in both
        children's flops, traffic and peak. One no-worse alternative is
        enough for any future objective and all three cumulative caps.
        """
        dominated = []
        for index, prior in enumerate(frontier):
            self._increment("comparisons")
            if _dominates(prior.cost, trial.cost):
                self.stats.discarded += 1
                return
            if _dominates(trial.cost, prior.cost):
                dominated.append(index)
        for index in reversed(dominated):
            del frontier[index]
        self.stats.discarded += len(dominated)
        self._increment("states")
        frontier.append(trial)
        self.stats.widest = max(self.stats.widest, len(frontier))

    def _exact(self):
        table = {item.mask: [item] for item in self._leaves}
        for size in range(2, len(self._leaves)+1):
            for subset in combinations(range(len(self._leaves)), size):
                mask = sum(1 << i for i in subset)
                frontier = []
                for a, b in _joins(mask):
                    if a not in table or b not in table:
                        # Count impossible partitions too, so rank failures
                        # cannot sidestep the exponential search budget.
                        self._increment("splits")
                        continue
                    for trial in self._join(table[a], table[b]):
                        self._retain(frontier, trial)
                self.stats.subsets += 1
                if frontier:
                    table[mask] = frontier
        return table.get(self.equation.full, [])

    def _greedy(self):
        active = list(self._leaves)
        while len(active) > 1:
            best = None
            for first in active:
                for second in active:
                    if first is second:
                        continue
                    for trial in self._join([first], [second]):
                        # Score newly incurred work independent of historical
                        # costs. Prefer shrinking larger operands on a tie.
                        local = trial.recipe.cost
                        freed = first.recipe.output.type.nbytes+second.recipe.output.type.nbytes
                        key = (self.policy.objective.key(local), local.retained-freed, first.mask, second.mask)
                        if best is None or key < best[0]:
                            best = key, trial
            if best is None:
                return []
            winner = best[1]
            self.stats.subsets += 1
            self._increment("states")
            active = [x for x in active if not x.mask & winner.mask]+[winner]
        return active

    def _specified(self, node):
        if type(node) is int:
            return self._leaves[node]
        a, b = (self._specified(child) for child in node)
        result = next(self._join([a], [b]), None)
        if result is None:
            raise Infeasible(f"requested pair {a.path}, {b.path} fails: {self.failure}")
        self.stats.subsets += 1
        self._increment("states")
        return result

    def run(self, path=None):
        count = len(self.equation.terms)
        path = _validate_path(path, count) if path is not None else None
        if path is None and self.policy.strategy == Strategy.EXACT:
            # Each operand may belong to L, R or neither. Exclude empty
            # L or R by inclusion-exclusion before constructing the table.
            required = 3**count-2*(2**count)+1
            if required > self.policy.limits.splits:
                raise SearchExhausted(f"exact search requires {required} splits, "
                                      f"limit {self.policy.limits.splits}")
        self._leaves = [self._leaf(i) for i in range(count)]
        self.stats.subsets = count
        self.stats.widest = 1
        if path is not None:
            roots = [self._specified(path)]
        elif self.policy.strategy == Strategy.EXACT:
            roots = self._exact()
        else:
            roots = self._greedy()
        if not roots:
            raise Infeasible(f"{self.policy.strategy.value} search found no feasible tree"
                             f" (last rejection: {self.failure})")
        return tuple(sorted(roots, key=lambda root: self.policy.objective.key(root.cost)))
