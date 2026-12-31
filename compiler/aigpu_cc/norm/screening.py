# SPDX-License-Identifier: Apache-2.0
"""Admission of normalization reductions against bounded, complete calibration cases.

Every row is compared with the same compensated FP64 target, including the
original typed residual boundary. Numerical admissibility, schedule resource
limits and estimated work are separate decisions.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import hashlib
import math

from ..ir import Graph, InvalidIR, Tensor
from ..ir.codec import encode_json
from ..ir.types import integer
from ..passes import CapacityError
from ..tile.block import LANES
from .planner import Program, lower
from .precision import Errors, Trial, isolate, study
from .signature import Algorithm, Problem, check_segments


def _threshold(value, role):
    if value is None:
        return
    if (type(value) not in (int, float) or value < 0 or value > 1e300
            or not math.isfinite(value)):
        raise InvalidIR(f"{role} must be finite, nonnegative and at most 1e300")


@dataclass(frozen=True, slots=True)
class Thresholds:
    """All limits are inclusive. None disables that individual check.

    A zero code allowance compares to the codec *after* rounding the
    compensated baseline through the declared output type. Additional
    absolute error bounds compare against the unrounded baseline.
    """

    changed_codes: int | None = 0
    changed_scales: int | None = 0
    max_normalized: float | None = None
    rms_normalized: float | None = None
    max_reconstructed: float | None = None
    rms_reconstructed: float | None = None

    def __post_init__(self):
        for name in ("changed_codes", "changed_scales"):
            value = getattr(self, name)
            if value is not None:
                integer(value, name, 0, (1 << 63)-1)
        for name in ("max_normalized", "rms_normalized", "max_reconstructed", "rms_reconstructed"):
            _threshold(getattr(self, name), name)

    def violations(self, result: Measurements) -> tuple[str, ...]:
        if type(result) is not Measurements:
            raise InvalidIR("expected calibration measurements")
        reasons = []
        if result.nonfinite:
            reasons.append("nonfinite")
        for name, limit in asdict(self).items():
            if limit is None:
                continue
            if name.startswith("max_") or name.startswith("rms_"):
                metric, quantity = name.split("_", 1)
                summary = getattr(result, quantity)
                if summary is None:
                    continue
                observed = summary.peak.absolute if metric == "max" else summary.rms
            else:
                observed = getattr(result, name)
            if observed > limit:
                reasons.append(name)
        return tuple(reasons)


@dataclass(frozen=True, slots=True)
class ScreeningLimits:
    """Independent bounds for operands, row width and repeated row evaluations."""

    cases: int = 32
    rows: int = 8192
    operand_bytes: int = 128 << 20
    width: int = 65536
    lane_evaluations: int = 4 << 20

    def __post_init__(self):
        integer(self.cases, "number of calibration cases", 1, 1024)
        integer(self.rows, "number of calibration rows", 1, 1 << 26)
        integer(self.operand_bytes, "calibration operand bytes", 1, 1 << 42)
        integer(self.width, "calibration row width", 1, 1 << 24)
        integer(self.lane_evaluations, "calibration lane evaluations", 1, 1 << 42)

    def check(self, problem: Problem, cases: int, variants: int):
        if type(problem) is not Problem:
            raise InvalidIR("expected a normalization problem")
        integer(cases, "calibration case count", 1, self.cases)
        integer(variants, "number of calibration variants", 1, 12)
        if problem.rows*cases > self.rows:
            raise CapacityError("calibration row budget exceeded")
        if problem.width > self.width:
            raise CapacityError("calibration width budget exceeded")
        if sum(t.nbytes for t in problem.inputs)*cases > self.operand_bytes:
            raise CapacityError("calibration operand budget exceeded")
        if problem.source.numel*cases*(1+variants) > self.lane_evaluations:
            raise CapacityError("calibration lane budget exceeded")


@dataclass(frozen=True, slots=True)
class Mode:
    algorithm: Algorithm
    warps: int

    def __post_init__(self):
        object.__setattr__(self, "algorithm", Algorithm.parse(self.algorithm))
        check_segments(self.warps)

    @classmethod
    def available(cls, block: int):
        integer(block, "normalization block size", LANES, 8*LANES)
        if block % LANES:
            raise InvalidIR("normalization requires whole warps")
        return tuple(cls(a, w) for w in (1, 2, 4, 8) if block % (LANES*w) == 0 for a in Algorithm)

    def apply(self, problem: Problem):
        if type(problem) is not Problem:
            raise InvalidIR("expected a normalization problem")
        attrs = problem.operation.options
        attrs.update(algorithm=self.algorithm.value, warps=self.warps)
        node = replace(problem.operation, attrs=tuple(attrs.items()))
        return Problem(node, problem.inputs)

    def describe(self):
        return {"algorithm": self.algorithm.value, "warps": self.warps}


@dataclass(frozen=True, slots=True)
class Worst:
    """First occurrence of the largest absolute error across the supplied cases."""

    case: int
    row: int
    feature: int
    expected: float
    observed: float
    absolute: float


@dataclass(frozen=True, slots=True)
class Summary:
    rows: int
    features: int
    changed: int
    peak: Worst
    rms: float


class _Summary:
    def __init__(self, width):
        self.width = width
        self.peak = None
        self._changed = 0
        self._rows = 0
        self._sum = 0.
        self._correction = 0.

    def add(self, case: int, row: int, result: Errors):
        if self.peak is None or self.peak.absolute < result.absolute:
            self.peak = Worst(case, row, result.worst, result.expected, result.observed, result.absolute)
        self._changed += result.changed
        self._rows += 1
        # Each row contains the same number of logical features.
        # Accumulate row mean squares with Neumaier compensation.
        term = result.rms*result.rms
        value = self._sum+term
        if term > self._sum:
            self._correction += (term-value)+self._sum
        else:
            self._correction += (self._sum-value)+term
        self._sum = value

    def finish(self):
        if not self._rows:
            return None
        average = (self._sum+self._correction)/self._rows
        return Summary(self._rows, self._rows*self.width, self._changed, self.peak, math.sqrt(average))


@dataclass(frozen=True, slots=True)
class Measurements:
    nonfinite: int
    skipped_rows: int
    changed_codes: int
    changed_scales: int
    first_nonfinite: tuple[int, int] | None
    first_encoding_change: tuple[int, int] | None
    normalized: Summary | None
    reconstructed: Summary | None
    compression: Summary | None
    row_digest: str | None


class _Measure:
    """Stream rows in case-major order, retaining only witnesses and totals."""

    def __init__(self, width):
        self.normalized = _Summary(width)
        self.reconstructed = _Summary(width)
        self.compression = _Summary(width)
        self.nonfinite = self.skipped = self.codes = self.scales = 0
        self.bad = self.different = None
        self.rows = hashlib.sha256()

    def add(self, case: int, row: int, trial: Trial):
        if trial.nonfinite:
            self.nonfinite += trial.nonfinite
            self.skipped += 1
            if self.bad is None:
                self.bad = case, row
            return
        if (trial.changed_codes or trial.changed_scales) and self.different is None:
            self.different = case, row
        self.codes += trial.changed_codes
        self.scales += trial.changed_scales
        self.normalized.add(case, row, trial.reduction)
        self.reconstructed.add(case, row, trial.encoded)
        self.compression.add(case, row, trial.noise)
        self.rows.update(bytes.fromhex(trial.result_sha256))

    def finish(self):
        digest = None if self.skipped else self.rows.hexdigest()
        return Measurements(self.nonfinite, self.skipped, self.codes, self.scales,
                            self.bad, self.different, self.normalized.finish(),
                            self.reconstructed.finish(), self.compression.finish(), digest)


@dataclass(frozen=True, slots=True)
class Ranking:
    mode: Mode
    program: Program
    observations: Measurements
    violations: tuple[str, ...]

    @property
    def admitted(self):
        return not self.violations

    @property
    def priority(self):
        cost = self.program.cost
        return (cost.estimate, cost.work, -cost.resident, self.program.storage.local_bytes,
                self.mode.warps, self.mode.algorithm.value)

    def describe(self):
        return {
            "mode": self.mode.describe(),
            "cache": self.program.storage.cache.value,
            "local_bytes": self.program.storage.local_bytes,
            "static_cost": self.program.cost.describe(),
            "observations": asdict(self.observations),
            "admitted": self.admitted,
            "violations": list(self.violations),
        }


@dataclass(frozen=True, slots=True)
class Screening:
    problem: Problem
    limits: ScreeningLimits
    thresholds: Thresholds
    max_work: int
    samples: tuple[str, ...]
    reference_rows: str
    storage: Summary
    codec: Summary
    rankings: tuple[Ranking, ...]

    @property
    def admitted(self):
        return tuple(r for r in self.rankings if r.admitted)

    @property
    def best(self):
        winners = self.admitted
        if not winners:
            raise InvalidIR("no normalization mode satisfies the calibration requirements")
        return winners[0]

    def install(self, graph: Graph, *, mode: Mode | None = None) -> Graph:
        """Write one explicit reduction order and leave other nodes unchanged."""
        name = self.problem.operation.name
        if Problem.from_graph(graph, name) != self.problem:
            raise InvalidIR("normalization signature changed since calibration")
        selected = self.best
        if mode is not None:
            selected = next((r for r in self.admitted if r.mode == mode), None)
            if selected is None:
                raise InvalidIR("normalization mode did not pass calibration")
        replacement = selected.program.problem.operation
        nodes = tuple(replacement if n.name == name else n for n in graph.nodes)
        return replace(graph, nodes=nodes)

    def describe(self):
        admitted = self.admitted
        return {
            "reference": "compensated-fp64-after-residual-rounding",
            "order": "static-estimate-work-residency-local-bytes-warps-name",
            "problem": self.problem.describe(),
            "limits": asdict(self.limits),
            "thresholds": asdict(self.thresholds),
            "max_work": self.max_work,
            "operand_sha256": list(self.samples),
            "rows": self.problem.rows*len(self.samples),
            "features": self.problem.source.numel*len(self.samples),
            "reference_rows_sha256": self.reference_rows,
            "storage_floor": asdict(self.storage),
            "codec_floor": asdict(self.codec),
            "modes": [r.describe() for r in self.rankings],
            "selected": admitted[0].mode.describe() if admitted else None,
        }


def _sample_digest(tensors: tuple[Tensor, ...]):
    return hashlib.sha256(encode_json([t.digest() for t in tensors])).hexdigest()


def _schedules(problem, block, choices, max_blocks, max_work):
    legal = Mode.available(block)
    if choices is None:
        choices = legal
    if (type(choices) is not tuple or not 1 <= len(choices) <= 12
            or any(type(m) is not Mode or m not in legal for m in choices)
            or len(set(choices)) != len(choices)):
        raise InvalidIR("expected distinct normalization modes compatible with the CTA")
    integer(max_work, "calibration work limit", 0, (1 << 63)-1)
    return tuple((choice, lower(choice.apply(problem), block, max_blocks=max_blocks,
                                max_work=(1 << 63)-1)) for choice in choices)


def screen(problem: Problem, cases: tuple[tuple[Tensor, ...], ...], *, block: int,
           limits: ScreeningLimits = ScreeningLimits(), thresholds: Thresholds = Thresholds(),
           choices: tuple[Mode, ...] | None = None, max_blocks: int = 32,
           max_work: int = (1 << 63)-1) -> Screening:
    """Qualify a complete set of rows for one operation with automatic cache selection.

    The result is a calibration observation. Its ranking reflects a static
    estimate and makes no timing or out-of-sample accuracy claim.
    """
    if type(limits) is not ScreeningLimits or type(thresholds) is not Thresholds:
        raise InvalidIR("expected normalization screening limits and thresholds")
    if type(cases) is not tuple or not cases:
        raise InvalidIR("expected a nonempty tuple of calibration samples")
    schedules = _schedules(problem, block, choices, max_blocks, max_work)
    limits.check(problem, len(cases), len(schedules))
    for args in cases:
        if (type(args) is not tuple or len(args) != len(problem.inputs)
                or any(type(v) is not Tensor or v.type != t for v, t in zip(args, problem.inputs))):
            raise InvalidIR("calibration operands do not match normalization signature")
        aliases = {}
        for name, tensor in zip(problem.operation.inputs, args):
            if aliases.setdefault(name, tensor) != tensor:
                raise InvalidIR("one calibration operand has two different values")

    options = tuple((choice.algorithm, choice.warps) for choice, _ in schedules)
    scores = tuple(_Measure(problem.width) for _ in options)
    storage = _Summary(problem.width)
    codec = _Summary(problem.width)
    reference = hashlib.sha256()
    for index, args in enumerate(cases):
        for row in range(problem.rows):
            example = isolate(problem, args, row, max_width=limits.width)
            result = study(example, choices=options)
            reference.update(bytes.fromhex(result.reference_sha256))
            storage.add(index, row, result.storage_floor)
            codec.add(index, row, result.encoding_floor)
            for measurement, trial in zip(scores, result.trials):
                measurement.add(index, row, trial)

    entries = []
    for (mode, program), score in zip(schedules, scores):
        observation = score.finish()
        violations = thresholds.violations(observation)
        if program.cost.work > max_work:
            violations += ("work_budget",)
        entries.append(Ranking(mode, program, observation, violations))
    entries.sort(key=lambda item: item.priority)
    samples = tuple(map(_sample_digest, cases))
    return Screening(problem, limits, thresholds, max_work, samples, reference.hexdigest(),
                     storage.finish(), codec.finish(), tuple(entries))
