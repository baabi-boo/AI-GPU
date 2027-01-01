# SPDX-License-Identifier: Apache-2.0
"""Numerical admission of row schedules using representative operand snapshots."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace

import numpy as np

from ..ir import InvalidIR, Tensor
from ..ir.types import integer
from ..passes import CapacityError
from ..reference import Limits
from .exact import Rounded, correctly_rounded
from .grid import packet_size
from .problem import Problem
from .replay import replay
from .schedule import MAX_WORK, Policy, Program


@dataclass(frozen=True, slots=True)
class Targets:
    """Maximum error from the correctly rounded result over all supplied rows."""

    ulps: int = 0
    signed_zero: bool = False
    finite: bool = True

    def __post_init__(self):
        integer(self.ulps, "maximum FP32 ULP distance", 0, 0xfeffffff)
        if type(self.signed_zero) is not bool or type(self.finite) is not bool:
            raise InvalidIR("expected boolean zero sign and finiteness requirements")


@dataclass(frozen=True, slots=True)
class Sampling:
    """Restrict the set of schedules and the total calibration work across specimens."""

    chunks: tuple[int, ...] = (1, 2, 4, 8)
    precision: str = "both"
    max_elements: int = 1 << 20
    max_work: int = 100_000_000

    def __post_init__(self):
        if type(self.chunks) is not tuple or not 1 <= len(self.chunks) <= 6:
            raise InvalidIR("expected a nonempty tuple of up to six packet widths")
        for size in self.chunks:
            packet_size(size)
        if len(set(self.chunks)) != len(self.chunks):
            raise InvalidIR("duplicate packet width")
        if self.precision not in ("both", "fp32", "fp64"):
            raise InvalidIR("expected fp32, fp64 or both precisions")
        integer(self.max_elements, "total calibration elements", 1, 1 << 26)
        integer(self.max_work, "total calibration work", 1, MAX_WORK)

    @property
    def wide(self):
        if self.precision == "both":
            return (False, True)
        return (self.precision == "fp64",)


@dataclass(frozen=True, slots=True)
class Witness:
    row: int
    index: tuple[int, ...]
    reference: str
    observed: str
    ulps: int | None
    reason: str


@dataclass(frozen=True, slots=True)
class Accuracy:
    """Distances over finite pairs count -0 and +0 at the same representable step."""

    observed_sha256: str
    changed: int
    opposite_zeros: int
    nonfinite: int
    mismatched_infinities: int
    nans: int
    max_ulps: int
    total_ulps: int
    failures: int
    first_failure: Witness | None
    worst_finite: Witness | None

    @property
    def passed(self):
        return not self.failures


def _sample(problem, start, position, reason, left, right, distance=None):
    row = start+position
    index = problem.output_index(row)
    a = f"0x{int(left[position]):08x}"
    b = f"0x{int(right[position]):08x}"
    ulps = int(distance[position]) if distance is not None else None
    return Witness(row, index, a, b, ulps, reason)


def _ordinal(words):
    # Convert signs and magnitudes separately. Negating the raw
    # signed integer view reverses ordering across zero.
    magnitude = (words & 0x7fffffff).astype(np.int64)
    return np.where((words >> 31) != 0, -magnitude, magnitude)


def compare(problem: Problem, reference: Rounded, observed: Tensor, targets=Targets()) -> Accuracy:
    """Check one scheduled reduction against an FP32 reference, using bounded flat windows."""
    if (type(problem) is not Problem or not problem.floating_sum or type(reference) is not Rounded
            or type(reference.output) is not Tensor or reference.output.type != problem.output
            or type(observed) is not Tensor or observed.type != problem.output or type(targets) is not Targets):
        raise InvalidIR("expected a floating reduction, correctly rounded reference, result and targets")
    expected = np.frombuffer(reference.output.data, dtype="<u4")
    output = np.frombuffer(observed.data, dtype="<u4")
    width = 1 << 15
    zeros = changes = failures = maximum = total = specials = different = nans = 0
    first = worst = None
    for start in range(0, problem.rows, width):
        a = expected[start:start+width]
        b = output[start:start+width]
        ma = a & 0x7fffffff
        mb = b & 0x7fffffff
        changed = a != b
        special = (ma >= 0x7f800000) | (mb >= 0x7f800000)
        nan = (ma > 0x7f800000) | (mb > 0x7f800000)
        opposite = ((ma | mb) == 0) & changed
        changes += int(changed.sum())
        zeros += int(opposite.sum())
        specials += int(special.sum())
        nans += int(nan.sum())
        different += int((changed & special & ~nan).sum())
        gap = np.abs(_ordinal(a)-_ordinal(b))
        gap[special] = 0
        peak = int(gap.argmax())
        if gap[peak] > maximum:
            maximum = int(gap[peak])
            worst = _sample(problem, start, peak, "distance", a, b, gap)
        total += int(gap.sum())
        rejected = (gap > targets.ulps) | (opposite & targets.signed_zero)
        rejected |= special & (targets.finite | changed | nan)
        count = int(rejected.sum())
        failures += count
        if count and first is None:
            pos = int(rejected.argmax())
            if nan[pos]:
                cause = "nan"
            elif special[pos]:
                cause = "infinity mismatch" if changed[pos] else "nonfinite"
            elif opposite[pos]:
                cause = "zero sign"
            else:
                cause = "distance"
            first = _sample(problem, start, pos, cause, a, b, None if special[pos] else gap)
    return Accuracy(observed.digest(), changes, zeros, specials, different, nans, maximum, total,
                    failures, first, worst)


@dataclass(frozen=True, slots=True)
class Trial:
    program: Program
    results: tuple[Accuracy, ...]

    @property
    def failures(self):
        return sum(result.failures for result in self.results)

    @property
    def max_ulps(self):
        return max(result.max_ulps for result in self.results)

    @property
    def order(self):
        """Estimated critical path first among passing schedules, then precision and work."""
        cost = self.program.cost
        total = sum(result.total_ulps for result in self.results)
        changes = sum(result.changed for result in self.results)
        return cost.serial_depth, self.max_ulps, total, changes, cost.work, self.program.exchange.local_bytes

    def describe(self):
        return {
            "policy": asdict(self.program.policy), "cost": self.program.cost.describe(),
            "precision": self.program.precision, "failures": self.failures,
            "local_bytes": self.program.exchange.local_bytes, "max_ulps": self.max_ulps,
            "replay_work": self.program.replay_work,
            "results": [asdict(result) for result in self.results],
        }


@dataclass(frozen=True, slots=True)
class Skipped:
    policy: Policy
    reason: str


@dataclass(frozen=True, slots=True)
class Study:
    problem: Problem
    targets: Targets
    sampling: Sampling
    inputs: tuple[str, ...]
    baselines: tuple[Rounded, ...]
    trials: tuple[Trial, ...]
    skipped: tuple[Skipped, ...]
    work: int
    selected: int | None

    @property
    def passed(self):
        return self.selected is not None

    def require(self):
        """Return a concrete schedule or reject all candidates explicitly."""
        if self.selected is None:
            raise InvalidIR("no tested reduction meets the requested precision targets")
        return self.trials[self.selected].program

    def describe(self):
        return {
            "problem": self.problem.describe(), "targets": asdict(self.targets),
            "sampling": asdict(self.sampling), "work": self.work, "selected": self.selected,
            "passed": self.passed, "inputs": self.inputs,
            "baselines": [record.describe() for record in self.baselines],
            "trials": [trial.describe() for trial in self.trials],
            "skipped": [asdict(item) for item in self.skipped],
        }


def _pool(program, sampling, max_device_work):
    grid = program.grid
    trials, skipped = [], []
    for warps in program.policy.choices(grid.block_size):
        for chunk in sampling.chunks:
            for wide in sampling.wide:
                proposal = replace(program.policy, chunk=chunk, warps=warps, wide=wide)
                try:
                    plan = Program(program.problem, grid.block_size, proposal,
                                   max_blocks=grid.max_blocks, max_work=max_device_work)
                except CapacityError as exc:
                    skipped.append(Skipped(proposal, str(exc)))
                else:
                    trials.append(plan)
    return trials, skipped


def calibrate(program: Program, samples: tuple[Tensor, ...], *, targets=Targets(),
              sampling=Sampling(), max_device_work=MAX_WORK) -> Study:
    """Select a concrete fold policy for one stage over the indicated sample tensors.

    The original block, grid cap, minimum width, LMEM allowance and any
    explicit warp count stay fixed. Sampling specifies candidate packet
    widths and accumulator precisions. The device work cap is per stage.
    """
    if type(program) is not Program or not program.problem.floating_sum:
        raise InvalidIR("calibration requires a scheduled floating sum, mean or variance")
    if type(targets) is not Targets or type(sampling) is not Sampling:
        raise InvalidIR("expected cooperative precision targets and sampling policy")
    integer(max_device_work, "per-stage work limit", 1, MAX_WORK)
    p = program.problem
    if (type(samples) is not tuple or not 1 <= len(samples) <= 16
            or any(type(sample) is not Tensor or sample.type != p.source for sample in samples)):
        raise InvalidIR("expected one through sixteen matching calibration tensors")
    n = len(samples)
    if p.source.numel*n > sampling.max_elements:
        raise CapacityError("total calibration elements exceed the allowance")
    programs, skipped = _pool(program, sampling, max_device_work)
    if not programs:
        raise CapacityError("no calibration candidates fit the device constraints")
    # Admit the complete search before evaluating a single reference
    # or candidate. Count one exact pass and every comparison.
    work = n*(p.source.numel*(5 if p.kind == "variance" else 2) + p.rows*4)
    work += n*sum(plan.replay_work+p.rows for plan in programs)
    if work > sampling.max_work:
        raise CapacityError(f"calibration needs {work} work units, allowed {sampling.max_work}")
    limits = Limits(max_elements=sampling.max_elements, max_work=sampling.max_work)
    references = tuple(correctly_rounded(p, sample, max_elements=sampling.max_elements) for sample in samples)
    trials = []
    for proposal in programs:
        result = []
        for source, reference in zip(samples, references, strict=True):
            output = replay(proposal, source, limits=limits).output
            result.append(compare(p, reference, output, targets))
        trials.append(Trial(proposal, tuple(result)))
    selected = min((i for i, trial in enumerate(trials) if not trial.failures),
                   key=lambda i: trials[i].order, default=None)
    return Study(p, targets, sampling, tuple(sample.digest() for sample in samples), references,
                 tuple(trials), tuple(skipped), work, selected)
