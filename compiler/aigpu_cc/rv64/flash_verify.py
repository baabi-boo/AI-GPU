# SPDX-License-Identifier: Apache-2.0
"""Scheduled normalization and online attention, including mixed TFR projections."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Mapping

from .. import flash
from ..ir import InvalidIR, Tensor
from ..reference import Limits
from ..simt.replay import ReplayLimits as MatrixLimits
from .artifact import Module
from .compare import Comparison, Tolerance
from .mx_verify import ScheduleReplay, _compare_schedule, _execute
from .plan import Plan, Stage
from .result import Result, read_run


def _check(plan):
    if type(plan) is not Plan or not any(s.flash for s in plan.stages):
        raise InvalidIR("expected an RV64 plan with online attention")


def replay_scheduled(plan: Plan, inputs: Mapping[str, Tensor], *, limits: Limits = Limits(),
                     online_limits: flash.ReplayLimits = flash.ReplayLimits(),
                     matrix_limits: MatrixLimits = MatrixLimits(),
                     operands: Stage | None = None) -> ScheduleReplay:
    """Replay selected arithmetic contracts, optionally stopping at a stage's operands.

    Normalization is explicit TensorIR with a declared lane ordering.
    Routed experts replay every admitted output stripe and hidden band.
    MX, sparse WMMA, implicit convolution, WGMMA and online attention use scheduled interpreters.
    Cooperative folds replay packet, lane and warp order. Scans replay
    the lane prefix network and the inter-wave recurrence. Unscheduled
    floating sum and mean retain serial device order, including bias gradients.
    Scalar maps decode their physical RV64F register stream in host packets.
    Other stages use scalar TensorIR, including ordinary dense matmul.
    """
    if type(plan) is not Plan or type(online_limits) is not flash.ReplayLimits:
        raise InvalidIR("expected a checked plan and online attention limits")
    if not any(s.moe or s.norm or s.flash or s.mx or s.wgmma or s.sparse or s.conv or s.maps or s.fold or s.scan
               for s in plan.stages):
        raise InvalidIR("no expert, normalization, attention, map, fold, scan or TFR schedules to replay")
    graph = plan.graph
    if operands is not None:
        if type(operands) is not Stage or operands not in plan.stages:
            raise InvalidIR("expected a stage from the selected module")
        requested = tuple(dict.fromkeys(operands.operation.inputs))
        graph = graph.slice(requested, keep_inputs=True)
    online = online_limits if plan.options.flash else None
    return _execute(plan, graph, inputs, limits, matrix_limits, online_limits=online)


def replay_flash(plan: Plan, inputs: Mapping[str, Tensor], *, limits: Limits = Limits(),
                 online_limits: flash.ReplayLimits = flash.ReplayLimits(),
                 matrix_limits: MatrixLimits = MatrixLimits(),
                 watch: tuple[str, flash.Watch] | None = None,
                 through: Stage | None = None) -> ScheduleReplay:
    """Bound and interpret a whole scheduled graph or a live prefix through one stage.

    MX and WGMMA projections use their physical replay. Every other
    non-attention operator uses the ordinary TensorIR CPU interpreter.
    The ordinary work budget and the padded online work budget apply
    independently. No online stage allocates a dense score matrix.
    """
    _check(plan)
    if type(online_limits) is not flash.ReplayLimits:
        raise InvalidIR("expected online attention replay limits")
    graph = plan.graph
    if through is not None:
        if type(through) is not Stage or through.flash is None or through not in plan.stages:
            raise InvalidIR("expected an online attention stage from this plan")
        graph = graph.slice((through.operation.name,), keep_inputs=True)
    return _execute(plan, graph, inputs, limits, matrix_limits, online_limits=online_limits, watch=watch)


def compare_flash(plan: Plan, reference: ScheduleReplay, outputs: Mapping[str, Tensor], *,
                  tolerance: Tolerance = Tolerance()) -> tuple[Comparison, ...]:
    """Require the same plan and full stage coverage before checking any returned tensor."""
    _check(plan)
    if type(reference) is not ScheduleReplay:
        raise InvalidIR("expected an attention schedule replay")
    expected = [(s.ordinal, s.operation.name) for s in plan.stages if s.flash is not None]
    if expected != [(item.stage, item.name) for item in reference.attention]:
        raise InvalidIR("replay does not cover all attention stages")
    return _compare_schedule(plan, reference, outputs, tolerance)


def flash_operands(plan: Plan, inputs: Mapping[str, Tensor], stage: Stage, *, limits: Limits = Limits(),
                   online_limits: flash.ReplayLimits = flash.ReplayLimits(),
                   matrix_limits: MatrixLimits = MatrixLimits()) -> ScheduleReplay:
    """Resolve operands from the scheduled live producer subgraph only."""
    _check(plan)
    if type(stage) is not Stage or stage.flash is None or stage not in plan.stages:
        raise InvalidIR("expected an online attention stage from this plan")
    return replay_scheduled(plan, inputs, limits=limits, online_limits=online_limits,
                            matrix_limits=matrix_limits, operands=stage)


@dataclass(frozen=True, slots=True)
class VerifiedSchedule:
    result: Result
    reference: ScheduleReplay
    comparisons: tuple[Comparison, ...]
    limits: Limits
    online_limits: flash.ReplayLimits
    matrix_limits: MatrixLimits
    tolerance: Tolerance

    def describe(self):
        return {
            "run_sha256": self.result.digest(),
            **self.reference.describe(),
            "cpu_limits": asdict(self.limits),
            "attention_limits": asdict(self.online_limits),
            "tfr_limits": asdict(self.matrix_limits),
            "tolerance": asdict(self.tolerance),
            "comparisons": [item.describe() for item in self.comparisons],
        }


VerifiedFlash = VerifiedSchedule


def verify_scheduled_run(module: Module, inputs: Mapping[str, Tensor], directory: str | Path, *,
                         expected_sha256: str | None = None, limits: Limits = Limits(),
                         online_limits: flash.ReplayLimits = flash.ReplayLimits(),
                         matrix_limits: MatrixLimits = MatrixLimits(),
                         tolerance: Tolerance = Tolerance()) -> VerifiedSchedule:
    """Check all scheduled outputs and bind them to a previously captured SimX run."""
    if type(module) is not Module or type(tolerance) is not Tolerance:
        raise InvalidIR("expected a checked module and comparison policy")
    supplied = dict(inputs)
    result = read_run(module, supplied, directory, expected_sha256=expected_sha256)
    observed = replay_scheduled(module.plan, supplied, limits=limits, online_limits=online_limits,
                                matrix_limits=matrix_limits)
    if module.plan.options.flash:
        checks = compare_flash(module.plan, observed, result.outputs, tolerance=tolerance)
    else:
        checks = _compare_schedule(module.plan, observed, result.outputs, tolerance)
    return VerifiedSchedule(result, observed, checks, limits, online_limits, matrix_limits, tolerance)


def verify_flash_run(module: Module, inputs: Mapping[str, Tensor], directory: str | Path, *,
                     expected_sha256: str | None = None, limits: Limits = Limits(),
                     online_limits: flash.ReplayLimits = flash.ReplayLimits(),
                     matrix_limits: MatrixLimits = MatrixLimits(),
                     tolerance: Tolerance = Tolerance()) -> VerifiedFlash:
    """Validate a saved run against the online schedule. No device execution."""
    if type(module) is not Module or type(tolerance) is not Tolerance:
        raise InvalidIR("expected a checked module and comparison policy")
    _check(module.plan)
    return verify_scheduled_run(module, inputs, directory, expected_sha256=expected_sha256,
                                limits=limits, online_limits=online_limits, matrix_limits=matrix_limits,
                                tolerance=tolerance)
