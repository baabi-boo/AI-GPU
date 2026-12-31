# SPDX-License-Identifier: Apache-2.0
"""Exact MX schedule replay, distinct from verification against the source TensorIR."""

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
from .artifact import Module
from .compare import Comparison, Mismatch, compare_tensor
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
    traffic: Receipt

    def describe(self):
        return {
            "stage": self.stage,
            "node": self.name,
            "inputs": self.inputs,
            "format": self.format,
            "replay_sha256": self.result_sha256,
            "traffic": self.traffic.describe(),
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
        return sum(item.traffic.matrices for item in self.matrices)

    @property
    def stored(self):
        return sum(item.traffic.stored for item in self.matrices)

    def reserve(self, limits: ReplayLimits, *, instructions: int, outputs: int):
        """Charge a subsequent single-stage diagnostic to the same replay budget."""
        if type(limits) is not ReplayLimits:
            raise InvalidIR("expected MX replay limits")
        integer(instructions, "MX instructions", 0, (1 << 63) - 1)
        integer(outputs, "MX outputs", 0, (1 << 63) - 1)
        limits.check(self.issued + instructions, self.stored + outputs)

    def describe(self):
        return {
            "reference": "scheduled-mx-tfr-replay",
            "plan_sha256": self.plan_sha256,
            "other_operators": "cpu-tensor-ir",
            "ordinary_nodes": self.ordinary_nodes,
            "matrix_instructions": self.issued,
            "mx_elements": self.stored,
            "stages": [item.describe() for item in self.matrices],
            "output_sha256": {name: value.digest() for name, value in self.outputs.items()},
        }


def _admit(plan: Plan, graph: Graph, limits: Limits, replay_limits: ReplayLimits):
    if type(limits) is not Limits or type(replay_limits) is not ReplayLimits:
        raise InvalidIR("expected CPU and MX replay limits")
    limits.check(graph)
    stages = {s.operation.name: s for s in plan.stages
              if s.mx is not None and s.operation.name in graph.values}
    instructions = sum(stage.mx.grid.issued for stage in stages.values())
    outputs = sum(stage.mx.cost.outputs for stage in stages.values())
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
            if node.kind == "dot_scaled":
                raise InvalidIR(f"{node.name}: missing MX schedule for scaled dot")
            result = evaluate_node(node, tuple(values[name] for name in node.inputs), limits=limits)
            ordinary += 1
        else:
            if stage.operation != node:
                raise InvalidIR(f"{node.name}: inconsistent scheduled MX operation")
            operands = {name: values[name] for name in node.inputs}
            evaluation = replay(stage.mx, operands, limits=replay_limits)
            del operands
            result = evaluation.output
            matrices.append(MatrixReplay(
                stage.ordinal, node.name, node.inputs, stage.mx.instruction.format.value,
                result.digest(), evaluation.receipt,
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


def replay_mx(plan: Plan, inputs: Mapping[str, Tensor], *, limits: Limits = Limits(),
              replay_limits: ReplayLimits = ReplayLimits()) -> ScheduleReplay:
    """Evaluate the planned graph, replaying every scaled product's physical schedule.

    The scheduled graph can include view aliases without a separate launch.
    Such nodes follow TensorIR semantics. Other tensor-core implementations
    are evaluated as ordinary TensorIR operators, without hardware emulation.
    """
    _check(plan)
    return _execute(plan, plan.graph, inputs, limits, replay_limits)


def mx_operands(plan: Plan, inputs: Mapping[str, Tensor], stage: Stage, *, limits: Limits = Limits(),
                replay_limits: ReplayLimits = ReplayLimits()) -> ScheduleReplay:
    """Materialize one MX stage's inputs by replaying its live producers, including prior dots."""
    _check(plan)
    if type(stage) is not Stage or stage.mx is None or stage not in plan.stages:
        raise InvalidIR("expected a scaled stage from this plan")
    outputs = tuple(dict.fromkeys(stage.operation.inputs))
    graph = plan.graph.slice(outputs, keep_inputs=True)
    return _execute(plan, graph, inputs, limits, replay_limits)


def compare_mx(plan: Plan, reference: ScheduleReplay,
               outputs: Mapping[str, Tensor]) -> tuple[Comparison, ...]:
    """Require raw bytes, including both signs of zero, for every result."""
    _check(plan)
    if type(reference) is not ScheduleReplay:
        raise InvalidIR("expected a complete MX schedule replay")
    if reference.plan_sha256 != plan.digest():
        raise InvalidIR("MX replay belongs to a different RV64 plan")
    if set(reference.outputs) != set(plan.graph.outputs) or set(outputs) != set(plan.graph.outputs):
        raise InvalidIR("MX result set differs from the scheduled outputs")
    expected = tuple(stage.operation.name for stage in plan.stages if stage.mx is not None)
    if expected != tuple(item.name for item in reference.matrices):
        raise InvalidIR("MX replay does not cover the module's scaled stages")
    checks = tuple(compare_tensor(name, reference.outputs[name], outputs[name]) for name in plan.graph.outputs)
    if any(not comparison.exact for comparison in checks):
        raise Mismatch(checks)
    return checks


@dataclass(frozen=True, slots=True)
class VerifiedMX:
    result: Result
    reference: ScheduleReplay
    comparisons: tuple[Comparison, ...]
    limits: Limits
    replay_limits: ReplayLimits

    def describe(self):
        return {
            "run_sha256": self.result.digest(),
            **self.reference.describe(),
            "cpu_limits": asdict(self.limits),
            "replay_limits": asdict(self.replay_limits),
            "comparisons": [item.describe() for item in self.comparisons],
        }


def verify_mx_run(module: Module, inputs: Mapping[str, Tensor], directory: str | Path, *,
                  expected_sha256: str | None = None, limits: Limits = Limits(),
                  replay_limits: ReplayLimits = ReplayLimits()) -> VerifiedMX:
    """Verify a stored device transcript and compare it to a bounded TFR replay."""
    if type(module) is not Module:
        raise InvalidIR("expected a checked RV64 module")
    _check(module.plan)
    supplied = dict(inputs)
    result = read_run(module, supplied, directory, expected_sha256=expected_sha256)
    simulated = replay_mx(module.plan, supplied, limits=limits, replay_limits=replay_limits)
    checks = compare_mx(module.plan, simulated, result.outputs)
    return VerifiedMX(result, simulated, checks, limits, replay_limits)
