# SPDX-License-Identifier: Apache-2.0
"""Persistent row teams sharing the same descriptor B and independent register banks."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Mapping

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import LANES
from ..simt.grid import Window
from ..tile.block import WARPS, Split, Traversal
from ..tile.contraction import Contraction
from .instruction import ROWS, Instruction


@dataclass(frozen=True, slots=True)
class Owner:
    tile: int
    block: int
    warp: int
    lane: int
    register: int
    coordinates: tuple[int, ...]
    offset: int
    bias: int | None

    @property
    def thread(self):
        return self.warp*LANES + self.lane

    def describe(self):
        return {**asdict(self), "thread": self.thread}


@dataclass(frozen=True, slots=True)
class Task:
    item: int
    tile: int
    warp: int
    lane: int
    block: int
    round: int
    grid_thread: int
    consumer: bool
    destinations: tuple[Owner, ...]

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Grid:
    product: Contraction
    instruction: Instruction
    consumers: int
    producers: int
    traversal: Traversal
    max_blocks: int
    rows: Split = field(init=False)
    columns: Split = field(init=False)
    depth: Split = field(init=False)

    def __post_init__(self):
        if type(self.product) is not Contraction or type(self.instruction) is not Instruction:
            raise InvalidIR("expected a dense WGMMA contraction")
        if type(self.traversal) is not Traversal:
            raise InvalidIR("expected a WGMMA block traversal")
        integer(self.consumers, "WGMMA consumers", 1, WARPS)
        integer(self.producers, "WGMMA producers", 0, WARPS-self.consumers)
        integer(self.max_blocks, "WGMMA block budget", 1, 1024)
        if self.kind.input != self.product.operand_dtype or self.kind.accumulator != self.product.accumulator:
            raise InvalidIR("WGMMA instruction and product types disagree")
        object.__setattr__(self, "rows", Split(self.product.m, self.height))
        object.__setattr__(self, "columns", Split(self.product.n, self.width))
        object.__setattr__(self, "depth", Split(self.product.k, self.instruction.depth))

    @property
    def kind(self):
        return self.instruction.kind

    @property
    def warps(self):
        return self.consumers + self.producers

    @property
    def height(self):
        return ROWS*self.consumers

    @property
    def width(self):
        return self.instruction.accumulators

    @property
    def block_size(self):
        return LANES*self.warps

    @property
    def plane(self):
        return self.rows.count*self.columns.count

    @property
    def tiles(self):
        return self.plane*self.product.batches

    @property
    def blocks(self):
        return min(self.tiles, self.max_blocks)

    @property
    def items(self):
        return self.block_size*self.tiles

    @property
    def steps(self):
        return self.tiles*self.depth.count

    @property
    def issues(self):
        return self.steps*self.consumers

    @property
    def macs(self):
        return self.issues * ROWS * self.width * self.instruction.depth

    def window(self, tile: int):
        batch, ordinal = divmod(integer(tile, "WGMMA tile", 0, self.tiles-1), self.plane)
        row, col = self.traversal.tile(ordinal, self.rows.count, self.columns.count)
        return Window(tile, batch, self.rows.start(row), self.columns.start(col),
                      self.rows.valid(row), self.columns.valid(col))

    def stripe(self, tile: int, warp: int):
        area = self.window(tile)
        start = integer(warp, "WGMMA consumer", 0, self.consumers-1)*ROWS
        return Window(tile, area.batch, area.row+start, area.column,
                      min(ROWS, max(0, area.height-start)), area.width)

    def work(self, block: int):
        return range(integer(block, "WGMMA block", 0, self.blocks-1), self.tiles, self.blocks)

    def _destination(self, tile: int, warp: int, lane: int, register: int, batch, m: int, n: int):
        point = {**batch, "m": m, "n": n}
        result = self.product.result.byte_offset(point)
        bias = self.product.bias.byte_offset(point) if self.product.bias else None
        return Owner(tile, tile % self.blocks, warp, lane, register, (*batch.values(), m, n), result, bias)

    def destinations(self, tile: int, warp: int, lane: int):
        stripe = self.stripe(tile, warp)
        batch = self.product.batch_point(stripe.batch)
        for register in range(self.width):
            i, j = self.instruction.result_position(lane, register)
            if i < stripe.height and j < stripe.width:
                yield self._destination(tile, warp, lane, register, batch, stripe.row+i, stripe.column+j)

    def task(self, item: int):
        tile, thread = divmod(integer(item, "WGMMA work item", 0, self.items-1), self.block_size)
        warp, lane = divmod(thread, LANES)
        iteration, block = divmod(tile, self.blocks)
        consume = warp < self.consumers
        destinations = tuple(self.destinations(tile, warp, lane)) if consume else ()
        return Task(item, tile, warp, lane, block, iteration,
                    block*self.block_size + thread, consume, destinations)

    def owner(self, point: Mapping[str, int]):
        p = self.product
        p.domain.project(p.domain.variables[:-1]).validate(point)
        batch = p.batch_number(point)
        row, offset = self.rows.locate(point["m"])
        column, j = self.columns.locate(point["n"])
        ordinal = self.traversal.ordinal(row, column, self.rows.count, self.columns.count)
        tile = batch*self.plane + ordinal
        warp, i = divmod(offset, ROWS)
        lane, register = self.instruction.result_register(i, j)
        owner = self._destination(tile, warp, lane, register, p.batch_point(batch), point["m"], point["n"])
        if owner not in self.destinations(tile, warp, lane):
            raise InvalidIR("failed to invert WGMMA register ownership")
        return owner

    def verify(self):
        if self.macs < self.product.macs:
            raise InvalidIR("WGMMA schedule lacks output coverage")
        for row in range(ROWS):
            for column in range(self.width):
                lane, reg = self.instruction.result_register(row, column)
                if self.instruction.result_position(lane, reg) != (row, column):
                    raise InvalidIR("WGMMA register mapping is not bijective")
        for batch in {0, self.product.batches-1}:
            for m in {0, self.product.m-1}:
                for n in {0, self.product.n-1}:
                    point = {**self.product.batch_point(batch), "m": m, "n": n}
                    owner = self.owner(point)
                    task = self.task(owner.tile*self.block_size + owner.thread)
                    if owner not in task.destinations or owner.block != task.block:
                        raise InvalidIR("WGMMA grid issued inconsistent work")

    def describe(self):
        return {
            "traversal": asdict(self.traversal),
            "tile_shape": [self.height, self.width, self.instruction.depth],
            "blocks": self.blocks,
            "block_size": self.block_size,
            "items": self.items,
            "tiles": self.tiles,
            "consumers": self.consumers,
            "producers": self.producers,
            "steps_per_tile": self.depth.count,
            "wgmma_issues": self.issues,
            "macs": self.macs,
            "masked_macs": self.macs-self.product.macs,
        }
