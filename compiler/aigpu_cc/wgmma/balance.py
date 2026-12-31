# SPDX-License-Identifier: Apache-2.0
"""Whole-launch, per-warp matrix activity and local producer demand."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..ir import InvalidIR
from ..rv64x.matrix import LANES, Role
from ..simt.balance import Spread
from ..tile.trace import Direction, Operand, Request
from .fetch import Fetch
from .instruction import ROWS
from .planner import Program
from .trace import counts, representative_groups


@dataclass(frozen=True, slots=True)
class Work:
    warp: int
    consumer: bool
    global_groups: int
    masked_groups: int
    reads: int
    bytes: int
    pack_groups: int
    pack_grants: int
    register_words: int
    a_refills: int
    b_refills: int
    descriptor_words: int
    descriptor_reads: int
    issues: int
    micro_ops: int
    issued_macs: int
    useful_macs: int
    destinations: int
    full_tiles: int
    partial_tiles: int
    empty_tiles: int
    fences: int

    @property
    def idle_lanes(self):
        return self.global_groups*LANES - self.reads - self.destinations

    @property
    def replays(self):
        return self.pack_grants - self.pack_groups

    @property
    def masked_macs(self):
        return self.issued_macs - self.useful_macs

    def describe(self):
        return {
            **asdict(self),
            "inactive_lanes": self.idle_lanes,
            "pack_replays": self.replays,
            "masked_macs": self.masked_macs,
        }


@dataclass(slots=True)
class _Tally:
    global_groups: int = 0
    masked_groups: int = 0
    reads: int = 0
    bytes: int = 0
    pack_groups: int = 0
    pack_grants: int = 0
    destinations: int = 0

    def add(self, request: Request, copies: int):
        if request.direction is Direction.FILL:
            self.pack_groups += copies
            self.pack_grants += copies*len(request.service().passes)
            return
        self.global_groups += copies
        if not request.active:
            self.masked_groups += copies
        values = copies*request.active
        if request.operand is Operand.RESULT:
            self.destinations += values
        else:
            self.reads += values
        self.bytes += request.width*values

    def finish(self, program: Program, warp: int):
        grid = program.grid
        consumer = warp < grid.consumers
        full = partial = a = b = words = reads = 0
        if consumer:
            for height, rows in grid.rows.pieces():
                for width, columns in grid.columns.pieces():
                    active = rows*columns*grid.product.batches
                    top = height - warp*ROWS
                    if top >= ROWS and width == grid.width:
                        full += active
                    elif top > 0:
                        partial += active
            for refill in Fetch(program.storage, 0, warp).stream():
                if refill.role is Role.A:
                    a += grid.steps
                else:
                    b += grid.steps
                words += grid.steps * len(refill.bytes)
                reads += grid.steps * refill.reads
        registers = ROWS*4*grid.steps if consumer and program.instruction.register_left else 0
        issues = grid.steps if consumer else 0
        return Work(
            warp=warp, consumer=consumer, **asdict(self),
            register_words=registers,
            a_refills=a, b_refills=b,
            descriptor_words=words,
            descriptor_reads=reads,
            issues=issues,
            micro_ops=issues*2*grid.width,
            issued_macs=issues*ROWS*grid.width*grid.depth.tile,
            useful_macs=self.destinations*grid.product.k,
            full_tiles=full, partial_tiles=partial, empty_tiles=grid.tiles-full-partial,
            fences=program.cost.fences,
        )


@dataclass(frozen=True, slots=True)
class Balance:
    warps: tuple[Work, ...]
    final_round: int
    persistent_rounds: int

    def verify(self, program: Program):
        grid = program.grid
        cost = program.cost
        if len(self.warps) != grid.warps:
            raise InvalidIR("incorrect WGMMA warp count")
        if (self.persistent_rounds-1)*grid.blocks + self.final_round != grid.tiles:
            raise InvalidIR("inconsistent WGMMA persistent rounds")
        for work in self.warps:
            if min(work.replays, work.masked_macs, work.idle_lanes, work.empty_tiles) < 0:
                raise InvalidIR("WGMMA static activity exceeds a physical limit")
            if work.fences != cost.fences:
                raise InvalidIR("WGMMA warp missed a CTA fence")
        expected = {
            "global_groups": counts(program).global_groups,
            "reads": cost.global_reads,
            "bytes": cost.input_bytes + cost.bias_bytes + cost.output_bytes,
            "pack_groups": cost.copy_groups,
            "pack_grants": cost.bank_passes,
            "register_words": cost.packed_words-cost.local_stores,
            "a_refills": cost.refills.left_refills,
            "b_refills": cost.refills.right_refills_per_team*grid.consumers,
            "descriptor_words": cost.descriptor_words,
            "descriptor_reads": cost.refills.independent_reads,
            "issues": grid.issues,
            "micro_ops": cost.micro_ops,
            "issued_macs": grid.macs,
            "useful_macs": grid.product.macs,
            "destinations": grid.product.operation.type.numel,
        }
        for key, total in expected.items():
            if Spread.collect(self.warps, key).total != total:
                raise InvalidIR(f"WGMMA per-warp {key} differs from plan")

    def describe(self):
        metrics = (
            "issues", "micro_ops", "issued_macs", "useful_macs", "reads", "bytes", "idle_lanes",
            "pack_groups", "pack_grants", "descriptor_words", "descriptor_reads", "destinations",
        )
        return {
            "scope": "launch-wide CTA warp indices, independent descriptor reads",
            "warps": [work.describe() for work in self.warps],
            "final_round": self.final_round,
            "persistent_rounds": self.persistent_rounds,
            "spread": {name: asdict(Spread.collect(self.warps, name)) for name in metrics},
        }


def balance(program: Program):
    if type(program) is not Program:
        raise InvalidIR("expected a WGMMA program")
    grid = program.grid
    slots = [_Tally() for _ in range(grid.warps)]
    for request, count in representative_groups(program):
        slots[request.warp].add(request, count)
    warps = tuple(slot.finish(program, i) for i, slot in enumerate(slots))
    rounds, tail = divmod(grid.tiles-1, grid.blocks)
    result = Balance(warps, tail+1, rounds+1)
    result.verify(program)
    return result
