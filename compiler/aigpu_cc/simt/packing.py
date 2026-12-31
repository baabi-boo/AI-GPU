# SPDX-License-Identifier: Apache-2.0
"""Packed global reads for direct and cooperative warp-matrix operands."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Iterator

from ..ir import InvalidIR, Tensor
from ..ir.types import integer
from ..rv64x.fragments import Fragment
from ..rv64x.matrix import LANES, WORD_BYTES, WORDS, Role
from ..tile.contraction import Panel
from .grid import Grid


class Fetch(str, Enum):
    """Recover the packed register bits without converting scalar values."""

    WORD = "aligned_word"
    GATHER = "scalar_gather"


@dataclass(frozen=True, slots=True)
class Position:
    """A packed K group on one logical M row or N column in a CTA tile."""

    line: int
    group: int


@dataclass(frozen=True, slots=True)
class Read:
    """Source addresses for one packed word, relative to the selected operand base."""

    position: Position
    line: int
    k: int
    offsets: tuple[int | None, ...]
    fetch: Fetch

    @property
    def live(self) -> int:
        return sum(offset is not None for offset in self.offsets)

    @property
    def requests(self) -> int:
        return int(bool(self.live)) if self.fetch is Fetch.WORD else self.live

    @property
    def bytes(self) -> int:
        return self.live * (WORD_BYTES // len(self.offsets))

    def word(self, raw: bytes) -> int:
        if type(raw) is not bytes:
            raise InvalidIR("expected a raw operand array")
        width = WORD_BYTES // len(self.offsets)
        if self.fetch is Fetch.WORD:
            first = self.offsets[0]
            if first is None:
                return 0
            if first + WORD_BYTES > len(raw):
                raise InvalidIR("packed word exceeds the operand buffer")
            return int.from_bytes(raw[first:first + WORD_BYTES], "little")
        value = 0
        for i, offset in enumerate(self.offsets):
            if offset is not None:
                if offset + width > len(raw):
                    raise InvalidIR("scalar read exceeds the operand buffer")
                scalar = int.from_bytes(raw[offset:offset + width], "little")
                value |= scalar << (i * width * 8)
        return value


class WordSource:
    """Common affine source of a 32-bit packed K word for dense matrix backends."""

    __slots__ = ()

    def select_fetch(self) -> Fetch:
        product = self.grid.product
        packing = self.grid.kind.packing
        # Storage roots and all view displacements are multiples of four.
        # A vector read must also stay on the same logical input line.
        address = self.panel.access.offset
        aligned = (
            product.k % packing == 0
            and address.constant % packing == 0
            and address.coefficient("k") == 1
            and all(stride % packing == 0 or product.domain[name].extent == 1
                    for name, stride in address.terms if name != "k")
        )
        return Fetch.WORD if aligned else Fetch.GATHER

    @property
    def source(self) -> int:
        return 0 if self.role is Role.A else 1

    @property
    def axis(self) -> str:
        return "m" if self.role is Role.A else "n"

    @property
    def extent(self) -> int:
        return self.grid.product.domain[self.axis].extent

    @property
    def blocks_reading(self) -> int:
        """Number of CTA tiles per outer coordinate at a given batch and K."""
        return self.grid.columns.count if self.role is Role.A else self.grid.rows.count

    @property
    def copies(self) -> int:
        """Number of packed input groups across CTA tiles, including inactive groups."""
        return self.grid.tiles * self.grid.depth.count * self.words

    @property
    def elements(self) -> int:
        product = self.grid.product
        return self.blocks_reading * product.batches * self.extent * product.k

    @property
    def packed_bytes(self) -> int:
        return self.elements * self.grid.kind.input.bytes

    @property
    def requests(self) -> int:
        if self.fetch is Fetch.WORD:
            return self.elements // self.grid.kind.packing
        return self.elements

    @property
    def k_stride(self) -> int:
        return self.panel.access.offset.coefficient("k")

    @property
    def line_stride(self) -> int:
        return self.panel.access.offset.coefficient(self.axis)

    @property
    def copy_across_lines(self) -> bool:
        """Copy the dimension with the smaller stride in the same request."""
        return self.line_stride < self.k_stride * self.grid.kind.packing

    def read(self, tile: int, step: int, position: Position) -> Read:
        self._check(position)
        window = self.grid.window(tile)
        product = self.grid.product
        start = window.row if self.role is Role.A else window.column
        line = start + position.line
        k = self.grid.depth.start(step) + position.group * self.grid.kind.packing
        point = {**product.batch_point(window.batch), self.axis: line}
        offsets = []
        for slot in range(self.grid.kind.packing):
            if line < self.extent and k + slot < product.k:
                address = self.panel.access.byte_offset({**point, "k": k + slot})
                offsets.append(address)
            else:
                offsets.append(None)
        if self.fetch is Fetch.WORD and offsets[0] is not None:
            width = self.grid.kind.input.bytes
            if offsets[0] % WORD_BYTES or offsets != [offsets[0] + i * width for i in range(len(offsets))]:
                raise InvalidIR("word fetch crosses a logical line or violates alignment")
        return Read(position, line, k, tuple(offsets), self.fetch)

    def extract(self, tensor: Tensor, tile: int, step: int, position: Position) -> int:
        if type(tensor) is not Tensor or tensor.type != self.grid.product.inputs[self.source]:
            raise InvalidIR(f"{self.role.value} matrix operand type mismatch")
        return self.read(tile, step, position).word(tensor.data)


@dataclass(frozen=True, slots=True)
class Binding(WordSource):
    """Packing K into a 32-bit register group for one input and one grid."""

    grid: Grid
    role: Role
    panel: Panel = field(init=False)
    fragment: Fragment = field(init=False)
    fetch: Fetch = field(init=False)

    def __post_init__(self):
        if type(self.grid) is not Grid or self.role not in (Role.A, Role.B) or type(self.role) is not Role:
            raise InvalidIR("expected a WMMA grid and matrix input role")
        product = self.grid.product
        panel = product.left if self.role is Role.A else product.right
        fragment = Fragment(self.grid.kind, self.role)
        object.__setattr__(self, "panel", panel)
        object.__setattr__(self, "fragment", fragment)
        object.__setattr__(self, "fetch", self.select_fetch())

    @property
    def lines(self) -> int:
        rect = self.grid.rectangle
        return rect.height if self.role is Role.A else rect.width

    @property
    def words(self) -> int:
        return self.lines * WORDS

    @property
    def sharing(self) -> int:
        """Warps within one CTA reusing this panel."""
        rect = self.grid.rectangle
        return rect.columns if self.role is Role.A else rect.rows

    def map_copy(self, ordinal: int) -> Position:
        integer(ordinal, "cooperative copy ordinal", 0, self.words - 1)
        if self.copy_across_lines:
            group, line = divmod(ordinal, self.lines)
        else:
            line, group = divmod(ordinal, WORDS)
        return Position(line, group)

    def copy_index(self, position: Position) -> int:
        """Invert the global traversal used to cooperatively pack one panel."""
        self._check(position)
        if self.copy_across_lines:
            return position.group * self.lines + position.line
        return position.line * WORDS + position.group

    def _check(self, position: Position):
        if type(position) is not Position:
            raise InvalidIR("expected a packed position")
        integer(position.line, "line", 0, self.lines - 1)
        integer(position.group, "packed group", 0, WORDS - 1)

    def position(self, warp: int, lane: int, logical: int) -> Position:
        y, x = self.grid.rectangle.coordinates(warp)
        first = self.fragment.piece(lane, logical)
        if self.role is Role.A:
            return Position(y * LANES + first.row, first.column // self.fragment.packing)
        return Position(x * LANES + first.column, first.row // self.fragment.packing)

    def consumers(self, position: Position) -> Iterator[tuple[int, int, int]]:
        """All (warp, lane, logical register) readers of one packed word."""
        self._check(position)
        block, line = divmod(position.line, LANES)
        k = position.group * self.fragment.packing
        if self.role is Role.A:
            piece = self.fragment.locate(line, k)
        else:
            piece = self.fragment.locate(k, line)
        for i in range(self.sharing):
            y, x = (block, i) if self.role is Role.A else (i, block)
            yield self.grid.rectangle.index(y, x), piece.lane, piece.logical

    def verify(self):
        """Check copy partition, lane lookup and multicast fanout for all CTA words."""
        for i in range(self.words):
            position = self.map_copy(i)
            if self.copy_index(position) != i:
                raise InvalidIR("cooperative pack addresses do not span the input")
            users = tuple(self.consumers(position))
            if len(users) != self.sharing:
                raise InvalidIR("unexpected operand reuse count")
            for address in users:
                if self.position(*address) != position:
                    raise InvalidIR("cooperative pack differs from register load positions")
        for tile in {0, self.grid.tiles - 1}:
            for step in {0, self.grid.depth.count - 1}:
                for index in {0, self.words - 1}:
                    self.read(tile, step, self.map_copy(index))

    def describe(self) -> dict:
        return {
            "operand": self.role.value,
            "fetch": self.fetch.value,
            "packed_shape": [self.lines, WORDS],
            "packing": self.fragment.packing,
            "copy_across_lines": self.copy_across_lines,
            "multicast": self.sharing,
            "line_stride": self.line_stride,
            "k_stride": self.k_stride,
            "copies": self.copies,
            "valid_scalars": self.elements,
            "masked_scalars": self.copies * self.fragment.packing - self.elements,
            "read_bytes": self.packed_bytes,
            "scalar_or_word_reads": self.requests,
        }
