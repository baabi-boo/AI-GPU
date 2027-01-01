# SPDX-License-Identifier: Apache-2.0
"""Resource and traffic estimates for the JIT's register-allocated map stages."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from aigpu_cc import rv64, scalar
from aigpu_cc.ir.types import integer
from aigpu_cc.regalloc import Dependencies
from aigpu_cc.tile.trace import Range

from ..contracts import require


def _ceil(numerator, denominator):
    return (numerator+denominator-1)//denominator


def _spans(warps, samples):
    """Take one full warp per stratum and measure the final warp directly.

    Each sample represents an interval of neighboring full warps.
    Sampling every warp gives exact sector counts. Sampling a single
    warp is permitted only for a one-warp program.
    """
    if warps <= samples:
        yield from ((i, 1) for i in range(warps))
        return
    count = samples-1
    for i in range(count):
        first = i*(warps-1)//count
        end = (i+1)*(warps-1)//count
        yield (first+end-1)//2, end-first
    yield warps-1, 1


@dataclass(frozen=True, slots=True)
class MapEstimate:
    """Analytic service demand for one scheduled map.

    Loads that broadcast a single address require one sector per
    warp. Repeated input loads are separate requests. No inter-warp
    cache retention or toolchain loop costs are assumed.
    """

    node: str
    warps: int
    sampled_warps: int
    loads: int
    stores: int
    local_passes: int
    local_replays: int
    global_bytes: int
    local_bytes: int
    peak_live: int
    registers: int
    spill_slots: int
    frame: int
    flow: int
    dependencies: int
    compute: int
    memory: int
    tail: int

    @property
    def exhaustive(self):
        return self.warps == self.sampled_warps

    @classmethod
    def inspect(cls, plan: rv64.Plan, stage: rv64.Stage, *, samples=16):
        require(type(plan) is rv64.Plan and type(stage) is rv64.Stage and stage.maps is not None,
                "expected a register stage in an RV64 plan")
        require(any(s is stage for s in plan.stages), "map stage absent from plan")
        samples = integer(samples, "warp sample count", 2, 4096)
        program = stage.maps
        operation = stage.operation
        storage = plan.scheduled.plan.storage
        offsets = {key: storage[key].offset for key in (*operation.inputs, operation.name)}
        bases = scalar.Addresses.bind(program, offsets)
        lanes = scalar.LANES
        warps = _ceil(program.items, lanes)
        loads = stores = 0
        for index, size in _spans(warps, samples):
            stream = scalar.requests(program, bases=bases, scope=Range(index, 1), local=False)
            for request in stream:
                charge = size*len(request.cache_lines(32))
                if request.reading:
                    loads += charge
                else:
                    stores += charge
        costs = program.allocation.cost
        replay = 0
        if not program.scratch.interleave:
            # Compact stripes pair two stores in one bank word. A
            # one-lane final warp does not need a second pass.
            replay = costs.spills*(warps-int(program.items % lanes == 1))
        local = (costs.spills+costs.reloads)*warps+replay
        graph = Dependencies(program.allocation)
        flow = max(graph.flow)
        chain = max(graph.physical)
        # Unit weight for sign/add/multiply. Square root and division
        # are long-latency instructions on the in-order simulator.
        expensive = sum(name in ("fsqrt.s", "fdiv.s") for name in program.selection.opcodes)
        per_warp = costs.operations+4*expensive+chain-flow
        compute = _ceil(per_warp*program.items, lanes)
        tail = per_warp*warps-compute
        memory = 6*loads+4*stores+2*local
        return cls(operation.name, warps, min(warps, samples), loads, stores, local, replay,
                   program.global_traffic, program.local_traffic, program.allocation.live.peak,
                   costs.registers_used, costs.slots, program.local_bytes, flow, chain, compute, memory, tail)

    def describe(self):
        return {**asdict(self), "all_warps": self.exhaustive}


@dataclass(frozen=True, slots=True)
class RegisterEstimate:
    """Cross-stage pressure envelope for a compiled kernel's scalar maps."""

    stages: tuple[MapEstimate, ...]

    @classmethod
    def inspect(cls, plan: rv64.Plan, *, samples=16):
        require(type(plan) is rv64.Plan, "expected an RV64 plan")
        stages = tuple(MapEstimate.inspect(plan, stage, samples=samples)
                       for stage in plan.stages if stage.maps)
        require(stages, "plan contains no scalar register stages")
        return cls(stages)

    @property
    def max_frame(self):
        return max(stage.frame for stage in self.stages)

    @property
    def registers(self):
        return max(stage.registers for stage in self.stages)

    @property
    def local_bytes(self):
        return sum(stage.local_bytes for stage in self.stages)

    @property
    def global_bytes(self):
        return sum(stage.global_bytes for stage in self.stages)

    @property
    def global_sectors(self):
        return sum(stage.loads+stage.stores for stage in self.stages)

    @property
    def local_passes(self):
        return sum(stage.local_passes for stage in self.stages)

    @property
    def exhaustive(self):
        return all(stage.exhaustive for stage in self.stages)

    def describe(self):
        return {
            "maps": [stage.describe() for stage in self.stages],
            "peak_registers": self.registers, "peak_frame_bytes": self.max_frame,
            "global_bytes": self.global_bytes, "local_bytes": self.local_bytes,
            "estimated_global_sectors": self.global_sectors, "local_passes": self.local_passes,
            "all_warps": self.exhaustive, "sector_bytes": 32,
        }
