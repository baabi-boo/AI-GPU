# SPDX-License-Identifier: Apache-2.0
"""Structural estimates for cooperative prefixes and team reductions."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from aigpu_cc import rv64
from aigpu_cc.rv64.plan import LANES

from ..contracts import require


def _up(n, d):
    return (n+d-1)//d


def _traffic(p, grid, passes):
    """Approximate cache-line pressure before considering reuse between packets.

    The stride between neighbouring lanes is a packet, even with
    contiguous storage. A group accessing fewer than eight elements
    has at least one request. Discontinuous reduction axes use the
    conservative bound of one request per active lane.
    """
    jobs = p.rows*grid.visits(0)*grid.warps*passes
    if hasattr(p, "axes"):
        contiguous = p.axes == (p.source.rank-1,) and p.source.strides[-1] == 1
    else:
        contiguous = p.source.strides[p.axis] == 1
    width = p.source.dtype.bytes
    line_groups = _up(((LANES-1)*grid.chunk+1)*width, 32) if contiguous else LANES
    return min(p.source.numel*passes, jobs*line_groups)


@dataclass(frozen=True, slots=True)
class RowCost:
    name: str
    execution: str
    rows: int
    width: int
    precision: str
    warps: int
    passes: int
    live_samples: int
    padded_samples: int
    operand_bytes: int
    output_bytes: int
    local_exchange: int
    shift_words: int
    blocked_warps: int
    depth: int
    arithmetic: int
    memory: int
    synchronize: int
    imbalance: int

    @classmethod
    def inspect(cls, stage: rv64.Stage):
        require(type(stage) is rv64.Stage and (stage.fold is not None or stage.scan is not None),
                "expected a cooperative prefix or reduction stage")
        program = stage.fold or stage.scan
        cost, grid, p = program.cost, program.grid, program.problem
        passes = p.passes if stage.fold else 1
        live = p.source.numel*passes
        slots = grid.items*grid.waves*grid.chunk*passes
        padding = slots-live
        warps = grid.block_size//LANES
        idle_warps = (grid.teams*grid.tiles-p.rows)*grid.warps
        aggregate = _traffic(p, grid, passes)
        if stage.fold:
            execution = "fold"
            local = cost.local_bytes
            total_bytes = cost.global_bytes
            rereads = cost.reads-live
            shifts = cost.lane_shuffles
            waiting = cost.barriers*warps
            depth = cost.serial_depth
            # Team expansion adds local exchange traffic. One warp per
            # team writes out the final value, or reads a winning payload.
            memory = 6*(aggregate+rereads)+4*p.output.numel+2*_up(local, 4*LANES)
            operations = cost.work-cost.reads-cost.writes-shifts
            imbalance = _up(padding, LANES)
        else:
            execution = "scan"
            local = waiting = 0
            total_bytes = cost.operand_bytes
            shifts = cost.shifts+cost.broadcasts
            depth = cost.serial_steps*_up(grid.tiles, grid.blocks)
            head_reads = _up(cost.head_bytes, LANES)
            seed_reads = _up(cost.seed_bytes, 4*LANES)
            stores = min(p.output.numel, p.rows*grid.visits(0)*min(grid.chunk, LANES)
                         if p.output.strides[p.axis] == 1 else p.output.numel)
            memory = 6*(aggregate+head_reads+seed_reads)+4*stores
            operations = cost.work-2*live-cost.head_bytes-cost.seed_bytes//4-shifts
            # The scan work estimate already includes inactive cells.
            imbalance = 0
        arithmetic = _up(operations, LANES)+depth
        synchronize = 2*_up(shifts, LANES)+8*waiting
        imbalance += idle_warps*grid.waves*passes
        return cls(stage.operation.name, execution, p.rows, p.width, program.precision, grid.warps,
                   passes, live, padding, total_bytes-p.output.nbytes, p.output.nbytes,
                   local, shifts, waiting, depth, arithmetic, memory, synchronize, imbalance)

    @property
    def utilization(self):
        return self.live_samples/(self.live_samples+self.padded_samples)

    def describe(self):
        return {**asdict(self), "utilization": self.utilization}


@dataclass(frozen=True, slots=True)
class Rows:
    """Per-stage packet utilization and static pressure on inter-lane communication."""

    stages: tuple[RowCost, ...]

    @classmethod
    def inspect(cls, plan: rv64.Plan):
        require(type(plan) is rv64.Plan, "expected a checked device plan")
        return cls(tuple(RowCost.inspect(s) for s in plan.stages if s.fold or s.scan))

    def describe(self):
        live = sum(s.live_samples for s in self.stages)
        padding = sum(s.padded_samples for s in self.stages)
        return {
            "stages": [stage.describe() for stage in self.stages],
            "total_depth": sum(s.depth for s in self.stages),
            "issued_scalar_slots": live+padding,
            "live_scalar_slots": live,
            "shift_words": sum(s.shift_words for s in self.stages),
            "blocked_warps": sum(s.blocked_warps for s in self.stages),
            "local_exchange": sum(s.local_exchange for s in self.stages),
            "utilization": live/(live+padding) if live else None,
        }
