# SPDX-License-Identifier: Apache-2.0
"""Assess every floating cooperative stage against correctly rounded local results."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping

from .. import flash, fold
from ..ir import InvalidIR, Tensor
from ..ir.types import integer
from ..passes import CapacityError
from ..reference import Limits
from ..simt.replay import ReplayLimits
from .mx_verify import ScheduleReplay, _execute
from .plan import Plan, Stage


@dataclass(frozen=True, slots=True)
class RowCheck:
    """One stage as evaluated on the operands produced by preceding scheduled stages."""

    stage: int
    name: str
    input_sha256: str
    reference_sha256: str
    accuracy: fold.Accuracy
    cancellation_bits: int
    exact_cancellations: int
    first_failure: fold.ExactRow | None

    @classmethod
    def check(cls, stage: Stage, source: Tensor, output: Tensor, targets: fold.Targets, limit: int):
        p = stage.fold.problem
        exact = fold.correctly_rounded(p, source, max_elements=limit)
        accuracy = fold.compare(p, exact, output, targets)
        witness = None
        if accuracy.first_failure is not None:
            row = accuracy.first_failure.row
            witness = fold.exact_row(p, source, row, max_elements=limit)
        return cls(stage.ordinal, p.operation.name, source.digest(), exact.output.digest(), accuracy,
                   exact.lost_bits, exact.exact_cancellations, witness)

    def describe(self):
        return {
            **asdict(self),
            "first_failure": None if self.first_failure is None else self.first_failure.describe(),
        }


@dataclass(frozen=True, slots=True)
class FoldAssessment:
    schedule: ScheduleReplay
    targets: fold.Targets
    checked: tuple[RowCheck, ...]
    elements: int
    work: int

    @property
    def failures(self):
        return sum(entry.accuracy.failures for entry in self.checked)

    @property
    def passed(self):
        return self.failures == 0

    def require(self):
        """Reject the first stage violating a local rounding target."""
        for entry in self.checked:
            point = entry.accuracy.first_failure
            if point is not None:
                raise InvalidIR(f"{entry.name}: row {point.row} failed {point.reason}, "
                                f"expected {point.reference}, observed {point.observed}")
        return self.schedule

    def describe(self):
        return {
            "baseline": "correctly-rounded-on-scheduled-operands",
            "replay": self.schedule.describe(), "targets": asdict(self.targets),
            "passed": self.passed, "failures": self.failures,
            "elements": self.elements, "exact_work": self.work,
            "checks": [entry.describe() for entry in self.checked],
        }


def assess_folds(plan: Plan, inputs: Mapping[str, Tensor], *, targets=fold.Targets(),
                 max_elements=1 << 20, max_work=100_000_000, limits=Limits(),
                 online_limits=flash.ReplayLimits(), matrix_limits=ReplayLimits()) -> FoldAssessment:
    """Check an entire scheduled graph in one replay, observing intermediate operands.

    Each exact row uses the stored input seen at its own stage, including
    earlier rounding or quantization. The oracle cannot attribute an
    upstream change to a local reduction. Its separate total work bound
    includes recomputing one failing witness per affected stage.
    """
    if (type(plan) is not Plan or type(targets) is not fold.Targets
            or type(online_limits) is not flash.ReplayLimits):
        raise InvalidIR("expected a checked RV64 plan, rounding targets and online limits")
    integer(max_elements, "total exact reference element limit", 1, 1 << 26)
    integer(max_work, "total exact reference work", 1, (1 << 63)-1)
    selected = []
    work = elements = 0
    for stage in plan.stages:
        if stage.fold and stage.fold.problem.floating_sum:
            p = stage.fold.problem
            selected.append(stage.ordinal)
            elements += p.source.numel
            count = p.source.numel+p.width
            work += count*(5 if p.kind == "variance" else 2) + p.rows*5 + 4
    if not selected:
        raise InvalidIR("no floating cooperative sum, mean or variance to assess")
    if elements > max_elements or work > max_work:
        raise CapacityError(f"exact references need {elements} elements and {work} work units")
    checks = []

    def observe(stage, source, output):
        if stage.fold.problem.floating_sum:
            checks.append(RowCheck.check(stage, source, output, targets, max_elements))

    replay = _execute(plan, plan.graph, inputs, limits, matrix_limits, observe_fold=observe,
                      online_limits=online_limits if plan.options.flash else None)
    if selected != [entry.stage for entry in checks]:
        raise InvalidIR("missing reduction in precision assessment")
    return FoldAssessment(replay, targets, tuple(checks), elements, work)
