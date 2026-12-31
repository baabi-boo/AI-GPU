# SPDX-License-Identifier: Apache-2.0
"""Closed-form warp and lane utilization for persistent attention CTAs."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..ir import InvalidIR
from ..tile.block import LANES, ceil_div
from .planner import Program


def _length(extent: int, start: int, stride: int):
    return max(0, ceil_div(extent-start, stride))


def _clipped(count: int, base: int, stride: int, limit: int):
    """Sum clamp(base + i*stride, 0, limit) without walking sequence positions."""
    lo = max(0, min(count, ceil_div(-base, stride)))
    hi = max(0, min(count, ceil_div(limit-base, stride)))
    arithmetic = (hi-lo)*base + (hi-lo)*(lo+hi-1)*stride//2
    return arithmetic+(count-hi)*limit


@dataclass(frozen=True, slots=True)
class Warp:
    index: int
    consumer: bool
    key_copies: int
    value_copies: int
    queries: int
    row_passes: int
    total_scores: int
    eligible_scores: int
    outputs: tuple[int, ...]
    fences: int

    @property
    def copies(self):
        return self.key_copies+self.value_copies

    @property
    def stores(self):
        return sum(self.outputs)

    def describe(self):
        return {
            **asdict(self), "copies": self.copies, "stores": self.stores,
            "structurally_masked_scores": self.total_scores-self.eligible_scores,
        }


def _warp(program: Program, index: int):
    grid = program.grid
    shape = grid.shape
    p = program.problem
    worker = program.storage.workers.warp(index)
    rows = scores = 0
    if worker.consumer:
        head, q = shape.reader(index)
        groups = grid.batches*_length(p.group, head, shape.heads)
        count = _length(p.queries, q, shape.queries)
        rows = groups*count
        lower = 0 if p.left < 0 else _clipped(count, p.align+q-p.left, shape.queries, p.keys)
        upper = count*p.keys if p.right < 0 else _clipped(
            count, p.align+q+p.right+1, shape.queries, p.keys)
        scores = (upper-lower)*groups*grid.columns.count
    passes = rows*grid.columns.count
    stores = tuple(rows*_length(p.channels, lane, LANES) for lane in range(LANES))
    return Warp(index, worker.consumer, worker.packs_a*grid.steps, worker.packs_b*grid.steps,
                rows, passes, passes*p.keys, scores, stores, program.cost.fences)


@dataclass(frozen=True, slots=True)
class Balance:
    warps: tuple[Warp, ...]
    tiles: int
    blocks: int
    value_passes: int
    register_slots: int

    @property
    def consumers(self):
        return sum(w.consumer for w in self.warps)

    @property
    def active(self):
        return sum(w.row_passes for w in self.warps)

    @property
    def score_count(self):
        return sum(w.total_scores for w in self.warps)

    @property
    def eligible(self):
        return sum(w.eligible_scores for w in self.warps)

    @property
    def stored(self):
        return sum(w.stores for w in self.warps)

    def verify(self, program):
        p = program.problem
        if self.active != program.grid.active_rows or self.stored != p.operation.type.numel:
            raise InvalidIR("attention warp domain does not partition the output")
        if self.eligible != p.active_scores*self.value_passes or self.score_count != program.grid.dot_count:
            raise InvalidIR("attention warp scores differ from the mask geometry")
        if sum(w.copies for w in self.warps)*4 != program.cost.traffic.local_write_bytes:
            raise InvalidIR("attention copy volume differs from the panel assignment")
        if any(w.eligible_scores > w.total_scores or w.eligible_scores < 0 for w in self.warps):
            raise InvalidIR("attention warp visibility exceeds its domain")

    def describe(self):
        minimum, extra = divmod(self.tiles, self.blocks)
        return {
            "tiles": self.tiles,
            "blocks": self.blocks,
            "minimum_tiles_per_block": minimum,
            "blocks_with_an_extra_tile": extra,
            "consumer_warps": self.consumers,
            "producer_warps": len(self.warps)-self.consumers,
            "reader_utilization": self.active/(self.tiles*self.consumers),
            "store_utilization": self.stored/(self.register_slots*self.active*LANES),
            "structural_visibility": self.eligible/self.score_count,
            "unique_scores": self.score_count//self.value_passes,
            "repeated_scores": self.score_count-self.score_count//self.value_passes,
            "warps": [w.describe() for w in self.warps],
        }


def balance(program: Program):
    if type(program) is not Program:
        raise InvalidIR("expected an online attention program")
    g = program.grid
    warps = tuple(_warp(program, i) for i in range(g.shape.warps))
    result = Balance(warps, g.tiles, g.blocks, g.columns.count, g.shape.registers)
    result.verify(program)
    return result
