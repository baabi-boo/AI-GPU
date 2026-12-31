# SPDX-License-Identifier: Apache-2.0
"""Scheduled TFR replay for scaled MX instructions and dense WGMMA."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from ..ir import Graph, InvalidIR, Tensor
from ..ir.types import integer
from ..mx import Receipt, replay
from ..reference import Limits, evaluate_node
from ..simt.replay import ReplayLimits
from ..wgmma.replay import Traffic, replay as replay_group
from .artifact import Module
from .compare import Comparison, Tolerance, compare_outputs
from .plan import Plan, Stage
from .result import Result, read_run


@dataclass(frozen=True, slots=True)
class MatrixReplay:
    """A per-stage host arithmetic receipt, with no device timing data."""

    stage: int
    name: str
    inputs: tuple[str, ...]
    format: str
    result_sha256: str
    traffic: Receipt | Traffic

    @property
    def group(self):
        return type(self.traffic) is Traffic

    @property
    def issued(self):
        return self.traffic.issues if self.group else self.traffic.matrices

    @property
    def stored(self):
        return self.traffic.stores if self.group else self.traffic.stored

    def describe(self):
        return {
            "stage": self.stage,
            "node": self.name,
            "inputs": self.inputs,
            "format": self.format,
            "replay_sha256": self.result_sha256,
            "traffic": asdict(self.traffic) if self.group else self.traffic.describe(),
            **({"instruction": "wgmma_sync"} if self.group else {}),
        }


@dataclass(frozen=True, slots=True)
class ScheduleReplay:
    """A bounded execution of a scheduled graph or its requested input slice."""

    outputs: Mapping[str, Tensor]
    matrices: tuple[MatrixReplay, ...]
    ordinary_nodes: int
    plan_sha256: str

    @property
    def issued(self):
        return sum(item.issued for item in self.matrices)

    @property
    def stored(self):
        return sum(item.stored for item in self.matrices)

    def reserve(self, limits: ReplayLimits, *, instructions: int, outputs: int):
        """Charge a subsequent single-stage diagnostic to the same replay budget."""
        if type(limits) is not ReplayLimits:
            raise InvalidIR("expected TFR replay limits")
        integer(instructions, "TFR instructions", 0, (1 << 63) - 1)
        integer(outputs, "TFR outputs", 0, (1 << 63) - 1)
        limits.check(self.issued + instructions, self.stored + outputs)

    def describe(self):
        dense = sum(item.stored for item in self.matrices if item.group)
        return {
            "reference": "scheduled-tfr-replay" if dense else "scheduled-mx-tfr-replay",
            "plan_sha256": self.plan_sha256,
            "other_operators": "cpu-tensor-ir",
            "ordinary_nodes": self.ordinary_nodes,
            "matrix_instructions": self.issued,
            "mx_elements": self.stored-dense,
            **({"wgmma_elements": dense} if dense else {}),
            "stages": [item.describe() for item in self.matrices],
            "output_sha256": {name: value.digest() for name, value in self.outputs.items()},
        }


def _admit(plan: Plan, graph: Graph, limits: Limits, replay_limits: ReplayLimits):
    if type(limits) is not Limits or type(replay_limits) is not ReplayLimits:
        raise InvalidIR("expected CPU and TFR replay limits")
    limits.check(graph)
    stages = {s.operation.name: s for s in plan.stages
              if (s.mx or s.wgmma) and s.operation.name in graph.values}
    instructions = sum(stage.mx.grid.issued if stage.mx else stage.wgmma.grid.issues
                       for stage in stages.values())
    outputs = sum(stage.operation.type.numel for stage in stages.values())
    replay_limits.check(instructions, outputs)
    return stages


def _execute(plan: Plan, graph: Graph, inputs: Mapping[str, Tensor],
             limits: Limits, replay_limits: ReplayLimits):
    stages = _admit(plan, graph, limits, replay_limits)
    values = graph.bindings(inputs)
    keep = set(graph.outputs)
    remaining = {key: len(consumers) for key, consumers in graph.uses.items()}
    matrices = []
    ordinary = 0
    for node in graph.nodes:
        stage = stages.get(node.name)
        if stage is None:
            if node.kind == "dot_scaled" and plan.options.mx:
                raise InvalidIR(f"{node.name}: missing MX schedule for scaled dot")
            if node.kind == "matmul" and plan.options.wgmma:
                raise InvalidIR(f"{node.name}: missing WGMMA schedule for dense product")
            result = evaluate_node(node, tuple(values[name] for name in node.inputs), limits=limits)
            ordinary += 1
        else:
            if stage.operation != node:
                raise InvalidIR(f"{node.name}: inconsistent scheduled TFR operation")
            operands = {name: values[name] for name in node.inputs}
            if stage.mx is not None:
                evaluation = replay(stage.mx, operands, limits=replay_limits)
                encoding = stage.mx.instruction.format.value
                traffic = evaluation.receipt
            else:
                evaluation = replay_group(stage.wgmma, operands, limits=replay_limits)
                encoding = stage.wgmma.instruction.kind.value
                traffic = evaluation.traffic
            del operands
            result = evaluation.output
            matrices.append(MatrixReplay(
                stage.ordinal, node.name, node.inputs, encoding, result.digest(), traffic,
            ))
            del evaluation
        values[node.name] = result
        for key in node.inputs:
            remaining[key] -= 1
            if key not in keep and not remaining[key]:
                del values[key]
    table = MappingProxyType({name: values[name] for name in graph.outputs})
    return ScheduleReplay(table, tuple(matrices), ordinary, plan.digest())


def _check(plan: Plan):
    if type(plan) is not Plan or not any(s.mx is not None for s in plan.stages):
        raise InvalidIR("expected an RV64 plan with at least one MX stage")


def _check_tfr(plan: Plan):
    if type(plan) is not Plan or not any(s.mx or s.wgmma for s in plan.stages):
        raise InvalidIR("expected an RV64 plan with an MX or WGMMA stage")


def replay_tfr(plan: Plan, inputs: Mapping[str, Tensor], *, limits: Limits = Limits(),
               replay_limits: ReplayLimits = ReplayLimits()) -> ScheduleReplay:
    """Use physical MX and WGMMA arithmetic and TensorIR for all remaining operators.

    This also applies to fused activations, which can differ by a few
    ULPs between the host oracle and device math library.
    """
    _check_tfr(plan)
    return _execute(plan, plan.graph, inputs, limits, replay_limits)


def replay_mx(plan: Plan, inputs: Mapping[str, Tensor], *, limits: Limits = Limits(),
              replay_limits: ReplayLimits = ReplayLimits()) -> ScheduleReplay:
    """Evaluate the planned graph, replaying every scaled product's physical schedule.

    Mixed WGMMA stages use the same TFR replay path. Other operations
    and epilogues use CPU TensorIR semantics.
    """
    _check(plan)
    return replay_tfr(plan, inputs, limits=limits, replay_limits=replay_limits)


def mx_operands(plan: Plan, inputs: Mapping[str, Tensor], stage: Stage, *, limits: Limits = Limits(),
                replay_limits: ReplayLimits = ReplayLimits()) -> ScheduleReplay:
    """Materialize one MX stage's inputs by replaying its live producers, including prior dots."""
    _check(plan)
    if type(stage) is not Stage or stage.mx is None or stage not in plan.stages:
        raise InvalidIR("expected a scaled stage from this plan")
    return tfr_operands(plan, inputs, stage, limits=limits, replay_limits=replay_limits)


