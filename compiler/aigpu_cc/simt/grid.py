# SPDX-License-Identifier: Apache-2.0
"""Mappings between persistent blocks, whole-warp matrix tiles and lane fragments."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Iterator, Mapping

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.fragments import Fragment, Piece, verify_collective
from ..rv64x.matrix import LANES, WORDS, MatrixType, Role
from ..tile.block import Split, Traversal
from ..tile.contraction import Contraction


@dataclass(frozen=True, slots=True)
class Rectangle:
    """A CTA of whole 8×8 output warps."""

    rows: int
    columns: int

    def __post_init__(self):
        integer(self.rows, "warp rows", 1, 8)
        integer(self.columns, "warp columns", 1, 8)
        integer(self.warps, "CTA warp count", 1, 8)

    @property
    def warps(self) -> int:
        return self.rows * self.columns

    @property
    def threads(self) -> int:
        return LANES * self.warps

    @property
    def height(self) -> int:
        return self.rows * 8

    @property
    def width(self) -> int:
        return self.columns * 8

    def coordinates(self, warp: int) -> tuple[int, int]:
        return divmod(integer(warp, "CTA warp", 0, self.warps - 1), self.columns)

    def index(self, row: int, column: int) -> int:
        integer(row, "warp row", 0, self.rows - 1)
        integer(column, "warp column", 0, self.columns - 1)
        return row * self.columns + column

    @classmethod
    def alternatives(cls, block: int) -> tuple[Rectangle, ...]:
        integer(block, "CTA width", LANES, 64)
        if block % LANES:
            raise InvalidIR("WMMA requires full warps")
        warps = block // LANES
        return tuple(cls(rows, warps // rows) for rows in range(1, warps + 1) if warps % rows == 0)


@dataclass(frozen=True, slots=True)
class Window:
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
class Destination:
    piece: Piece
    coordinates: tuple[int, ...]
    output_byte: int
    bias_byte: int | None


@dataclass(frozen=True, slots=True)
class Task:
    item: int
    tile: int
    warp: int
    lane: int
    thread: int
    grid_thread: int
    block: int
    round: int
    consumer: bool
    destinations: tuple[Destination, ...]

    def describe(self) -> dict:
        return asdict(self)


class WarpGrid:
    """Geometry shared by dense and two-of-four 8×8 warp programs."""

    __slots__ = ()

    @property
    def plane(self) -> int:
        return self.rows.count * self.columns.count

    @property
    def tiles(self) -> int:
        return self.plane * self.product.batches

    @property
    def blocks(self) -> int:
        return min(self.max_blocks, self.tiles)

    @property
    def warps(self) -> int:
        return self.rectangle.warps + self.producers

    @property
    def block_size(self) -> int:
        return self.warps * LANES

    @property
    def items(self) -> int:
        return self.tiles * self.block_size

    @property
    def threads(self) -> int:
        return self.blocks * self.block_size

    @property
    def matrix_ops(self) -> int:
        return self.tiles * self.rectangle.warps * self.depth.count

    @property
    def issued_macs(self) -> int:
        return self.matrix_ops * 64 * self.kind.depth

    @property
    def active_warps(self) -> int:
        m = (self.product.m + 7) // 8
        n = (self.product.n + 7) // 8
        return m * n * self.product.batches

    def window(self, ordinal: int) -> Window:
        integer(ordinal, "WMMA tile number", 0, self.tiles - 1)
        batch, digit = divmod(ordinal, self.plane)
        row, column = self.traversal.tile(digit, self.rows.count, self.columns.count)
        return Window(ordinal, batch, self.rows.start(row), self.columns.start(column),
                      self.rows.valid(row), self.columns.valid(column))

    def warp(self, ordinal: int, warp: int) -> Window:
        window = self.window(ordinal)
        y, x = self.rectangle.coordinates(warp)
        return Window(ordinal, window.batch, window.row + 8 * y, window.column + 8 * x,
                      max(0, min(8, window.height - 8 * y)),
                      max(0, min(8, window.width - 8 * x)))

    def persistent(self, block: int) -> Iterator[Window]:
        integer(block, "WMMA block", 0, self.blocks - 1)
        for ordinal in range(block, self.tiles, self.blocks):
            yield self.window(ordinal)


@dataclass(frozen=True, slots=True)
class Grid(WarpGrid):
    product: Contraction
    rectangle: Rectangle
    traversal: Traversal
    max_blocks: int
    producers: int = 0
    kind: MatrixType = field(init=False)
    rows: Split = field(init=False)
    columns: Split = field(init=False)
    depth: Split = field(init=False)

    def __post_init__(self):
        if type(self.product) is not Contraction or type(self.rectangle) is not Rectangle:
            raise InvalidIR("expected a matrix contraction and CTA rectangle")
        if type(self.traversal) is not Traversal:
            raise InvalidIR("expected a CTA traversal")
        integer(self.max_blocks, "WMMA grid bound", 1, 1024)
        integer(self.producers, "dedicated producer warps", 0, 8 - self.rectangle.warps)
        kind = MatrixType.from_dtype(self.product.operand_dtype)
        if kind.accumulator != self.product.accumulator:
            raise InvalidIR("unsupported WMMA accumulator format")
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "rows", Split(self.product.m, self.rectangle.height))
        object.__setattr__(self, "columns", Split(self.product.n, self.rectangle.width))
        object.__setattr__(self, "depth", Split(self.product.k, kind.depth))

    def task(self, item: int) -> Task:
        integer(item, "WMMA item", 0, self.items - 1)
        ordinal, thread = divmod(item, self.block_size)
        turn, block = divmod(ordinal, self.blocks)
        warp, lane = divmod(thread, LANES)
        if warp >= self.rectangle.warps:
            return Task(item, ordinal, warp, lane, thread, item % self.threads, block,
                        turn, False, ())
        window = self.warp(ordinal, warp)
        batch = self.product.batch_point(window.batch)
        acc = Fragment(self.kind, Role.C)
        destinations = []
        for logical in range(WORDS):
            piece = acc.piece(lane, logical)
            if piece.row >= window.height or piece.column >= window.width:
                continue
            m = window.row + piece.row
            n = window.column + piece.column
            point = {**batch, "m": m, "n": n}
            bias = self.product.bias
            destinations.append(Destination(piece, (*batch.values(), m, n),
                                            self.product.result.byte_offset(point),
                                            bias.byte_offset(point) if bias else None))
        return Task(item, ordinal, warp, lane, thread, item % self.threads, block,
                    turn, True, tuple(destinations))

    def owner(self, point: Mapping[str, int]) -> tuple[Task, Destination]:
        """Invert the output address through the traversal and fixed WMMA lane assignment."""
        domain = self.product.domain
        domain.project(domain.variables[:-1]).validate(point)
        batch = self.product.batch_number(point)
        row, y = self.rows.locate(point["m"])
        col, x = self.columns.locate(point["n"])
        tile = self.traversal.ordinal(row, col, self.rows.count, self.columns.count)
        ordinal = batch * self.plane + tile
        warp = self.rectangle.index(y // 8, x // 8)
        piece = Fragment(self.kind, Role.C).locate(y % 8, x % 8)
        task = self.task(ordinal * self.block_size + warp * 8 + piece.lane)
        for dest in task.destinations:
            if dest.piece == piece:
                if dest.output_byte != self.product.result.byte_offset(point):
                    raise InvalidIR("WMMA output address disagreement")
                return task, dest
        raise InvalidIR("mapped output has no WMMA accumulator owner")

    def verify(self):
        verify_collective(self.kind)
        external = self.rectangle.threads * WORDS
        if external != self.rectangle.height * self.rectangle.width:
            raise InvalidIR("warp configuration does not fill the CTA output")
        if self.issued_macs < self.product.macs:
            raise InvalidIR("insufficient WMMA operations")
        for batch in {0, self.product.batches - 1}:
            for m in {0, self.product.m - 1}:
                for n in {0, self.product.n - 1}:
                    point = {**self.product.batch_point(batch), "m": m, "n": n}
                    task, destination = self.owner(point)
                    if destination.coordinates != tuple(point.values()):
                        raise InvalidIR("inconsistent WMMA output coordinates")
                    if task.grid_thread != task.block * self.block_size + task.thread:
                        raise InvalidIR("persistent CTA ownership mismatch")

    def describe(self) -> dict:
        return {
            "warp_shape": asdict(self.rectangle),
            "tile": [self.rectangle.height, self.rectangle.width, self.kind.depth],
            "steps": self.depth.count,
            "order": asdict(self.traversal),
            "logical_ctas": self.tiles,
            "blocks": self.blocks,
            "threads_per_block": self.block_size,
            "producer_warps": self.producers,
            "items": self.items,
            "warps_with_outputs": self.active_warps,
            "empty_warps": self.tiles * self.rectangle.warps - self.active_warps,
            "warp_matrix_instructions": self.matrix_ops,
            "issued_macs": self.issued_macs,
            "logical_macs": self.product.macs,
        }
