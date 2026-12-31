# SPDX-License-Identifier: Apache-2.0
"""Trace tile ownership from an output point to its cooperative transfers and local reads."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Iterator, Mapping

from ..ir import InvalidIR
from ..ir.types import integer
from .block import LANES, Fragment, OutputTile
from .ir import Program
from .shared import Placement, Side


@dataclass(frozen=True, slots=True)
class Transfer:
    """One LMEM writer and the physical source scalar, absent for a zero fill."""

    side: Side
    step: int
    thread: int
    turn: int
    row: int
    column: int
    global_byte: int | None
    local_byte: int

    @property
    def masked(self) -> bool:
        return self.global_byte is None

    @property
    def warp(self) -> int:
        return self.thread // LANES

    @property
    def lane(self) -> int:
        return self.thread % LANES


@dataclass(frozen=True, slots=True)
class Store:
    """One accumulator fragment and its relative global byte locations."""

    owner: Fragment
    bias_byte: int | None
    output_byte: int | None

    @property
    def masked(self) -> bool:
        return self.output_byte is None


@dataclass(frozen=True, slots=True)
class ProductTerm:
    """Provenance of one multiply, including the authors of both operand scalars."""

    k: int
    step: int
    position: int
    slot: int
    left: Transfer
    right: Transfer


@dataclass(frozen=True, slots=True)
class Route:
    output: OutputTile
    target: Store
    physical_block: int
    round: int
    terms: tuple[ProductTerm, ...]

    @property
    def warp(self) -> int:
        return self.target.owner.thread // LANES

    @property
    def lane(self) -> int:
        return self.target.owner.thread % LANES

    def describe(self) -> dict:
        return {**asdict(self), "warp": self.warp, "lane": self.lane}


class TileRoutes:
    """Coordinate calculations for a single logical tile. Byte offsets are tensor-relative."""

    def __init__(self, program: Program, ordinal: int):
        if type(program) is not Program:
            raise InvalidIR("expected a checked matrix tile program")
        self.program = program
        self.grid = program.candidate.grid
        self.shared = program.candidate.shared
        self.product = program.product
        self.shape = program.shape
        self.output = self.grid.tile(ordinal)
        self.round, self.block = divmod(ordinal, program.candidate.geometry.grid_size)
        self._batch = self.product.batch_point(self.output.batch)

    def _placement(self, side: Side) -> Placement:
        if type(side) is not Side:
            raise InvalidIR("unknown cooperative operand")
        return self.shared.left if side == Side.LEFT else self.shared.right

    def _input(self, side: Side, start: int, row: int, column: int) -> int | None:
        if side is Side.LEFT:
            panel = self.product.left
            r = self.output.row + row
            c = start + column
        else:
            panel = self.product.right
            r = start + row
            c = self.output.column + column
        if r >= self.product.domain[panel.row].extent or c >= self.product.domain[panel.column].extent:
            return None
        return panel.access.byte_offset({**self._batch, panel.row: r, panel.column: c})

    def transfer(self, side: Side, step: int, row: int, column: int) -> Transfer:
        placement = self._placement(side)
        start = self.grid.depth.start(step)
        thread, turn = placement.pattern.owner(row, column)
        byte = self.shared.offset(side, step) + placement.layout.address(row, column)
        return Transfer(side, step, thread, turn, row, column,
                        self._input(side, start, row, column), byte)

    def transfers(self, side: Side, step: int) -> Iterator[Transfer]:
        placement = self._placement(side)
        self.grid.depth.start(step)
        for ordinal in range(placement.pattern.elements):
            yield self.transfer(side, step, *placement.pattern.position(ordinal))

    def source_of(self, local_byte: int, step: int) -> Transfer | None:
        """Invert a shared byte address, distinguishing inactive slots and alignment holes."""
        integer(local_byte, "local byte", 0, self.shared.bytes - 1)
        self.grid.depth.start(step)
        if local_byte % 4:
            raise InvalidIR("a local matrix operand occupies an aligned 32-bit word")
        for placement in (self.shared.left, self.shared.right):
            offset = local_byte - self.shared.offset(placement.side, step)
            if 0 <= offset < placement.layout.bytes:
                position = placement.layout.position(offset // 4)
                if position is not None:
                    return self.transfer(placement.side, step, *position)
        return None

    def store(self, thread: int, row_slot: int, column_slot: int) -> Store:
        owner = self.shape.fragment(thread, row_slot, column_slot)
        if owner.row >= self.output.height or owner.column >= self.output.width:
            return Store(owner, None, None)
        point = {
            **self._batch,
            "m": self.output.row + owner.row,
            "n": self.output.column + owner.column,
        }
        bias = self.product.bias
        return Store(owner, bias.byte_offset(point) if bias else None,
                     self.product.result.byte_offset(point))

    def stores(self) -> Iterator[Store]:
        for r in range(self.shape.thread_rows):
            for c in range(self.shape.thread_columns):
                for thread in range(self.shape.threads):
                    yield self.store(thread, r, c)

    def sources(self, owner: Fragment, k: int) -> ProductTerm:
        """Both LMEM reads consumed by an output fragment in a particular K iteration."""
        if (type(owner) is not Fragment
                or owner != self.shape.fragment(owner.thread, owner.row_slot, owner.column_slot)):
            raise InvalidIR("register fragment does not belong to this program")
        step, j = self.grid.depth.locate(k)
        lhs = self.transfer(Side.LEFT, step, owner.row, j)
        rhs = self.transfer(Side.RIGHT, step, j, owner.column)
        return ProductTerm(k, step, j, step % self.shared.slots, lhs, rhs)

    def describe(self, step: int) -> dict:
        box = self.grid.window(self.output.ordinal, step)
        footprint = self.product.footprint(box)
        return {
            "tile": asdict(self.output),
            "block": self.block,
            "persistent_round": self.round,
            "reduction_step": step,
            "slot": step % self.shared.slots,
            "window": box.describe(),
            "distinct_bytes": asdict(footprint),
            "relative_byte_ranges": {
                name: asdict(interval)
                for name, interval in self.product.address_envelopes(box).items()
            },
            "local_offsets": {
                side.value: self.shared.offset(side, step) for side in self.program.copy_order
            },
        }


def explain(program: Program, point: Mapping[str, int], *, start: int = 0,
            count: int | None = None, limit: int = 1024) -> Route:
    """Explain a bounded interval of the global reduction axis at one logical output."""
    integer(limit, "explanation limit", 1, 65536)
    product = program.product
    integer(start, "reduction start", 0, product.k - 1)
    if count is None:
        count = product.k - start
    integer(count, "reduction length", 1, min(product.k - start, limit))
    output, owner = program.candidate.grid.owner(point)
    tile = TileRoutes(program, output.ordinal)
    store = tile.store(owner.thread, owner.row_slot, owner.column_slot)
    if store.output_byte != product.result.byte_offset(point):
        raise InvalidIR("inverse fragment map disagrees with logical output address")
    terms = []
    for k in range(start, start + count):
        term = tile.sources(owner, k)
        for src, panel in ((term.left, product.left), (term.right, product.right)):
            if src.global_byte != panel.access.byte_offset({**point, "k": k}):
                raise InvalidIR("cooperative panel read disagrees with logical operand")
            if tile.source_of(src.local_byte, term.step) != src:
                raise InvalidIR("cooperative write has inconsistent shared address")
        terms.append(term)
    return Route(output, store, tile.block, tile.round, tuple(terms))


@dataclass(frozen=True, slots=True)
class Owned:
    """One valid destination of a logical thread item."""

    coordinates: tuple[int, ...]
    register_row: int
    register_column: int
    output_byte: int
    bias_byte: int | None


@dataclass(frozen=True, slots=True)
class ThreadItem:
    """Map an item from a completion record back to all of its unmasked stores."""

    ordinal: int
    thread: int
    warp: int
    lane: int
    tile: int
    block: int
    round: int
    grid_thread: int
    destinations: tuple[Owned, ...]

    @classmethod
    def decode(cls, program: Program, ordinal: int) -> ThreadItem:
        shape = program.shape
        grid = program.candidate.grid
        integer(ordinal, "cooperative item", 0, grid.thread_items - 1)
        index, thread = divmod(ordinal, shape.threads)
        routes = TileRoutes(program, index)
        batch = program.product.batch_point(routes.output.batch)
        stores = []
        for row in range(shape.thread_rows):
            for col in range(shape.thread_columns):
                store = routes.store(thread, row, col)
                if store.masked:
                    continue
                m = routes.output.row + store.owner.row
                n = routes.output.column + store.owner.column
                coords = (*batch.values(), m, n)
                stores.append(Owned(coords, row, col, store.output_byte, store.bias_byte))
        physical = routes.block * shape.threads + thread
        return cls(ordinal, thread, thread // LANES, thread % LANES, index, routes.block,
                   routes.round, physical, tuple(stores))

    def describe(self) -> dict:
        return asdict(self)


def thread_items(program: Program, grid_thread: int) -> Iterator[ThreadItem]:
    """All items attributed to one completion record, including entirely masked tails."""
    threads = program.candidate.geometry.grid_size * program.shape.threads
    integer(grid_thread, "linear grid thread", 0, threads - 1)
    for ordinal in range(grid_thread, program.candidate.grid.thread_items, threads):
        yield ThreadItem.decode(program, ordinal)