def tfr_operands(plan: Plan, inputs: Mapping[str, Tensor], stage: Stage, *, limits: Limits = Limits(),
                 replay_limits: ReplayLimits = ReplayLimits()) -> ScheduleReplay:
    """Bound the producer slice, regardless of the ratio of scaled to dense products."""
    _check_tfr(plan)
    if type(stage) is not Stage or not (stage.mx or stage.wgmma) or stage not in plan.stages:
        raise InvalidIR("expected an MX or WGMMA stage from this plan")
    outputs = tuple(dict.fromkeys(stage.operation.inputs))
    graph = plan.graph.slice(outputs, keep_inputs=True)
    return _execute(plan, graph, inputs, limits, replay_limits)


def compare_mx(plan: Plan, reference: ScheduleReplay,
               outputs: Mapping[str, Tensor]) -> tuple[Comparison, ...]:
    """Require raw bytes, including both signs of zero, for every result."""
    _check(plan)
    return compare_tfr(plan, reference, outputs)


def compare_tfr(plan: Plan, reference: ScheduleReplay, outputs: Mapping[str, Tensor], *,
                tolerance: Tolerance = Tolerance()) -> tuple[Comparison, ...]:
    """Compare every scheduled output to the bounded replay, byte-exact by default."""
    _check_tfr(plan)
    if type(reference) is not ScheduleReplay:
        raise InvalidIR("expected a complete TFR schedule replay")
    if reference.plan_sha256 != plan.digest():
        raise InvalidIR("TFR replay belongs to a different RV64 plan")
    stages = [stage for stage in plan.stages if stage.mx or stage.wgmma]
    expected = tuple((s.ordinal, s.operation.name, bool(s.wgmma)) for s in stages)
    if expected != tuple((item.stage, item.name, item.group) for item in reference.matrices):
        raise InvalidIR("TFR replay does not cover the module's matrix stages")
    return compare_outputs(plan.graph, reference.outputs, outputs, tolerance)


