# SPDX-License-Identifier: Apache-2.0
"""Per-prefix rounding and error persistence against exact finite input sums.

Each output is checked at its own position, including every exclusive
prefix. Errors that disappear at a later cancellation or head are not
hidden by checking only the final result of a row.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import struct

from ..fold import Targets
from ..fold.exact import _Decode, _loss, _round
from ..ir import InvalidIR, Tensor
from ..ir.types import integer
from ..passes import CapacityError
from ..reference import Limits
from .problem import Problem
from .replay import replay
from .schedule import MAX_WORK, Policy, Program, packet_size


_INF = 0x7f800000
_WORD = struct.Struct("<I")


@dataclass(frozen=True, slots=True)
class Prefix:
    """The exact subtotal is units * 2**-149, rounded once into word."""

    row: int
    step: int
    index: tuple[int, ...]
    segment_start: int
    terms: int
    contains_seed: bool
    units: int
    magnitude: int
    cancellation_bits: int | None
    word: str

    @property
    def exact_cancellation(self):
        return self.magnitude != 0 and self.units == 0


class _Reader:
    def __init__(self, p, args):
        if type(p) is not Problem or not p.source.dtype.floating:
            raise InvalidIR("exact scan references require a floating sum")
        p.validate(args)
        self.problem = p
        self.values = _Decode(args[0])
        self.flags = args[1].data if p.segmented else None
        self.seeds = _Decode(args[2]) if p.seeded else None

    def row(self, row, stop):
        p = self.problem
        origin = p.sample(p.logical(row, 0))
        sign = -1 if p.reverse else 1
        value_step = sign*p.source.strides[p.axis]
        result_step = sign*p.output.strides[p.axis]
        flag_step = sign*p.inputs[1].broadcast_strides(p.source.shape)[p.axis] if p.segmented else 0
        offset = origin.source//p.source.dtype.bytes
        head = origin.head or 0
        dst = origin.output
        seeded = p.seeded
        total = self.seeds.read(origin.seed//4) if seeded else 0
        magnitude = abs(total)
        start = 0
        exclusive = p.exclusive
        for j in range(stop):
            if self.flags is not None and self.flags[head]:
                total, magnitude, seeded, start = 0, 0, False, j
            x = self.values.read(offset)
            if exclusive:
                yield j, start, total, magnitude, seeded, dst
            total += x
            magnitude += abs(x)
            if not exclusive:
                yield j, start, total, magnitude, seeded, dst
            head += flag_step
            offset += value_step
            dst += result_step*4


def _prefix(p, row, item):
    step, start, units, mag, seed, _ = item
    return Prefix(row, step, p.logical(row, step), start, step-start+int(not p.exclusive), seed,
                  units, mag, _loss(units, mag), f"0x{_round(units, 1):08x}")


def exact_prefix(problem: Problem, operands: tuple[Tensor, ...], row: int, step: int,
                 *, max_elements=1 << 20):
    """Read just the traversal interval through a requested logical sample."""
    reader = _Reader(problem, operands)
    integer(max_elements, "prefix reference limit", 1, 1 << 26)
    integer(step, "scan step", 0, problem.width-1)
    if step >= max_elements:
        raise InvalidIR("prefix length exceeds exact reference limit")
    for item in reader.row(row, step+1):
        if item[0] == step:
            return _prefix(problem, row, item)
    raise InvalidIR("incomplete scan reference traversal")


@dataclass(frozen=True, slots=True)
class Difference:
    prefix: Prefix
    observed: str
    ulps: int | None
    reason: str


@dataclass(frozen=True, slots=True)
class Accuracy:
    elements: int
    changes: int
    failures: int
    nonfinite: int
    cancellations: int
    errors_at_cancellation: int
    streaks: int
    longest_streak: int
    maximum_ulps: int
    sum_ulps: int
    first_failure: Difference | None
    worst_finite: Difference | None

    @property
    def passed(self):
        return self.failures == 0

    def describe(self):
        return {**asdict(self), "passed": self.passed}


def _ordinal(value):
    return -(value & 0x7fffffff) if value >> 31 else value


def _error(a, b, goals):
    m, n = a & 0x7fffffff, b & 0x7fffffff
    if max(m, n) > _INF:
        return "NaN", None
    if max(m, n) == _INF:
        if a != b:
            return "infinity mismatch", None
        return ("nonfinite" if goals.finite else None), None
    if m == n == 0 and a != b and goals.signed_zero:
        return "zero sign", 0
    gap = abs(_ordinal(a)-_ordinal(b))
    return ("distance" if gap > goals.ulps else None), gap


def compare(problem: Problem, operands: tuple[Tensor, ...], output: Tensor, *,
            targets=Targets(), max_elements=1 << 20):
    """Stream exact prefixes, reporting contiguous error spans within each segment."""
    reader = _Reader(problem, operands)
    if type(output) is not Tensor or output.type != problem.output or type(targets) is not Targets:
        raise InvalidIR("expected a scheduled output and prefix accuracy targets")
    integer(max_elements, "prefix reference limit", 1, 1 << 26)
    if problem.source.numel > max_elements:
        raise InvalidIR("scan exceeds exact comparison element limit")
    changes = failures = longest = streaks = nonfinite = cancelled = lost = peak = total = 0
    first = worst = None
    for row in range(problem.rows):
        streak = 0
        for item in reader.row(row, problem.width):
            j, start, units, magnitude, _, position = item
            if j == start:
                streak = 0
            a = _round(units, 1)
            b, = _WORD.unpack_from(output.data, position)
            changes += a != b
            reason, gap = _error(a, b, targets)
            if gap is None:
                nonfinite += 1
            else:
                total += gap
                if gap > peak:
                    peak = gap
                    worst = Difference(_prefix(problem, row, item), f"0x{b:08x}", gap, "distance")
            if not units and magnitude:
                cancelled += 1
                lost += reason is not None
            if reason is None:
                streak = 0
            else:
                streaks += streak == 0
                streak += 1
                failures += 1
                longest = max(longest, streak)
                if first is None:
                    first = Difference(_prefix(problem, row, item), f"0x{b:08x}", gap, reason)
    return Accuracy(problem.source.numel, changes, failures, nonfinite, cancelled, lost, streaks,
                    longest, peak, total, first, worst)


@dataclass(frozen=True, slots=True)
class Trial:
    policy: Policy
    work: int
    serial_steps: int
    output_sha256: str
    accuracy: Accuracy

    @property
    def priority(self):
        """Minimize the per-warp dependency bound, breaking ties by work and observed error."""
        return (self.serial_steps, self.work, self.accuracy.maximum_ulps, self.accuracy.sum_ulps,
                self.policy.chunk, int(self.policy.wide))


@dataclass(frozen=True, slots=True)
class Study:
    name: str
    operands: tuple[str, ...]
    trials: tuple[Trial, ...]
    skipped: tuple[Policy, ...]
    selected: int | None
    targets: Targets
    work: int

    def require(self):
        if self.selected is None:
            raise InvalidIR(f"{self.name}: no eligible scan met the per-prefix target")
        return self.trials[self.selected].policy

    def describe(self):
        return {
            **asdict(self), "passed": self.selected is not None,
            "trials": [{**asdict(t), "priority": t.priority, "passed": t.accuracy.passed}
                       for t in self.trials],
            "reference": "exact finite sum rounded once per prefix",
        }


def calibrate(program: Program, operands: tuple[Tensor, ...], *, chunks=(1, 2, 4, 8),
              precision="both", targets=Targets(), limits=Limits(max_elements=1 << 20),
              max_device_work=MAX_WORK):
    """Check a finite set of possible lane widths and internal precisions on one input snapshot."""
    if type(program) is not Program or type(limits) is not Limits or type(targets) is not Targets:
        raise InvalidIR("expected a scan program, targets and calibration limits")
    if type(chunks) is not tuple or not 1 <= len(chunks) <= 4:
        raise InvalidIR("expected up to four scan packet choices")
    for n in chunks:
        packet_size(n)
    if len(set(chunks)) != len(chunks) or precision not in ("both", "fp32", "fp64"):
        raise InvalidIR("expected unique chunks and fp32, fp64 or both precisions")
    p = program.problem
    integer(max_device_work, "scan device work cap", 0, MAX_WORK)
    if not p.source.dtype.floating:
        raise InvalidIR("only floating scan precision is selectable")
    p.validate(operands)
    limits.check_node(p.operation, p.inputs)
    widths = (False, True) if precision == "both" else (precision == "fp64",)
    programs = []
    skipped = []
    work = 0
    for chunk in chunks:
        for wide in widths:
            policy = replace(program.policy, chunk=chunk, wide=wide)
            try:
                candidate = Program(p, program.grid.block_size, policy,
                                    max_blocks=program.grid.max_blocks, max_work=max_device_work)
            except CapacityError:
                skipped.append(policy)
                continue
            # One candidate replay, finite exact oracle and position diagnostics.
            work += candidate.cost.work+6*p.source.numel
            programs.append(candidate)
    if work > limits.max_work or programs and p.source.numel > 1 << 26:
        raise InvalidIR("scan calibration exceeds exact work or element limit")
    trials = []
    for choice in programs:
        result = replay(choice, operands, limits=limits)
        check = compare(p, operands, result.output, targets=targets, max_elements=min(limits.max_elements, 1 << 26))
        trials.append(Trial(choice.policy, choice.cost.work, choice.cost.serial_steps,
                            result.receipt.output_sha256, check))
        del result
    eligible = [i for i, t in enumerate(trials) if t.accuracy.passed]
    selected = min(eligible, key=lambda i: trials[i].priority, default=None)
    return Study(p.operation.name, tuple(t.digest() for t in operands), tuple(trials), tuple(skipped),
                 selected, targets, work)
