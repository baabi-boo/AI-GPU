# SPDX-License-Identifier: Apache-2.0
"""Exact bounded rank selection for a collection of independently factored matrices."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import reduce
import math
import sys

from ..ir import InvalidIR
from ..ir.types import MAX_ADDRESS, check_name, integer
from .config import MAX_RANK, MAX_TARGETS


@dataclass(frozen=True, slots=True)
class Curve:
    """Squared Frobenius residuals at ranks zero through the largest allowed rank."""

    name: str
    per_rank_bytes: int
    residuals: tuple[float, ...]
    fixed_bytes: int = 0
    minimum: int = 1

    def __post_init__(self):
        check_name(self.name, "rank curve")
        integer(self.per_rank_bytes, "bytes per rank", 1, MAX_ADDRESS)
        integer(self.fixed_bytes, "fixed adapter bytes", 0, MAX_ADDRESS)
        if type(self.residuals) not in (tuple, list) or not 2 <= len(self.residuals) <= MAX_RANK+1:
            raise InvalidIR("provide one residual per rank including the unadapted baseline")
        previous = sys.float_info.max/MAX_TARGETS
        for error in self.residuals:
            if type(error) not in (int, float) or not 0 <= error <= previous:
                raise InvalidIR("residuals must be bounded, nonnegative and non-increasing")
            previous = error
        object.__setattr__(self, "residuals", tuple(float(x) for x in self.residuals))
        integer(self.minimum, "minimum adapter rank", 1, self.maximum)

    @property
    def maximum(self):
        return len(self.residuals)-1

    def bytes(self, rank):
        integer(rank, "rank choice", self.minimum, self.maximum)
        return self.fixed_bytes+rank*self.per_rank_bytes

    @property
    def minimum_bytes(self):
        return self.bytes(self.minimum)

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Search:
    """Hard ceilings on the exact Pareto search. Exhaustion is an explicit failure."""

    max_frontier: int = 32768
    max_candidates: int = 2_000_000
    max_live_entries: int = 131072
    max_rank_slots: int = 4_194_304

    def __post_init__(self):
        integer(self.max_frontier, "rank frontier", 1, 1 << 20)
        integer(self.max_candidates, "rank candidates", 1, 1 << 30)
        integer(self.max_live_entries, "live rank search states", 1, 1 << 24)
        integer(self.max_rank_slots, "live rank vector slots", 1, 1 << 30)


@dataclass(frozen=True, slots=True)
class Assignment:
    name: str
    rank: int
    parameter_bytes: int
    original_squared: float
    residual_squared: float

    @property
    def relative_residual(self):
        if not self.original_squared:
            return 0.
        # Take square roots separately. Squared errors may differ by
        # more than the dynamic range of their unsquared ratio.
        return math.sqrt(self.residual_squared)/math.sqrt(self.original_squared)

    def describe(self):
        return {**asdict(self), "relative_residual": self.relative_residual}


@dataclass(frozen=True, slots=True)
class Selection:
    assignments: tuple[Assignment, ...]
    byte_limit: int
    candidates: int
    peak_frontier: int

    @property
    def ranks(self):
        return {item.name: item.rank for item in self.assignments}

    @property
    def parameter_bytes(self):
        return sum(item.parameter_bytes for item in self.assignments)

    @property
    def residual_squared(self):
        return math.fsum(item.residual_squared for item in self.assignments)

    @property
    def original_squared(self):
        return math.fsum(item.original_squared for item in self.assignments)

    def describe(self):
        return {
            "ranks": self.ranks, "assignments": [item.describe() for item in self.assignments],
            "byte_limit": self.byte_limit, "parameter_bytes": self.parameter_bytes,
            "candidates": self.candidates, "peak_frontier": self.peak_frontier,
            "residual_squared": self.residual_squared, "original_squared": self.original_squared,
        }


def _exact(values):
    """Express all finite binary64 costs as integers in units of a common binary quantum."""
    # Every denominator from as_integer_ratio is a power of two.
    bits = max(x.as_integer_ratio()[1].bit_length() for row in values for x in row)
    result = []
    for row in values:
        exact = []
        for x in row:
            numerator, denominator = x.as_integer_ratio()
            exact.append(numerator << (bits-denominator.bit_length()))
        result.append(tuple(exact))
    return result


def _choices(curve, remaining):
    """Discard larger ranks with exactly the same residual."""
    previous = None
    for rank in range(curve.minimum, curve.maximum+1):
        cost = curve.bytes(rank)-curve.minimum_bytes
        if cost > remaining:
            break
        if previous != curve.residuals[rank]:
            yield rank, cost
            previous = curve.residuals[rank]


def _frontier(table, limit):
    # Sorted increasing cost, retain only strict improvements. Every
    # discarded prefix can be replaced without changing later choices.
    keep = {}
    smallest = None
    for cost in sorted(table):
        current = table[cost]
        if smallest is None or current[0] < smallest:
            keep[cost] = current
            smallest = current[0]
            if len(keep) > limit:
                raise InvalidIR("rank choice frontier exceeds search budget")
    return keep


def select(curves, byte_limit, *, search=Search()):
    """Minimize total residual, then bytes and finally the rank vector by parameter name.

    Scores use exact sums of the supplied binary64 values so a very
    large irreducible error on one layer cannot erase useful choices
    on another. This optimum concerns the supplied curves before
    factor storage rounding or direction normalization.
    """
    integer(byte_limit, "adapter byte limit", 1, MAX_ADDRESS)
    if type(search) is not Search:
        raise InvalidIR("expected checked rank search limits")
    if (type(curves) not in (list, tuple) or not 1 <= len(curves) <= MAX_TARGETS
            or not all(type(item) is Curve for item in curves)):
        raise InvalidIR("expected a bounded set of rank curves")
    if len(set(c.name for c in curves)) != len(curves):
        raise InvalidIR("duplicate curve name")
    curves = tuple(sorted(curves, key=lambda x: x.name))
    left = byte_limit-sum(c.minimum_bytes for c in curves)
    if left < 0:
        raise InvalidIR("minimum ranks exceed the parameter byte limit")
    if sum(len(c.residuals) for c in curves) > search.max_candidates:
        raise InvalidIR("rank inventory exceeds candidate limit")
    tails = _exact([c.residuals for c in curves])
    unit = reduce(math.gcd, (c.per_rank_bytes for c in curves))
    frontier = {0: (0, ())}
    candidates = 0
    peak = 1
    for depth, (curve, residuals) in enumerate(zip(curves, tails, strict=True), 1):
        options = tuple(_choices(curve, left))
        table = {}
        for used, (error, ranks) in frontier.items():
            for rank, cost in options:
                key = used+cost//unit
                if key*unit > left:
                    break
                candidates += 1
                if candidates > search.max_candidates:
                    raise InvalidIR("rank search exceeds candidate limit")
                if key not in table:
                    if len(frontier)+len(table)+1 > search.max_live_entries:
                        raise InvalidIR("rank search exceeds live entry limit")
                    if (depth-1)*len(frontier)+depth*(len(table)+1) > search.max_rank_slots:
                        raise InvalidIR("rank search exceeds live vector slot limit")
                value = (error+residuals[rank], (*ranks, rank))
                if key not in table or value < table[key]:
                    table[key] = value
        frontier = _frontier(table, search.max_frontier)
        peak = max(peak, len(frontier))
    winner = min(frontier, key=lambda k: (frontier[k][0], k))
    ranks = frontier[winner][1]
    assignments = tuple(
        Assignment(c.name, r, c.bytes(r), c.residuals[0], c.residuals[r])
        for c, r in zip(curves, ranks, strict=True)
    )
    return Selection(assignments, byte_limit, candidates, peak)
