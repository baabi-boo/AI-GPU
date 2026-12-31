# SPDX-License-Identifier: Apache-2.0
"""Compare finalists and diagnose a verified race using common measurement rounds."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from fractions import Fraction
from itertools import combinations

from aigpu_cc.ir.types import MAX_ADDRESS, integer
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64.plan import LOCAL_BYTES, MAX_ARENA, MAX_STAGES

from ..contracts import require
from .policy import OBJECTIVES
from .race import CaseStats, Standing
from .study import Study


def rational(value: Fraction) -> dict:
    return {"numerator": value.numerator, "denominator": value.denominator}


def _unit(objective: str):
    require(type(objective) is str and objective in OBJECTIVES, "unknown study objective")
    if objective == "tail":
        return 1
    if objective == "balanced":
        return 4
    return 2


def case_cost(case: CaseStats, objective: str) -> Fraction:
    """Undo the integer scaling of a rank without rounding half-cycle medians."""
    return Fraction(case.value(objective), _unit(objective))


def average_cost(standing: Standing, objective: str) -> Fraction:
    total = sum(c.weight * c.value(objective) for c in standing.cases)
    return Fraction(total, _unit(objective) * sum(c.weight for c in standing.cases))


@dataclass(frozen=True, slots=True)
class Envelope:
    """Hard limits on measured peaks and static resources for a single configuration."""

    max_cycles: int = (1 << 64) - 1
    max_local: int = LOCAL_BYTES
    max_arena: int = MAX_ARENA
    max_image: int = MAX_ADDRESS
    max_stages: int = MAX_STAGES
    min_repetitions: int = 1
    max_spread_ppm: int | None = None

    def __post_init__(self):
        integer(self.max_cycles, "per-case cycle limit", 1, (1 << 64) - 1)
        integer(self.max_local, "local memory limit", 0, LOCAL_BYTES)
        integer(self.max_arena, "arena byte limit", 1, MAX_ARENA)
        integer(self.max_image, "image byte limit", 1, MAX_ADDRESS)
        integer(self.max_stages, "stage limit", 1, MAX_STAGES)
        integer(self.min_repetitions, "minimum measurement count", 1, 32)
        if self.max_spread_ppm is not None:
            integer(self.max_spread_ppm, "maximum cycle spread in ppm", 0, MAX_ADDRESS)

    def violations(self, item: Point) -> tuple[str, ...]:
        reasons = []
        for name, used in (
            ("max_cycles", item.peak_cycles),
            ("max_local", item.max_local),
            ("max_arena", item.arena_bytes),
            ("max_image", item.image_bytes),
            ("max_stages", item.stages),
        ):
            if used > getattr(self, name):
                reasons.append(name)
        if item.repetitions < self.min_repetitions:
            reasons.append("min_repetitions")
        if self.max_spread_ppm is not None and item.spread_ppm > self.max_spread_ppm:
            reasons.append("max_spread_ppm")
        if not item.completed:
            reasons.append("eliminated")
        return tuple(reasons)


@dataclass(frozen=True, slots=True)
class Point:
    """One candidate's last cumulative standing and resource footprint."""

    index: int
    completed: bool
    repetitions: int
    objective: str
    average: Fraction
    peak_cycles: int
    spread_ppm: int
    median_instructions: Fraction
    static_score: int
    arena_bytes: int
    max_local: int
    image_bytes: int
    stages: int
    min_active_cores: int
    max_active_cores: int
    max_core_imbalance_ppm: int
    max_absolute_finite: float
    nonexact_outputs: int
    measured_host_ns: int

    @classmethod
    def inspect(cls, study: Study, index: int, objective: str) -> Point:
        require(type(study) is Study, "expected a verified study")
        forecast = study.selection.forecast(index)
        standing = study.board.last(index)
        samples = study.board.measured(index)
        require(bool(samples), "unmeasured configuration")
        # Round upward, so an integral limit never admits excess spread.
        spread = max(
            (c.cycles.spread * 2_000_000 + c.cycles.twice_median - 1) // c.cycles.twice_median
            for c in standing.cases
        )
        active = [s.active_cores for s in samples]
        imbalance = []
        for sample in samples:
            maximum = max(sample.instructions_per_core)
            total = sum(sample.instructions_per_core)
            # Includes idle cores. Zero indicates equal instruction counts.
            capacity = maximum * len(sample.instructions_per_core)
            imbalance.append((capacity - total) * 1_000_000 // capacity)
        checks = tuple(s.checks.cross_check.baseline for s in samples)
        return cls(
            index, index in study.board.order, standing.repetitions, objective,
            average_cost(standing, objective), standing.peak_cycles, spread,
            average_cost(standing, "instructions"), forecast.score, forecast.arena_bytes,
            forecast.max_local, study.image(index).image_bytes, forecast.stages,
            min(active), max(active), max(imbalance), max(c.max_absolute_finite for c in checks),
            sum(c.tensors - c.exact_tensors for c in checks), sum(s.host_elapsed_ns for s in samples),
        )

    @property
    def order(self):
        return self.average, self.peak_cycles, self.median_instructions, self.index

    @property
    def dimensions(self):
        return (
            self.average, self.peak_cycles, self.median_instructions,
            self.arena_bytes, self.max_local, self.image_bytes,
        )

    def dominates(self, other: Point) -> bool:
        require(type(other) is Point and self.objective == other.objective,
                "cannot compare different objectives")
        require(self.repetitions == other.repetitions, "unbalanced measurements")
        a, b = self.dimensions, other.dimensions
        return a != b and all(x <= y for x, y in zip(a, b, strict=True))

    def describe(self) -> dict:
        return {**asdict(self), "average": rational(self.average),
                "median_instructions": rational(self.median_instructions)}


@dataclass(frozen=True, slots=True)
class Contrast:
    """Candidate versus reference over matched repetitions, excluding all warmups."""

    reference: int
    candidate: int
    objective: str
    rounds: int
    pairs: int
    wins: int
    losses: int
    equal: int
    ratio: Fraction
    case_ratios: tuple[Fraction, ...]
    same_readbacks: int

    @classmethod
    def compare(cls, study: Study, reference: int, candidate: int,
                objective: str = "cycles") -> Contrast:
        require(type(study) is Study, "expected a verified study")
        study.selection.forecast(reference)
        study.selection.forecast(candidate)
        board = study.board
        # The last common cumulative ranking contains exactly the same
        # rounds for both variants, even if the baseline was eliminated.
        common = min(board.last(reference).repetitions, board.last(candidate).repetitions)
        standings = {s.index: s for s in board.rounds[common-1].standings}
        first, second = standings[reference], standings[candidate]
        ratios = tuple(
            case_cost(a, objective) / case_cost(b, objective)
            for a, b in zip(first.cases, second.cases, strict=True)
        )

        def observations(index):
            return {(s.trial.case, s.trial.round): s for s in board.measured(index)
                    if s.trial.round <= common}

        def value(obs):
            if objective == "balanced":
                return obs.cycles * obs.instructions
            if objective == "instructions":
                return obs.instructions
            return obs.cycles

        left, right = observations(reference), observations(candidate)
        require(left.keys() == right.keys() and len(left) == common * len(board.weights),
                "missing measurements for paired comparison")
        wins = sum(value(right[k]) < value(left[k]) for k in left)
        losses = sum(value(right[k]) > value(left[k]) for k in left)
        same = sum(left[k].checks.outputs_sha256 == right[k].checks.outputs_sha256 for k in left)
        return cls(reference, candidate, objective, common, len(left), wins, losses,
                   len(left) - wins - losses, average_cost(first, objective) / average_cost(second, objective),
                   ratios, same)

    def describe(self) -> dict:
        return {
            **asdict(self), "ratio": rational(self.ratio),
            "case_ratios": [rational(x) for x in self.case_ratios],
        }


@dataclass(frozen=True, slots=True)
class Agreement:
    """How often the static ordering predicts measured order on a common prefix."""

    rounds: int
    candidates: int
    concordant: int
    discordant: int
    static_ties: int
    measured_ties: int
    joint_ties: int
    predicted_first: int
    measured_first: int
    relative_cost: Fraction

    @classmethod
    def inspect(cls, study: Study, rounds: int, objective: str) -> Agreement:
        require(type(study) is Study, "expected a verified study")
        number = integer(rounds, "rounds", 1, len(study.board.rounds))
        row = study.board.rounds[number-1]
        actual = {s.index: average_cost(s, objective) for s in row.standings}
        static = {i: study.selection.forecast(i).score for i in actual}
        concordant = discordant = static_ties = measured_ties = joint_ties = 0
        for i, j in combinations(actual, 2):
            predicted = static[i] - static[j]
            delta = actual[i] - actual[j]
            if predicted == delta == 0:
                joint_ties += 1
            elif predicted == 0:
                static_ties += 1
            elif delta == 0:
                measured_ties += 1
            elif (predicted < 0) == (delta < 0):
                concordant += 1
            else:
                discordant += 1
        forecast = min(static, key=lambda k: (static[k], k))
        fastest = min(actual, key=lambda k: (actual[k], k))
        return cls(number, len(actual), concordant, discordant, static_ties, measured_ties, joint_ties,
                   forecast, fastest, actual[forecast] / actual[fastest])

    def describe(self):
        return {**asdict(self), "relative_cost": rational(self.relative_cost)}


@dataclass(frozen=True, slots=True)
class Analysis:
    study_sha256: str
    objective: str
    envelope: Envelope
    points: tuple[Point, ...]
    agreement: tuple[Agreement, ...]
    contrasts: tuple[Contrast, ...]

    @classmethod
    def compute(cls, study: Study, *, objective: str | None = None,
                envelope: Envelope = Envelope()) -> Analysis:
        require(type(study) is Study and type(envelope) is Envelope,
                "expected a verified study and resource envelope")
        if objective is None:
            objective = study.board.best.objective
        selected = study.selection.selected
        points = tuple(Point.inspect(study, i, objective) for i in selected)
        agreement = tuple(Agreement.inspect(study, r.number, objective) for r in study.board.rounds)
        baseline = study.selection.design.space.baseline
        contrasts = ()
        if baseline in selected:
            contrasts = tuple(Contrast.compare(study, baseline, i, objective)
                              for i in selected if i != baseline)
        return cls(study.digest(), objective, envelope, points, agreement, contrasts)

    @property
    def eligible(self) -> tuple[Point, ...]:
        valid = (item for item in self.points if not self.envelope.violations(item))
        return tuple(sorted(valid, key=lambda item: item.order))

    @property
    def frontier(self) -> tuple[Point, ...]:
        items = self.eligible
        return tuple(p for p in items if not any(q.dominates(p) for q in items))

    def choose(self) -> Point:
        if not self.eligible:
            raise CapacityError("no fully measured configuration meets the deployment envelope")
        return self.eligible[0]

    def describe(self):
        return {
            "study_sha256": self.study_sha256,
            "objective": self.objective,
            "envelope": asdict(self.envelope),
            "eligible": [p.index for p in self.eligible],
            "pareto": [p.index for p in self.frontier],
            "points": [{**p.describe(), "violations": self.envelope.violations(p)} for p in self.points],
            "agreement": [a.describe() for a in self.agreement],
            "baseline_comparisons": [c.describe() for c in self.contrasts],
        }
