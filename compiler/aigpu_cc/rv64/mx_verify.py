# SPDX-License-Identifier: Apache-2.0
"""Scheduled TFR replay for scaled MX, structured sparsity, convolution and dense WGMMA."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from .. import conv, flash, fold, moe, norm, scalar, scan, sparse
from ..ir import Graph, InvalidIR, Tensor
from ..ir.types import integer
from ..mx import Receipt, replay
from ..reference import Limits, evaluate_node
from ..simt.replay import ReplayLimits
from ..wgmma.replay import Traffic, replay as replay_group
from .artifact import Module
from .compare import Comparison, Tolerance, compare_outputs
from .plan import Plan, Stage
from .reductions import ordered_fold
from .result import Result, read_run


@dataclass(frozen=True, slots=True)
class MatrixReplay:
    """A per-stage host arithmetic receipt, with no device timing data."""

    stage: int
    name: str
    inputs: tuple[str, ...]
    format: str
    result_sha256: str
    traffic: Receipt | Traffic | sparse.Receipt | conv.Receipt

    @property
    def group(self):
        return type(self.traffic) is Traffic

    @property
    def sparse(self):
        return type(self.traffic) is sparse.Receipt

    @property
    def spatial(self):
        return type(self.traffic) is conv.Receipt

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
            **({"instruction": "wmma_sp"} if self.sparse else {}),
            **({"instruction": "wmma_sync", "implicit": True} if self.spatial else {}),
        }


@dataclass(frozen=True, slots=True)
class AttentionReplay:
    stage: int
    name: str
    result_sha256: str
    receipt: flash.Receipt
    observation: flash.Observation | None

    def describe(self):
        return {
            "stage": self.stage, "node": self.name, "replay_sha256": self.result_sha256,
            "receipt": self.receipt.describe(),
            "observation": self.observation.describe() if self.observation else None,
        }


@dataclass(frozen=True, slots=True)
class NormalizationReplay:
    stage: int
    name: str
    rows: int
    width: int
    algorithm: norm.Algorithm
    warps: int
    output: norm.Output
    result_sha256: str
    values_sha256: str | None
    scales_sha256: str | None

    @classmethod
    def capture(cls, stage: Stage, result: Tensor):
        p = stage.norm.problem
        values = scales = None
        if p.bundle:
            first, second = p.bundle.split(result)
            values, scales = first.digest(), second.digest()
        return cls(stage.ordinal, p.operation.name, p.rows, p.width, p.algorithm, p.warps, p.output,
                   result.digest(), values, scales)


@dataclass(frozen=True, slots=True)
class ExpertReplay:
    stage: int
    name: str
    router: moe.Router
    result_sha256: str
    receipt: moe.Receipt


@dataclass(frozen=True, slots=True)
class MapReplay:
    stage: int
    name: str
    result_sha256: str
    receipt: scalar.Receipt


@dataclass(frozen=True, slots=True)
class FoldReplay:
    stage: int
    name: str
    receipt: fold.Receipt


@dataclass(frozen=True, slots=True)
class ScanReplay:
    stage: int
    name: str
    receipt: scan.Receipt


@dataclass(frozen=True, slots=True)
class ScheduleReplay:
    """A bounded execution of a scheduled graph or its requested input slice."""

    outputs: Mapping[str, Tensor]
    matrices: tuple[MatrixReplay, ...]
    ordinary_nodes: int
    plan_sha256: str
    attention: tuple[AttentionReplay, ...] = ()
    normalization: tuple[NormalizationReplay, ...] = ()
    experts: tuple[ExpertReplay, ...] = ()
    ordered_folds: tuple[str, ...] = ()
    maps: tuple[MapReplay, ...] = ()
    reductions: tuple[FoldReplay, ...] = ()
    scans: tuple[ScanReplay, ...] = ()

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
        compressed = sum(item.stored for item in self.matrices if item.sparse)
        implicit = sum(item.stored for item in self.matrices if item.spatial)
        label = "scheduled-tfr-replay" if dense or compressed or implicit else "scheduled-mx-tfr-replay"
        if self.attention:
            label = "scheduled-attention-tfr-replay" if self.matrices else "scheduled-attention-replay"
        if self.normalization or self.experts or self.maps or self.reductions or self.scans:
            names = ["experts"] if self.experts else []
            if self.normalization:
                names.append("normalization")
            if self.attention:
                names.append("attention")
            if self.matrices:
                names.append("tfr")
            if self.maps:
                names.append("maps")
            if self.reductions:
                names.append("fold")
            if self.scans:
                names.append("scan")
            label = "scheduled-"+"-".join(names)+"-replay"
        return {
            "reference": label,
            "plan_sha256": self.plan_sha256,
            "other_operators": "cpu-tensor-ir",
            **({"ordered_folds": list(self.ordered_folds)} if self.ordered_folds else {}),
            "ordinary_nodes": self.ordinary_nodes,
            "matrix_instructions": self.issued,
            "mx_elements": self.stored-dense-compressed-implicit,
            **({"convolution_elements": implicit} if implicit else {}),
            **({"wgmma_elements": dense} if dense else {}),
            **({"sparse_elements": compressed} if compressed else {}),
            "stages": [item.describe() for item in self.matrices],
            **({"attention": [item.describe() for item in self.attention]} if self.attention else {}),
            **({"normalization": [asdict(item) for item in self.normalization]} if self.normalization else {}),
            **({"experts": [asdict(item) for item in self.experts]} if self.experts else {}),
            **({"maps": [asdict(item) for item in self.maps]} if self.maps else {}),
            **({"reductions": [asdict(item) for item in self.reductions]} if self.reductions else {}),
            **({"scans": [asdict(item) for item in self.scans]} if self.scans else {}),
            "output_sha256": {name: value.digest() for name, value in self.outputs.items()},
        }


def _admit(plan: Plan, graph: Graph, limits: Limits, replay_limits: ReplayLimits,
           online_limits: flash.ReplayLimits | None):
    if type(limits) is not Limits or type(replay_limits) is not ReplayLimits:
        raise InvalidIR("expected CPU and TFR replay limits")
    attention = {}
    experts = {s.operation.name: s for s in plan.stages
               if s.moe is not None and s.operation.name in graph.values}
    maps = {s.operation.name: s for s in plan.stages
            if s.maps is not None and s.operation.name in graph.values}
    reductions = {s.operation.name: s for s in plan.stages
                  if s.fold is not None and s.operation.name in graph.values}
    scans = {s.operation.name: s for s in plan.stages
             if s.scan is not None and s.operation.name in graph.values}
    if online_limits is None and not experts and not maps and not reductions and not scans:
        limits.check(graph)
    else:
        if online_limits is not None and type(online_limits) is not flash.ReplayLimits:
            raise InvalidIR("expected attention replay limits")
        attention = {s.operation.name: s for s in plan.stages
                     if online_limits is not None and s.flash is not None and s.operation.name in graph.values}
        # Online stages do not materialize the score matrix. Bound their
        # padded arithmetic and result buffers separately. Other stages,
        # including TFR products, retain ordinary TensorIR admission.
        work = elements = ordinary = 0
        for name in graph.outputs:
            if graph.types[name].numel > limits.max_elements:
                raise InvalidIR(f"{name}: output exceeds the per-value reference limit")
        for node in graph.nodes:
            types = tuple(graph.types[s] for s in node.inputs)
            if node.name in attention:
                if any(spec.numel > limits.max_elements for spec in (*types, node.type)):
                    raise InvalidIR(f"{node.name}: tensor exceeds the per-value reference limit")
                work += attention[node.name].work
                elements += node.type.numel
            else:
                cost = limits.check_node(node, types)
                if node.name in maps:
                    cost = max(cost, maps[node.name].work)
                if node.name in reductions:
                    cost = max(cost, reductions[node.name].fold.replay_work)
                if node.name in scans:
                    cost = max(cost, scans[node.name].work)
                ordinary += experts[node.name].work if node.name in experts else cost
                if ordinary > limits.max_work:
                    raise InvalidIR(f"{node.name}: exceeds reference work limit")
        if online_limits is not None:
            online_limits.check(work, elements)
    stages = {s.operation.name: s for s in plan.stages
              if (s.mx or s.wgmma or s.sparse or s.conv) and s.operation.name in graph.values}
    instructions = sum(stage.mx.grid.issued if stage.mx else
                       stage.wgmma.grid.issues if stage.wgmma else (stage.sparse or stage.conv).grid.matrix_ops
                       for stage in stages.values())
    outputs = sum(stage.operation.type.numel for stage in stages.values())
    replay_limits.check(instructions, outputs)
    return {**stages, **attention, **experts, **maps, **reductions, **scans}


def _execute(plan: Plan, graph: Graph, inputs: Mapping[str, Tensor],
             limits: Limits, replay_limits: ReplayLimits, *,
             online_limits: flash.ReplayLimits | None = None,
             observe_fold=None,
             watch: tuple[str, flash.Watch] | None = None):
    stages = _admit(plan, graph, limits, replay_limits, online_limits)
    if watch is not None:
        if (type(watch) is not tuple or len(watch) != 2 or type(watch[0]) is not str
                or type(watch[1]) is not flash.Watch or watch[0] not in stages
                or stages[watch[0]].flash is None):
            raise InvalidIR("attention watch must name a scheduled attention stage")
        watch[1].check(stages[watch[0]].flash)
    values = graph.bindings(inputs)
    keep = set(graph.outputs)
    remaining = {key: len(consumers) for key, consumers in graph.uses.items()}
    matrices = []
    attention = []
    normalization = []
    experts = []
    maps = []
    folds = []
    reductions = []
    scans = []
    row_stages = {s.operation.name: s for s in plan.stages if s.norm is not None}
    ordinary = 0
    for node in graph.nodes:
        stage = stages.get(node.name)
        if stage is None:
            if node.kind == "scalar_map":
                raise InvalidIR(f"{node.name}: missing register schedule")
            if node.kind == "dot_sparse":
                raise InvalidIR(f"{node.name}: missing sparse schedule")
            if node.kind in ("conv2d", "conv2d_dx", "conv2d_dw") and plan.options.conv:
                raise InvalidIR(f"{node.name}: missing implicit convolution schedule")
            if node.kind == "expert_mlp":
                raise InvalidIR(f"{node.name}: missing expert schedule")
            if node.kind == "dot_scaled" and plan.options.mx:
                raise InvalidIR(f"{node.name}: missing MX schedule for scaled dot")
            if node.kind == "matmul" and plan.options.wgmma:
                raise InvalidIR(f"{node.name}: missing WGMMA schedule for dense product")
            if online_limits and node.kind == "attention":
                raise InvalidIR(f"{node.name}: missing online attention schedule")
            if node.kind in ("sum", "mean") and node.type.dtype.floating:
                result = ordered_fold(node, values[node.inputs[0]])
                folds.append(node.name)
            else:
                result = evaluate_node(node, tuple(values[name] for name in node.inputs), limits=limits)
            if node.kind == "normalize_apply":
                stage = row_stages.get(node.name)
                if stage is None or stage.operation != node:
                    raise InvalidIR(f"{node.name}: inconsistent scheduled normalization")
                normalization.append(NormalizationReplay.capture(stage, result))
            else:
                ordinary += 1
        elif stage.scan is not None:
            if stage.operation != node:
                raise InvalidIR(f"{node.name}: inconsistent cooperative scan")
            evaluation = scan.replay(stage.scan, tuple(values[k] for k in node.inputs), limits=limits)
            result = evaluation.output
            scans.append(ScanReplay(stage.ordinal, node.name, evaluation.receipt))
            del evaluation
        elif stage.fold is not None:
            if stage.operation != node:
                raise InvalidIR(f"{node.name}: inconsistent cooperative reduction")
            evaluation = fold.replay(stage.fold, values[node.inputs[0]], limits=limits)
            result = evaluation.output
            reductions.append(FoldReplay(stage.ordinal, node.name, evaluation.receipt))
            if observe_fold is not None:
                observe_fold(stage, values[node.inputs[0]], result)
            del evaluation
        elif stage.maps is not None:
            if stage.operation != node:
                raise InvalidIR(f"{node.name}: inconsistent scheduled map")
            evaluation = scalar.replay(stage.maps, tuple(values[k] for k in node.inputs), limits=limits)
            result = evaluation.output
            maps.append(MapReplay(stage.ordinal, node.name, result.digest(), evaluation.receipt))
            del evaluation
        elif stage.moe is not None:
            if stage.operation != node:
                raise InvalidIR(f"{node.name}: inconsistent scheduled expert operation")
            evaluation = moe.replay(stage.moe, tuple(values[n] for n in node.inputs), limits=limits)
            result = evaluation.output
            experts.append(ExpertReplay(stage.ordinal, node.name, stage.moe.problem.router,
                                        result.digest(), evaluation.receipt))
            del evaluation
        else:
            if stage.operation != node:
                raise InvalidIR(f"{node.name}: inconsistent scheduled TFR operation")
            operands = {name: values[name] for name in node.inputs}
            if stage.flash is not None:
                capture = watch[1] if watch and watch[0] == node.name else None
                evaluation = flash.replay(stage.flash, operands, limits=online_limits, watch=capture)
            elif stage.mx is not None:
                evaluation = replay(stage.mx, operands, limits=replay_limits)
                encoding = stage.mx.instruction.format.value
                traffic = evaluation.receipt
            elif stage.sparse is not None:
                evaluation = sparse.replay(stage.sparse, operands, limits=replay_limits)
                encoding = stage.sparse.instruction.kind.value
                traffic = evaluation.receipt
            elif stage.conv is not None:
                evaluation = conv.replay(stage.conv, operands, limits=replay_limits)
                encoding = stage.conv.grid.kind.value
                traffic = evaluation.receipt
            else:
                evaluation = replay_group(stage.wgmma, operands, limits=replay_limits)
                encoding = stage.wgmma.instruction.kind.value
                traffic = evaluation.traffic
            del operands
            result = evaluation.output
            if stage.flash is not None:
                attention.append(AttentionReplay(
                    stage.ordinal, node.name, result.digest(), evaluation.receipt, evaluation.observation,
                ))
            else:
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
    return ScheduleReplay(table, tuple(matrices), ordinary, plan.digest(), tuple(attention),
                          tuple(normalization), tuple(experts), tuple(folds), tuple(maps), tuple(reductions),
                          tuple(scans))


def _check(plan: Plan):
    if type(plan) is not Plan or not any(s.mx is not None for s in plan.stages):
        raise InvalidIR("expected an RV64 plan with at least one MX stage")


def _check_tfr(plan: Plan):
    if type(plan) is not Plan or not any(s.mx or s.wgmma or s.sparse or s.conv for s in plan.stages):
        raise InvalidIR("expected an RV64 plan with an MX or WGMMA stage, sparse WMMA or convolution")


def replay_tfr(plan: Plan, inputs: Mapping[str, Tensor], *, limits: Limits = Limits(),
               replay_limits: ReplayLimits = ReplayLimits()) -> ScheduleReplay:
    """Use physical MX, sparse, convolution and WGMMA arithmetic and TensorIR for remaining operators.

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
    if (type(stage) is not Stage or not (stage.mx or stage.wgmma or stage.sparse or stage.conv)
            or stage not in plan.stages):
        raise InvalidIR("expected an MX, WGMMA, sparse or convolution stage from this plan")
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
    if type(reference) is ScheduleReplay and reference.attention:
        raise InvalidIR("use compare_flash for a replay including online attention")
    return _compare_schedule(plan, reference, outputs, tolerance)


