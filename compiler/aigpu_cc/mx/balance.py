# SPDX-License-Identifier: Apache-2.0
"""Warp-level memory and arithmetic work for packed TFR schedules."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from ..ir import InvalidIR
from ..rv64x.matrix import LANES
from ..simt.balance import Spread
from ..tile.trace import Direction, Operand, Request
from .planner import Program
from .trace import Counts, representatives


@dataclass(frozen=True, slots=True)
class Work:
    """A warp's cumulative footprint in all CTAs, before cache coalescing."""

    warp: int
    consumer: bool
    global_groups: int
    fully_masked_groups: int
    active_lanes: int
    value_bytes: int
    scale_bytes: int
    validation_bytes: int
    output_elements: int
    metadata_fills: int
    data_fills: int
    metadata_loads: int
    data_loads: int
    bank_passes: int
    matrices: int
    issued_products: int
    useful_products: int

    @property
    def global_bytes(self):
        return self.value_bytes + self.scale_bytes + self.validation_bytes + 4*self.output_elements

    @property
    def local_groups(self):
        return self.metadata_fills + self.data_fills + self.metadata_loads + self.data_loads

    @property
    def replays(self):
        return self.bank_passes - self.local_groups

    @property
    def masked_lanes(self):
        return self.global_groups*LANES - self.active_lanes

    @property
    def masked_products(self):
        return self.issued_products - self.useful_products

    def describe(self):
        return {
            **asdict(self),
            "masked_lanes": self.masked_lanes,
            "masked_products": self.masked_products,
            "global_bytes": self.global_bytes,
            "local_groups": self.local_groups,
            "bank_replays": self.replays,
        }


@dataclass(slots=True)
class _Counter:
    global_groups: int = 0
    fully_masked_groups: int = 0
    active_lanes: int = 0
    value_bytes: int = 0
    scale_bytes: int = 0
    validation_bytes: int = 0
    output_elements: int = 0
    metadata_fills: int = 0
    data_fills: int = 0
    metadata_loads: int = 0
    data_loads: int = 0
    bank_passes: int = 0

    def count(self, request: Request, repetitions: int):
        metadata = request.operand in (Operand.SCALE_A, Operand.SCALE_B)
        if request.local:
            self.bank_passes += len(request.service().passes) * repetitions
            if request.direction is Direction.READ:
                if metadata:
                    self.metadata_loads += repetitions
                else:
                    self.data_loads += repetitions
            elif metadata:
                self.metadata_fills += repetitions
            else:
                self.data_fills += repetitions
            return
        self.global_groups += repetitions
        if not request.active:
            self.fully_masked_groups += repetitions
        lanes = repetitions * request.active
        self.active_lanes += lanes
        if request.direction is Direction.WRITE:
            self.output_elements += lanes
        elif metadata:
            self.scale_bytes += lanes * request.width
        elif request.operand in (Operand.VALIDATE_A, Operand.VALIDATE_B):
            self.validation_bytes += lanes * request.width
        else:
            self.value_bytes += lanes * request.width

    def finish(self, program: Program, warp: int):
        grid = program.grid
        consumer = program.storage.workers.warp(warp).consumer
        issued = grid.tiles*grid.depth.count if consumer else 0
        return Work(warp, consumer, **asdict(self), matrices=issued,
                    issued_products=issued*64*grid.depth.tile, useful_products=self.output_elements*grid.product.k)


@dataclass(frozen=True, slots=True)
class Balance:
    warps: tuple[Work, ...]
    samples: int
    rounds: int
    last_blocks: int

    def verify(self, program: Program):
        grid = program.grid
        cost = program.cost
        counts = Counts.measure(program)
        if len(self.warps) != grid.warps or (self.rounds-1)*grid.blocks+self.last_blocks != grid.tiles:
            raise InvalidIR("MX work does not cover the grid")
        for index, row in enumerate(self.warps):
            if row.warp != index or row.consumer != (index < grid.rectangle.warps):
                raise InvalidIR("MX workload has inconsistent consumer assignment")
            if row.masked_lanes < 0 or row.masked_products < 0 or row.replays < 0:
                raise InvalidIR("MX workload exceeds its issued capacity")
            if row.metadata_loads != row.matrices*2 or not row.consumer and row.data_loads:
                raise InvalidIR("MX consumers lack a complete local register image")
            worker = program.storage.workers.warp(index)
            total = grid.tiles * grid.depth.count
            if (row.metadata_fills+row.data_fills)*LANES != total*worker.packed_words:
                raise InvalidIR("MX producer assignment differs from the cooperative writes")
        expected = {
            "global_groups": counts.global_groups*grid.tiles,
            "active_lanes": cost.global_requests,
            "value_bytes": cost.left.source_value_bytes + cost.right.source_value_bytes,
            "scale_bytes": cost.left.source_scale_bytes + cost.right.source_scale_bytes,
            "validation_bytes": cost.left.validation_scale_bytes + cost.right.validation_scale_bytes,
            "global_bytes": cost.input_bytes + cost.output_bytes,
            "output_elements": cost.outputs,
            "local_groups": counts.local*grid.tiles,
            "bank_passes": cost.local_requests,
            "matrices": grid.issued,
            "issued_products": grid.products,
            "useful_products": grid.product.products,
        }
        for name, requirement in expected.items():
            actual = sum(getattr(row, name) for row in self.warps)
            if actual != requirement:
                raise InvalidIR(f"MX aggregate {name} differs from planned counts")

    def describe(self):
        names = [field.name for field in fields(_Counter)]
        names.extend(("global_bytes", "local_groups", "masked_lanes", "replays", "useful_products"))
        return {
            "scope": "weighted counts by physical CTA warp across the full launch",
            "representative_requests": self.samples,
            "persistent_rounds": self.rounds,
            "blocks_in_final_round": self.last_blocks,
            "work": [row.describe() for row in self.warps],
            "distribution": {name: asdict(Spread.collect(self.warps, name)) for name in names},
        }


def balance(program: Program):
    """Compute launch-wide work from at most eight combinations of tail masks."""
    if type(program) is not Program:
        raise InvalidIR("expected a checked MX matrix program")
    counters = [_Counter() for _ in range(program.grid.warps)]
    samples = 0
    for request, multiplicity in representatives(program):
        counters[request.warp].count(request, multiplicity)
        samples += 1
    work = tuple(counter.finish(program, index) for index, counter in enumerate(counters))
    rounds, last = divmod(program.grid.tiles-1, program.grid.blocks)
    result = Balance(work, samples, rounds+1, last+1)
    result.verify(program)
    return result
