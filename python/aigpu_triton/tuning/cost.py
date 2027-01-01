# SPDX-License-Identifier: Apache-2.0
"""Static pruning model for a sequence of persistent RV64 stages.

Scores are dimensionless ordering terms, never simulated measurements.
The model prices uncoalesced loads, CTA fences, descriptor writes and
waves of partial CTAs separately. The hardware run decides the winner.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from aigpu_cc import reference, rv64
from aigpu_cc.ir import fingerprint
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.rv64.build import sha256
from aigpu_cc.rv64.plan import CORES, LANES, LOCAL_BYTES, WARPS

from ..archive import Archive
from ..contracts import require
from ..kernel import Compilation
from .design import Design
from .registers import MapEstimate
from .rows import RowCost


def _up(numerator, denominator):
    return (numerator + denominator - 1) // denominator


def oracle_work(variant: Compilation) -> int:
    graph = variant.graph
    return sum(reference.element_work(n, tuple(graph.types[s] for s in n.inputs))
               for n in graph.nodes)


@dataclass(frozen=True, slots=True)
class StageCost:
    node: str
    kind: str
    execution: str
    grid: int
    block: int
    resident_per_core: int
    waves: int
    max_rounds: int
    input_bytes: int
    output_bytes: int
    dcr_writes: int
    arithmetic: int
    memory: int
    synchronize: int
    imbalance: int
    score: int

    @classmethod
    def estimate(cls, stage: rv64.Stage, plan: rv64.Plan) -> StageCost:
        op = stage.operation
        warps = stage.block // LANES
        resident = WARPS // warps
        if stage.local_bytes:
            resident = min(resident, LOCAL_BYTES // stage.local_bytes)
        require(resident > 0, f"{op.name} has no resident blocks")
        waves = _up(stage.grid, CORES * resident)
        rounds = _up(stage.items, stage.threads)
        active = min(stage.grid, CORES * resident)
        writes = 0
        input_bytes = sum(plan.graph.types[k].nbytes for k in op.inputs)
        output_bytes = op.type.nbytes
        if stage.maps:
            execution = "map"
            estimates = MapEstimate.inspect(plan, stage)
            input_bytes = estimates.global_bytes-output_bytes
            compute = estimates.compute
            memory = estimates.memory
            synchronize = 0
            imbalance = estimates.tail
        elif stage.fold or stage.scan:
            rates = RowCost.inspect(stage)
            execution = rates.execution
            input_bytes = rates.operand_bytes
            compute = rates.arithmetic
            memory = rates.memory
            synchronize = rates.synchronize
            imbalance = rates.imbalance
        elif stage.wmma:
            execution = "wmma"
            matrix = stage.wmma.selection.best
            geometry = matrix.geometry
            estimates = matrix.estimate
            input_bytes = geometry.input_bytes + geometry.bias_bytes
            compute = estimates.compute
            memory = estimates.transfer + estimates.local
            synchronize = estimates.synchronize
            imbalance = estimates.imbalance
        elif stage.wgmma:
            execution = "wgmma"
            estimates = stage.wgmma.cost
            input_bytes = estimates.input_bytes + estimates.bias_bytes
            terms = estimates.terms()
            compute = terms["compute"] + terms["pressure"]
            memory = terms["global"] + terms["local"] + terms["setup"]
            synchronize = terms["control"]
            imbalance = terms["wave_overhead"]
        elif stage.flash:
            execution = "flash"
            attention = stage.flash
            estimates = attention.cost
            input_bytes = estimates.traffic.reads
            compute = _up(2*estimates.dot_macs+3*estimates.streamed_values, LANES)
            compute += 16*attention.grid.dot_count+2*estimates.shuffles
            memory = 6*_up(input_bytes, 32)+4*_up(output_bytes, 32)
            memory += 2*_up(estimates.traffic.local_bytes, 4*LANES)
            synchronize = 8*estimates.fences*warps
            slots = attention.grid.tiles*attention.grid.shape.consumers
            imbalance = _up(compute*(slots-attention.grid.active_rows), attention.grid.active_rows)
        elif stage.moe:
            execution = "moe"
            p = stage.moe.problem
            estimates = stage.moe.cost
            traffic = estimates.traffic
            input_bytes = traffic.global_bytes-traffic.stores
            # Selection is serial, even on a multi-warp CTA.
            compute = _up(estimates.work, LANES)+_up(traffic.routing, 4)
            memory = 6*_up(input_bytes, 32)+4*_up(output_bytes, 32)
            memory += 2*_up(traffic.local_bytes, 4*LANES)
            synchronize = 8*estimates.barriers*warps
            unproductive = estimates.idle_hidden*p.width*(1+p.gated)+estimates.idle_columns*p.k*p.hidden
            imbalance = _up(unproductive, LANES)
        elif stage.norm:
            execution = "norm"
            estimates = stage.norm.cost
            traffic = estimates.traffic
            input_bytes = traffic.global_bytes-traffic.result
            compute = _up(estimates.work, LANES)
            if stage.norm.problem.algorithm.value == "ordered":
                source = stage.norm.problem.source
                compute += source.numel*(1+stage.norm.problem.center)
            memory = 6*_up(input_bytes, 32)+4*_up(output_bytes, 32)
            memory += 2*_up(traffic.local_bytes, 4*LANES)
            synchronize = 8*estimates.barriers*warps
            productive = stage.items-estimates.wasted_workers
            imbalance = _up(compute*estimates.wasted_workers, productive)
        elif stage.conv:
            execution = "conv"
            estimates = stage.conv.cost
            grid = stage.conv.grid
            input_bytes = estimates.global_bytes
            compute = estimates.matrices*32 + _up(2*estimates.packed+estimates.padded_spatial, LANES)
            memory = 6*_up(estimates.global_reads, LANES)+4*_up(output_bytes, 32)
            memory += 2*_up(estimates.local_reads+estimates.local_writes, LANES)
            synchronize = 8*estimates.barriers*warps
            idle = grid.tiles*grid.rectangle.warps-grid.active_warps
            imbalance = _up(idle*compute, grid.active_warps)
        elif stage.sparse:
            execution = "sparse"
            estimates = stage.sparse.cost
            grid = stage.sparse.grid
            input_bytes = estimates.global_bytes-estimates.stores
            compute = _up(estimates.reductions+6*estimates.selectors, LANES)
            memory = 6*_up(estimates.scalar_reads, LANES)+4*_up(output_bytes, 32)
            memory += 2*_up(estimates.local_bytes, 4*LANES)
            synchronize = 8*estimates.barriers*warps
            idle = grid.tiles*grid.rectangle.warps-grid.active_warps
            imbalance = _up(idle*compute, grid.active_warps)
        elif stage.mx:
            execution = "mx"
            estimates = stage.mx.cost
            input_bytes = estimates.input_bytes
            compute = estimates.issued * 32
            memory = 6*_up(estimates.global_requests, LANES) + 2*estimates.local_requests
            synchronize = 8*estimates.barriers + estimates.critical_pack_groups
            imbalance = estimates.score - compute - memory - synchronize
        elif stage.tile:
            execution = "shared"
            candidate = stage.tile.candidate
            estimates = candidate.cost
            input_bytes = candidate.geometry.read_bytes
            compute = estimates.arithmetic_weight + estimates.register_weight
            memory = estimates.memory_weight
            synchronize = estimates.synchronization_weight
            imbalance = 0
        elif stage.dxa:
            execution = "dxa"
            # A clipped descriptor can read less than the full tile.
            # Account for zero filling and the following global stores.
            transfer = stage.dxa
            writes = len(transfer.words)
            input_bytes = output_bytes + plan.graph.types[op.inputs[1]].nbytes
            compute = _up(stage.work, LANES) + transfer.programs * transfer.rank
            memory = (_up(input_bytes, 64) * 6 + _up(output_bytes, 32) * 4
                      + _up(op.type.numel, LANES) * 2)
            synchronize = transfer.programs * (2 * warps * 8 + 1) + writes * 4
            imbalance = 0
        else:
            execution = "scalar"
            # One register operation per lane group is a lower bound. Complex
            # math and serial folds carry an explicit instruction multiplier.
            factor = 1
            if op.kind in ("matmul", "conv2d", "conv2d_dx", "conv2d_dw", "attention"):
                factor = 3
            if op.kind in ("exp", "log", "expm1", "log1p", "tanh", "gelu", "softmax",
                           "rms_norm", "layer_norm"):
                factor = 5
            compute = _up(stage.work, LANES) * factor
            uncoalesced = op.kind in ("gather", "scatter_add", "take_along_axis")
            read_lines = _up(input_bytes, 8 if uncoalesced else 32)
            memory = read_lines * 6 + _up(output_bytes, 32) * 4
            synchronize = 0
            # A work item is a whole scalar fold for softmax or scan.
            # Every inactive lane in the final warp pays for a masked loop.
            issued = _up(stage.items, LANES) * LANES
            imbalance = _up(compute * (issued - stage.items), stage.items)
        # Launch and receipt costs remain even for a single active item.
        # Penalize undersubscribed grids and the last partial resident wave.
        terms = compute + memory + synchronize + imbalance
        partial = _up(terms * (waves * active - stage.grid), stage.grid)
        score = _up((terms + partial) * CORES, min(active, CORES))
        score += 20 + 3 * warps * waves + 2 * stage.grid
        return cls(op.name, op.kind, execution, stage.grid, stage.block, resident, waves, rounds,
                   input_bytes, output_bytes, writes, compute, memory, synchronize,
                   imbalance + partial, score)

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Forecast:
    index: int
    variant_key: str
    archive_sha256: str
    plan_sha256: str
    binary_key: str
    score: int
    programs: int
    stages: int
    threads: int
    max_local: int
    arena_bytes: int
    source_bytes: int
    device_work: int
    oracle_work: int
    dxa_issues: int
    descriptor_writes: int
    matrix_stages: int
    longest_rounds: int
    input_bytes: int
    output_bytes: int
    inactive_lanes: int
    depth: int

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Breakdown:
    variant: Compilation
    plan: rv64.Plan
    stages: tuple[StageCost, ...]
    summary: Forecast

    @classmethod
    def compute(cls, design: Design, index: int) -> Breakdown:
        variant = design.compile(index)
        options = design.space.configs[index].options(variant)
        plan = rv64.lower(variant.graph, options)
        source = rv64.emit_source(plan)
        costs = tuple(StageCost.estimate(stage, plan) for stage in plan.stages)
        # Candidate limits and frontend specialization names can differ while
        # producing identical launches. Compare the values, storage, binding
        # and typed output names as well as the generated translation unit.
        identity = {
            "source": sha256(source),
            "commands": sha256(plan.descriptor()),
            "graph": fingerprint(plan.graph),
            "storage": plan.scheduled.plan.describe(),
            "bindings": variant.lowered.outputs,
        }
        summary = Forecast(
            index=index,
            variant_key=variant.key(),
            archive_sha256=Archive(variant).digest(),
            plan_sha256=plan.digest(),
            binary_key=sha256(encode_json(identity)),
            score=sum(c.score for c in costs),
            programs=variant.grid.size,
            stages=len(costs),
            threads=plan.completions,
            max_local=max(stage.local_bytes for stage in plan.stages),
            arena_bytes=plan.scheduled.plan.nbytes,
            source_bytes=len(source),
            device_work=plan.work,
            oracle_work=oracle_work(variant),
            dxa_issues=sum(c.execution == "dxa" for c in costs),
            descriptor_writes=sum(c.dcr_writes for c in costs),
            matrix_stages=sum(c.execution in ("wmma", "shared", "mx", "sparse", "wgmma", "flash", "conv")
                              for c in costs),
            longest_rounds=max(c.max_rounds for c in costs),
            input_bytes=sum(c.input_bytes for c in costs),
            output_bytes=sum(c.output_bytes for c in costs),
            inactive_lanes=sum(effect.elements - effect.active for effect in variant.effects),
            depth=max((effect.max_fan_in for effect in variant.effects), default=0),
        )
        return cls(variant, plan, costs, summary)

    def describe(self) -> dict:
        return {"forecast": self.summary.describe(), "stages": [c.describe() for c in self.stages]}