def _compare_schedule(plan: Plan, reference: ScheduleReplay, outputs: Mapping[str, Tensor],
                      tolerance: Tolerance):
    if type(reference) is not ScheduleReplay:
        raise InvalidIR("expected a complete schedule replay")
    if reference.plan_sha256 != plan.digest():
        raise InvalidIR("TFR replay belongs to a different RV64 plan")
    stages = [stage for stage in plan.stages if stage.mx or stage.wgmma or stage.sparse or stage.conv]
    expected = tuple((s.ordinal, s.operation.name, bool(s.wgmma), bool(s.sparse), bool(s.conv)) for s in stages)
    if expected != tuple((i.stage, i.name, i.group, i.sparse, i.spatial) for i in reference.matrices):
        raise InvalidIR("TFR replay does not cover the module's matrix stages")
    normalized = [(s.ordinal, s.operation.name) for s in plan.stages if s.norm is not None]
    if normalized != [(item.stage, item.name) for item in reference.normalization]:
        raise InvalidIR("replay does not cover the scheduled normalizations")
    experts = [(s.ordinal, s.operation.name) for s in plan.stages if s.moe is not None]
    if experts != [(item.stage, item.name) for item in reference.experts]:
        raise InvalidIR("replay does not cover the scheduled experts")
    maps = [(s.ordinal, s.operation.name) for s in plan.stages if s.maps is not None]
    if maps != [(item.stage, item.name) for item in reference.maps]:
        raise InvalidIR("replay does not cover the scalar register programs")
    reductions = [(s.ordinal, s.operation.name) for s in plan.stages if s.fold is not None]
    if reductions != [(item.stage, item.name) for item in reference.reductions]:
        raise InvalidIR("replay does not cover the cooperative reductions")
    scans = [(s.ordinal, s.operation.name) for s in plan.stages if s.scan is not None]
    if scans != [(item.stage, item.name) for item in reference.scans]:
        raise InvalidIR("replay does not cover the cooperative scans")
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
