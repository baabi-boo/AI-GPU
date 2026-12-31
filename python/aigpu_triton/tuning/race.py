# SPDX-License-Identifier: Apache-2.0
"""Counter statistics, interleaved trial order and deterministic successive elimination."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from aigpu_cc.ir.types import integer
from aigpu_cc.rv64.experiment import MAX_COMPILE, MAX_MEASUREMENTS, MAX_VARIANTS
from aigpu_cc.rv64.plan import CORES
from aigpu_cc.rv64.tune import median_twice

from ..contracts import flag, require
from .policy import MAX_CASES, OBJECTIVES, Race


def _count(value, label, limit):
    return integer(value, label, 1, limit)


def _percentile(sorted_values, percent):
    """Nearest-rank percentile, including the maximum for short samples."""
    return sorted_values[(len(sorted_values) * percent + 99) // 100 - 1]


@dataclass(frozen=True, slots=True)
class Distribution:
    n: int
    minimum: int
    maximum: int
    total: int
    twice_median: int
    p90: int
    p95: int
    four_times_mad: int

    @classmethod
    def of(cls, values) -> Distribution:
        require(type(values) in (list, tuple) and 1 <= len(values) <= MAX_MEASUREMENTS,
                "a counter sample must be nonempty and bounded")
        ordered = tuple(sorted(_count(value, "counter", CORES * ((1 << 64)-1)) for value in values))
        midpoint = median_twice(ordered)
        # Deviations may be zero, and half-integral medians are common.
        # Keep the statistic exact by taking twice the median of doubled deviations.
        doubled = sorted(abs(2*value - midpoint) for value in ordered)
        mad = doubled[(len(doubled)-1) // 2] + doubled[len(doubled) // 2]
        return cls(len(ordered), ordered[0], ordered[-1], sum(ordered), midpoint,
                   _percentile(ordered, 90), _percentile(ordered, 95), mad)

    @property
    def spread(self) -> int:
        return self.maximum - self.minimum


@dataclass(frozen=True, slots=True)
class CaseStats:
    case: int
    weight: int
    cycles: Distribution
    instructions: Distribution

    @classmethod
    def measure(cls, case: int, weight: int, cycles, instructions) -> CaseStats:
        integer(case, "case index", 0, MAX_CASES - 1)
        _count(weight, "weight", 1_000_000)
        times = Distribution.of(cycles)
        work = Distribution.of(instructions)
        require(times.n == work.n, "counter lengths differ")
        return cls(case, weight, times, work)

    def value(self, objective: str) -> int:
        if objective == "cycles":
            return self.cycles.twice_median
        if objective == "tail":
            return self.cycles.p95
        if objective == "instructions":
            return self.instructions.twice_median
        require(objective == "balanced", "unknown measurement objective")
        return self.cycles.twice_median * self.instructions.twice_median


@dataclass(frozen=True, slots=True)
class Standing:
    index: int
    cases: tuple[CaseStats, ...]
    objective: str

    def __post_init__(self):
        integer(self.index, "configuration", 0, MAX_VARIANTS - 1)
        require(type(self.cases) is tuple and 1 <= len(self.cases) <= MAX_CASES
                and all(type(c) is CaseStats and c.case == i for i, c in enumerate(self.cases)),
                "expected a complete set of per-case statistics")
        require(self.objective in OBJECTIVES, "unknown tuning objective")
        require(len({c.cycles.n for c in self.cases}) == 1, "unequal measurement counts")

    @property
    def primary(self) -> int:
        return sum(c.weight * c.value(self.objective) for c in self.cases)

    @property
    def peak_cycles(self) -> int:
        return max(c.cycles.maximum for c in self.cases)

    @property
    def median_instructions(self) -> int:
        return sum(c.weight * c.instructions.twice_median for c in self.cases)

    @property
    def rank(self) -> tuple[int, ...]:
        return self.primary, self.peak_cycles, self.median_instructions, self.index

    @property
    def repetitions(self) -> int:
        return self.cases[0].cycles.n

    def describe(self) -> dict:
        return {**asdict(self), "rank": self.rank}


def rank(standings: tuple[Standing, ...]) -> tuple[Standing, ...]:
    require(type(standings) is tuple and 1 <= len(standings) <= MAX_COMPILE
            and all(type(item) is Standing for item in standings), "expected measured standings")
    require(len({item.index for item in standings}) == len(standings), "duplicate configuration result")
    require(len({item.objective for item in standings}) == 1, "inconsistent ranking objectives")
    require(len({item.repetitions for item in standings}) == 1, "unbalanced measurement counts")
    require(len({tuple(c.weight for c in item.cases) for item in standings}) == 1,
            "case weight vectors differ")
    return tuple(sorted(standings, key=lambda item: item.rank))


def advance(standings: tuple[Standing, ...], race: Race) -> tuple[int, ...]:
    """Prune at configured cut points only, keeping indistinguishable leaders."""
    require(type(race) is Race, "expected a checked racing policy")
    ordered = rank(standings)
    first = ordered[0]
    require(first.objective == race.objective, "leaderboard uses a different objective")
    if first.repetitions not in race.cuts:
        return tuple(sorted(record.index for record in ordered))
    guaranteed = 1 + (len(ordered) - 1) // race.factor
    admitted = []
    for position, record in enumerate(ordered):
        margin = (record.primary - first.primary) * 1_000_000
        if position < guaranteed or margin <= first.primary * race.margin_ppm:
            admitted.append(record.index)
    return tuple(sorted(admitted))


def _rotate(values: tuple, step: int):
    shift = step % len(values)
    return values[shift:] + values[:shift]


@dataclass(frozen=True, slots=True)
class Trial:
    ordinal: int
    index: int
    case: int
    round: int
    warmup: bool

    def __post_init__(self):
        integer(self.ordinal, "trial ordinal", 0, MAX_MEASUREMENTS - 1)
        integer(self.index, "configuration", 0, MAX_VARIANTS - 1)
        integer(self.case, "case", 0, MAX_CASES - 1)
        _count(self.round, "round", 32)
        flag(self.warmup, "warmup")

    @property
    def location(self) -> str:
        return f"run-{self.ordinal:03d}"


def trials(active: tuple[int, ...], case_count: int, round_number: int, *,
           warmup: bool, start: int = 0) -> tuple[Trial, ...]:
    """Rotate candidate and case order independently to distribute order effects."""
    require(type(active) is tuple and 1 <= len(active) <= MAX_COMPILE
            and all(type(v) is int for v in active) and len(active) == len(set(active)),
            "expected distinct candidate indices")
    _count(case_count, "case count", MAX_CASES)
    _count(round_number, "round", 32)
    integer(start, "initial sample", 0, MAX_MEASUREMENTS - 1)
    result = []
    cases = _rotate(tuple(range(case_count)), round_number - 1)
    for case in cases:
        ordering = _rotate(tuple(sorted(active)), round_number - 1 + case)
        for index in ordering:
            result.append(Trial(start + len(result), index, case, round_number, warmup))
    return tuple(result)


@dataclass(frozen=True, slots=True)
class Round:
    number: int
    standings: tuple[Standing, ...]
    survivors: tuple[int, ...]

    @classmethod
    def finish(cls, standings: tuple[Standing, ...], policy: Race) -> Round:
        ordered = rank(standings)
        return cls(ordered[0].repetitions, ordered, advance(ordered, policy))

    @property
    def eliminated(self) -> tuple[int, ...]:
        return tuple(item.index for item in self.standings if item.index not in self.survivors)

    def describe(self) -> dict:
        return {
            "round": self.number,
            "ordered": [{"index": stat.index, "rank": stat.rank} for stat in self.standings],
            "survivors": self.survivors,
            "eliminated": self.eliminated,
        }