@dataclass(frozen=True, slots=True)
class VerifiedTFR:
    result: Result
    reference: ScheduleReplay
    comparisons: tuple[Comparison, ...]
    limits: Limits
    replay_limits: ReplayLimits
    tolerance: Tolerance = Tolerance()

    def describe(self):
        return {
            "run_sha256": self.result.digest(),
            **self.reference.describe(),
            "cpu_limits": asdict(self.limits),
            "replay_limits": asdict(self.replay_limits),
            **({"tolerance": asdict(self.tolerance)} if self.tolerance != Tolerance() else {}),
            "comparisons": [item.describe() for item in self.comparisons],
        }


VerifiedMX = VerifiedTFR


def verify_mx_run(module: Module, inputs: Mapping[str, Tensor], directory: str | Path, *,
                  expected_sha256: str | None = None, limits: Limits = Limits(),
                  replay_limits: ReplayLimits = ReplayLimits()) -> VerifiedMX:
    """Verify a stored device transcript and compare it to a bounded TFR replay."""
    if type(module) is not Module:
        raise InvalidIR("expected a checked RV64 module")
    _check(module.plan)
    return verify_tfr_run(module, inputs, directory, expected_sha256=expected_sha256, limits=limits,
                          replay_limits=replay_limits)


def verify_tfr_run(module: Module, inputs: Mapping[str, Tensor], directory: str | Path, *,
                   expected_sha256: str | None = None, limits: Limits = Limits(),
                   replay_limits: ReplayLimits = ReplayLimits(),
                   tolerance: Tolerance = Tolerance()) -> VerifiedTFR:
    if type(module) is not Module or type(tolerance) is not Tolerance:
        raise InvalidIR("expected a checked RV64 module and comparison policy")
    _check_tfr(module.plan)
    supplied = dict(inputs)
    result = read_run(module, supplied, directory, expected_sha256=expected_sha256)
    simulated = replay_tfr(module.plan, supplied, limits=limits, replay_limits=replay_limits)
    checks = compare_tfr(module.plan, simulated, result.outputs, tolerance=tolerance)
    return VerifiedTFR(result, simulated, checks, limits, replay_limits, tolerance)
