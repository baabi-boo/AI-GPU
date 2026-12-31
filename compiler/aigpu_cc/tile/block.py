# SPDX-License-Identifier: Apache-2.0
"""Blocked loop partitioning, persistent CTA traversal and register fragment ownership."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
import math
from typing import Iterator, Mapping

from ..ir import InvalidIR
from ..ir.types import MAX_DIM, integer
from .affine import Affine, Box
from .contraction import Contraction


LANES = 8
WARPS = 8
MAX_TILE = 8192


def ceil_div(count: int, step: int) -> int:
    return (count + step - 1) // step


@dataclass(frozen=True, slots=True)
class Split:
    extent: int
    tile: int

    def __post_init__(self):
        integer(self.extent, "axis extent", 1, MAX_DIM)
        integer(self.tile, "axis tile", 1, MAX_TILE)

    @property
    def count(self) -> int:
        return ceil_div(self.extent, self.tile)

    @property
    def final(self) -> int:
        return self.extent - (self.count - 1) * self.tile

    @property
    def waste(self) -> int:
        return self.count * self.tile - self.extent

    def start(self, index: int) -> int:
        return integer(index, "outer tile", 0, self.count - 1) * self.tile

    def valid(self, index: int) -> int:
        return min(self.tile, self.extent - self.start(index))

    def locate(self, position: int) -> tuple[int, int]:
        return divmod(integer(position, "position", 0, self.extent - 1), self.tile)

    def pieces(self) -> tuple[tuple[int, int], ...]:
        """Return (axis length, multiplicity), grouping every non-tail tile."""
        if self.waste == 0:
            return ((self.tile, self.count),)
        tail = ((self.final, 1),)
        if self.count == 1:
            return tail
        return ((self.tile, self.count - 1), *tail)


@dataclass(frozen=True, slots=True)
class Fragment:
    """One output value held by a thread in the block."""

    thread: int
    row_slot: int
    column_slot: int
    row: int
    column: int


@dataclass(frozen=True, slots=True)
class Shape:
    """Warp arrangement and per-lane register tile. Warps run across columns."""

    warp_rows: int
    warp_columns: int
    thread_rows: int
    thread_columns: int
    depth: int

    def __post_init__(self):
        integer(self.warp_rows, "warp rows", 1, WARPS)
        integer(self.warp_columns, "warp columns", 1, WARPS)
        integer(self.warps, "warps per CTA", 1, WARPS)
        integer(self.thread_rows, "register rows", 1, 8)
        integer(self.thread_columns, "register columns", 1, 8)
        integer(self.registers, "accumulators per lane", 1, 16)
        integer(self.depth, "contracted tile depth", 1, 64)

    @property
    def warps(self) -> int:
        return self.warp_rows * self.warp_columns

    @property
    def threads(self) -> int:
        return self.warps * LANES

    @property
    def registers(self) -> int:
        return self.thread_rows * self.thread_columns

    @property
    def threads_x(self) -> int:
        return self.warp_columns * LANES

    @property
    def threads_y(self) -> int:
        return self.warp_rows

    @property
    def rows(self) -> int:
        return self.threads_y * self.thread_rows

    @property
    def columns(self) -> int:
        return self.threads_x * self.thread_columns

    @property
    def row_index(self) -> Affine:
        return Affine.variable("ty") + self.threads_y * Affine.variable("ri")

    @property
    def column_index(self) -> Affine:
        return Affine.variable("tx") + self.threads_x * Affine.variable("ci")

    def fragment(self, thread: int, row_slot: int, column_slot: int) -> Fragment:
        thread = integer(thread, "thread", 0, self.threads - 1)
        row_slot = integer(row_slot, "row slot", 0, self.thread_rows - 1)
        column_slot = integer(column_slot, "column slot", 0, self.thread_columns - 1)
        ty, tx = divmod(thread, self.threads_x)
        return Fragment(thread, row_slot, column_slot, ty + row_slot * self.threads_y,
                        tx + column_slot * self.threads_x)

    def owner(self, row: int, column: int) -> Fragment:
        row = integer(row, "fragment row", 0, self.rows - 1)
        column = integer(column, "fragment column", 0, self.columns - 1)
        ri, y = divmod(row, self.threads_y)
        ci, x = divmod(column, self.threads_x)
        return Fragment(y * self.threads_x + x, ri, ci, row, column)

    def verify(self):
        """Exhaustively prove the small register partition, independent of matrix size."""
        if self.threads * self.registers != self.rows * self.columns:
            raise InvalidIR("register footprint differs from output tile")
        row, column = self.row_index, self.column_index
        for thread in range(self.threads):
            ty, tx = divmod(thread, self.threads_x)
            for ri in range(self.thread_rows):
                for ci in range(self.thread_columns):
                    elem = self.fragment(thread, ri, ci)
                    if self.owner(elem.row, elem.column) != elem:
                        raise InvalidIR("thread fragment assignment is not invertible")
                    if (row.evaluate({"ty": ty, "ri": ri}) != elem.row
                            or column.evaluate({"tx": tx, "ci": ci}) != elem.column):
                        raise InvalidIR("affine expressions differ from register partition")

    def describe(self) -> dict:
        return {
            **asdict(self),
            "rows": self.rows,
            "columns": self.columns,
            "threads": self.threads,
            "row_index": self.row_index.describe(),
            "column_index": self.column_index.describe(),
        }


class Order(str, Enum):
    ROW = "row"
    COLUMN = "column"
    SNAKE = "snake"
    GROUPED = "grouped"


@dataclass(frozen=True, slots=True)
class Traversal:
    order: Order = Order.ROW
    group_rows: int = 1

    def __post_init__(self):
        try:
            object.__setattr__(self, "order", Order(self.order))
        except (TypeError, ValueError) as exc:
            raise InvalidIR("unknown tile traversal order") from exc
        integer(self.group_rows, "group size", 1, 256)
        if self.order != Order.GROUPED and self.group_rows != 1:
            raise InvalidIR("group_rows applies only to grouped traversal")

    def tile(self, ordinal: int, rows: int, columns: int) -> tuple[int, int]:
        integer(rows, "tile rows", 1, MAX_DIM)
        integer(columns, "tile columns", 1, MAX_DIM)
        integer(ordinal, "tile number", 0, rows * columns - 1)
        if self.order == Order.ROW:
            return divmod(ordinal, columns)
        if self.order == Order.COLUMN:
            column, row = divmod(ordinal, rows)
            return row, column
        if self.order == Order.SNAKE:
            row, digit = divmod(ordinal, columns)
            return row, columns - 1 - digit if row & 1 else digit
        group, digit = divmod(ordinal, columns * self.group_rows)
        base = self.group_rows * group
        span = min(self.group_rows, rows - base)
        column, inner = divmod(digit, span)
        return base + inner, column

    def ordinal(self, row: int, column: int, rows: int, columns: int) -> int:
        integer(rows, "tile rows", 1, MAX_DIM)
        integer(columns, "tile columns", 1, MAX_DIM)
        integer(row, "row tile", 0, rows - 1)
        integer(column, "column tile", 0, columns - 1)
        if self.order == Order.ROW:
            return row * columns + column
        if self.order == Order.COLUMN:
            return column * rows + row
        if self.order == Order.SNAKE:
            return row * columns + (columns - 1 - column if row & 1 else column)
        group, inner = divmod(row, self.group_rows)
        base = group * self.group_rows
        span = min(rows - base, self.group_rows)
        return base * columns + column * span + inner


@dataclass(frozen=True, slots=True)
class OutputTile:
    ordinal: int
    batch: int
    row: int
    column: int
    height: int
    width: int

    @property
    def elements(self) -> int:
        return self.height * self.width


@dataclass(frozen=True, slots=True)
class Grid:
    product: Contraction
    shape: Shape
    traversal: Traversal = Traversal()
    rows: Split = field(init=False)
    columns: Split = field(init=False)
    depth: Split = field(init=False)

    def __post_init__(self):
        if (type(self.product) is not Contraction or type(self.shape) is not Shape
                or type(self.traversal) is not Traversal):
            raise InvalidIR("expected a tiled contraction, shape and traversal")
        object.__setattr__(self, "rows", Split(self.product.m, self.shape.rows))
        object.__setattr__(self, "columns", Split(self.product.n, self.shape.columns))
        object.__setattr__(self, "depth", Split(self.product.k, self.shape.depth))

    @property
    def plane(self) -> int:
        return self.rows.count * self.columns.count

    @property
    def tiles(self) -> int:
        return self.product.batches * self.plane

    @property
    def thread_items(self) -> int:
        return self.tiles * self.shape.threads

    @property
    def padded_elements(self) -> int:
        return self.thread_items * self.shape.registers

    @property
    def padding(self) -> int:
        return self.padded_elements - self.product.operation.type.numel

    def tile(self, ordinal: int) -> OutputTile:
        integer(ordinal, "output tile ordinal", 0, self.tiles - 1)
        batch, index = divmod(ordinal, self.plane)
        row, col = self.traversal.tile(index, self.rows.count, self.columns.count)
        return OutputTile(ordinal, batch, self.rows.start(row), self.columns.start(col),
                          self.rows.valid(row), self.columns.valid(col))

    def owner(self, point: Mapping[str, int]) -> tuple[OutputTile, Fragment]:
        """Invert the full layout from logical output coordinates to CTA and lane."""
        parallel = self.product.domain.variables[:-1]
        self.product.domain.project(parallel).validate(point)
        batch = self.product.batch_number(point)
        row, r = self.rows.locate(point["m"])
        column, c = self.columns.locate(point["n"])
        index = self.traversal.ordinal(row, column, self.rows.count, self.columns.count)
        return self.tile(batch * self.plane + index), self.shape.owner(r, c)

    def persistent(self, physical_block: int, grid_size: int) -> Iterator[OutputTile]:
        integer(grid_size, "physical grid", 1, self.tiles)
        integer(physical_block, "physical block", 0, grid_size - 1)
        for ordinal in range(physical_block, self.tiles, grid_size):
            yield self.tile(ordinal)

    def window(self, ordinal: int, step: int) -> Box:
        tile = self.tile(ordinal)
        return self.product.window(tile.batch, tile.row, tile.column, self.depth.start(step),
                                   self.shape.rows, self.shape.columns, self.shape.depth)

    def verify(self):
        self.shape.verify()
        if self.thread_items * self.shape.registers != self.tiles * self.shape.rows * self.shape.columns:
            raise InvalidIR("inconsistent grid ownership")
        split_product = math.prod(sum(n * count for n, count in s.pieces())
                                  for s in (self.rows, self.columns, self.depth))
        if split_product * self.product.batches != self.product.macs:
            raise InvalidIR("blocked contraction extent mismatch")
        # Verify corner and partial groups even for large grids without walking
        # the full problem. The traversal arithmetic is mixed-radix everywhere.
        for row in {0, self.rows.count // 2, self.rows.count - 1}:
            for column in {0, self.columns.count // 2, self.columns.count - 1}:
                ordinal = self.traversal.ordinal(row, column, self.rows.count, self.columns.count)
                coords = self.traversal.tile(ordinal, self.rows.count, self.columns.count)
                if coords != (row, column):
                    raise InvalidIR("CTA tile mapping is not invertible")
                end = self.window((self.product.batches - 1) * self.plane + ordinal,
                                  self.depth.count - 1)
                self.product.address_envelopes(end)

    def describe(self) -> dict:
        return {
            "shape": self.shape.describe(),
            "traversal": asdict(self.traversal),
            "tiles": self.tiles,
            "tile_rows": self.rows.count,
            "tile_columns": self.columns.count,
            "reduction_steps": self.depth.count,
            "padded_outputs": self.padding,
            "logical_threads": self.thread_items,
        }
