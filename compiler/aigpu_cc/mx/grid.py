# SPDX-License-Identifier: Apache-2.0
"""Persistent CTA tile traversal and warp, lane and FP32 accumulator ownership."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Iterator

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.fragments import Fragment
from ..rv64x.matrix import LANES, WORDS, MatrixType, Role
from ..simt.grid import Rectangle, Window
from ..tile.block import Split, Traversal, ceil_div
from .problem import Problem, expand_batch, ordinal


# Only the destination element kind matters to this common 8x8 FP32 fragment.
RESULT = Fragment(MatrixType.FP16, Role.C)


@dataclass(frozen=True, slots=True)
class Owner:
    coordinates: tuple[int, ...]
    tile: int
    block: int
    iteration: int
    warp: int
    lane: int
    logical: int
    physical: int
    output_byte: int

    @property
    def worker(self):
        return self.warp * LANES + self.lane

    def describe(self):
        return {**asdict(self), "worker": self.worker}


@dataclass(frozen=True, slots=True)
class Grid:
    product: Problem
    rectangle: Rectangle
    traversal: Traversal
    max_blocks: int
    producers: int = 0
    rows: Split = field(init=False)
    columns: Split = field(init=False)
    depth: Split = field(init=False)

    def __post_init__(self):
        if (type(self.product) is not Problem or type(self.traversal) is not Traversal
                or type(self.rectangle) is not Rectangle):
            raise InvalidIR("expected an MX problem, traversal and rectangle")
        integer(self.max_blocks, "MX blocks", 1, 1024)
        integer(self.producers, "MX producer count", 0, 8-self.rectangle.warps)
        object.__setattr__(self, "rows", Split(self.product.m, self.rectangle.height))
        object.__setattr__(self, "columns", Split(self.product.n, self.rectangle.width))
        object.__setattr__(self, "depth", Split(self.product.k, self.product.instruction.depth))

    @property
    def plane(self):
        return self.rows.count * self.columns.count

    @property
    def tiles(self):
        return self.product.batches * self.plane

    @property
    def blocks(self):
        return min(self.max_blocks, self.tiles)

    @property
    def warps(self):
        return self.rectangle.warps + self.producers

    @property
    def block_size(self):
        return self.warps * LANES

    @property
    def items(self):
        return self.tiles * self.block_size

    @property
    def issued(self):
        return self.tiles * self.rectangle.warps * self.depth.count

    @property
    def products(self):
        return self.issued * 64 * self.depth.tile

    @property
    def padded_warps(self):
        active = ceil_div(self.product.m, 8) * ceil_div(self.product.n, 8)
        return (self.rectangle.warps*self.plane - active)*self.product.batches

    def work(self, block: int) -> range:
        return range(integer(block, "persistent block", 0, self.blocks-1), self.tiles, self.blocks)

    def window(self, tile: int) -> Window:
        batch, index = divmod(integer(tile, "MX tile", 0, self.tiles-1), self.plane)
        row, column = self.traversal.tile(index, self.rows.count, self.columns.count)
        return Window(tile, batch, self.rows.start(row), self.columns.start(column),
                      self.rows.valid(row), self.columns.valid(column))

    def warp(self, tile: int, warp: int) -> Window:
        base = self.window(tile)
        i, j = self.rectangle.coordinates(warp)
        rows = max(0, min(8, base.height - i*8))
        cols = max(0, min(8, base.width - j*8))
        return Window(tile, base.batch, base.row + i*8, base.column + j*8, rows, cols)

    def owner(self, coordinates: tuple[int, ...]) -> Owner:
        if type(coordinates) is not tuple or len(coordinates) != len(self.product.batch)+2:
            raise InvalidIR("expected a complete MX output index")
        batch = ordinal(coordinates[:-2], self.product.batch)
        outer_m, inner_m = self.rows.locate(coordinates[-2])
        outer_n, inner_n = self.columns.locate(coordinates[-1])
        digit = self.traversal.ordinal(outer_m, outer_n, self.rows.count, self.columns.count)
        tile = batch*self.plane + digit
        warp = self.rectangle.index(inner_m//8, inner_n//8)
        value = RESULT.locate(inner_m%8, inner_n%8)
        offset = self.product.operation.type.byte_offset(coordinates)
        return Owner(coordinates, tile, tile%self.blocks, tile//self.blocks, warp,
                     value.lane, value.logical, value.physical, offset)

    def destinations(self, tile: int, worker: int) -> Iterator[Owner]:
        """Invert all unmasked writes from one worker, including dedicated pack warps."""
        warp, lane = divmod(integer(worker, "MX worker", 0, self.block_size-1), LANES)
        if warp >= self.rectangle.warps:
            integer(tile, "MX tile", 0, self.tiles-1)
            return
        area = self.warp(tile, warp)
        batch = expand_batch(area.batch, self.product.batch)
        for logical in range(WORDS):
            piece = RESULT.piece(lane, logical)
            if piece.row >= area.height or piece.column >= area.width:
                continue
            index = (*batch, area.row + piece.row, area.column + piece.column)
            owner = self.owner(index)
            if owner.tile != tile or owner.worker != worker or owner.logical != logical:
                raise InvalidIR("MX accumulator write does not match its logical owner")
            yield owner

    def describe(self):
        return {
            "consumer_warps": asdict(self.rectangle),
            "producer_warps": self.producers,
            "traversal": asdict(self.traversal),
            "grid": self.blocks,
            "threads_per_block": self.block_size,
            "tiles": self.tiles,
            "row_tiles": self.rows.count,
            "column_tiles": self.columns.count,
            "depth_tiles": self.depth.count,
            "tail": [self.rows.final, self.columns.final, self.depth.final],
            "fully_masked_warps": self.padded_warps,
            "warp_matrix_instructions": self.issued,
            "issued_products": self.products,
            "masked_products": self.products - self.product.products,
            "completion_items": self.items,
        }
