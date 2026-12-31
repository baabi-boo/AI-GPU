# SPDX-License-Identifier: Apache-2.0
"""Lane, word and packed scalar mapping for eight-lane dense WMMA fragments."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import lru_cache
from typing import Iterator

from ..ir import DType, InvalidIR, Tensor, TensorType
from ..ir.types import integer
from .matrix import LANES, WORD_BYTES, WORDS, MatrixType, Role, micro_operations


@dataclass(frozen=True, slots=True)
class Piece:
    """A scalar held in a packed fragment word."""

    lane: int
    logical: int
    physical: int
    slot: int
    row: int
    column: int


@dataclass(frozen=True, slots=True)
class Fragment:
    kind: MatrixType
    role: Role

    def __post_init__(self):
        if type(self.kind) is not MatrixType or type(self.role) is not Role:
            raise InvalidIR("expected a valid fragment format and role")

    @property
    def dtype(self) -> DType:
        return self.kind.accumulator if self.role is Role.C else self.kind.input

    @property
    def packing(self) -> int:
        return WORD_BYTES // self.dtype.bytes

    @property
    def shape(self) -> tuple[int, int]:
        if self.role is Role.A:
            return (8, self.kind.depth)
        if self.role is Role.B:
            return (self.kind.depth, 8)
        return (8, 8)

    @property
    def spec(self) -> TensorType:
        return TensorType(self.shape, self.dtype)

    @property
    def operand_mask(self) -> int:
        return (1 << self.dtype.bits) - 1

    def piece(self, lane: int, logical: int, slot: int = 0) -> Piece:
        integer(lane, "fragment lane", 0, LANES - 1)
        integer(slot, "packed scalar position", 0, self.packing - 1)
        physical = self.role.physical(logical)
        outer, inner = divmod(lane, 2)
        if self.role is Role.A:
            row = outer + (logical // 4) * 4
            col = (inner + (logical % 4) * 2) * self.packing + slot
        elif self.role is Role.B:
            row = (inner + (logical // 2) * 2) * self.packing + slot
            col = outer + (logical % 2) * 4
        else:
            row = outer + (logical // 4) * 4
            col = inner + (logical % 4) * 2
        return Piece(lane, logical, physical, slot, row, col)

    def locate(self, row: int, column: int) -> Piece:
        height, width = self.shape
        integer(row, "fragment row", 0, height - 1)
        integer(column, "fragment column", 0, width - 1)
        if self.role is Role.A:
            block, low = divmod(row, 4)
            index, slot = divmod(column, self.packing)
            lane = low * 2 + index % 2
            logical = block * 4 + index // 2
        elif self.role is Role.B:
            block, low = divmod(column, 4)
            index, slot = divmod(row, self.packing)
            lane = low * 2 + index % 2
            logical = (index // 2) * 2 + block
        else:
            lane = (row % 4) * 2 + column % 2
            logical = (row // 4) * 4 + column // 2
            slot = 0
        return Piece(lane, logical, self.role.physical(logical), slot, row, column)

    def word(self, lane: int, logical: int) -> tuple[Piece, ...]:
        return tuple(self.piece(lane, logical, slot) for slot in range(self.packing))

    def pieces(self) -> Iterator[Piece]:
        for lane in range(LANES):
            for logical in range(WORDS):
                yield from self.word(lane, logical)

    def pack(self, values: tuple[int, ...]) -> int:
        """Compose a register from little-endian raw scalar codes."""
        if type(values) is not tuple or len(values) != self.packing:
            raise InvalidIR(f"expected {self.packing} packed scalars")
        bits = self.dtype.bits
        result = 0
        for slot, code in enumerate(values):
            result |= integer(code, "raw scalar", 0, self.operand_mask) << (slot * bits)
        return result

    def unpack(self, bits: int) -> tuple[int, ...]:
        integer(bits, "packed word", 0, 0xFFFF_FFFF)
        return tuple((bits >> (slot * self.dtype.bits)) & self.operand_mask
                     for slot in range(self.packing))

    def verify(self):
        self.role.verify()
        if self.spec.nbytes != LANES * WORDS * WORD_BYTES:
            raise InvalidIR("fragment storage differs from the warp register count")
        for piece in self.pieces():
            if self.locate(piece.row, piece.column) != piece:
                raise InvalidIR("WMMA input distribution is not invertible")

    def describe(self, *, detailed: bool = False) -> dict:
        result = {
            **self.role.describe(),
            "dtype": self.dtype.value,
            "shape": self.shape,
            "scalars_per_word": self.packing,
            "bytes": self.spec.nbytes,
        }
        if detailed:
            result["pieces"] = [asdict(x) for x in self.pieces()]
        return result


@dataclass(frozen=True, slots=True)
class RegisterImage:
    """Eight physical FPR words per lane, sorted by lane then physical FPR."""

    fragment: Fragment
    data: bytes

    def __post_init__(self):
        if type(self.fragment) is not Fragment or type(self.data) is not bytes:
            raise InvalidIR("invalid packed fragment")
        if len(self.data) != self.fragment.spec.nbytes:
            raise InvalidIR("fragment payload size mismatch")

    @classmethod
    def from_tensor(cls, fragment: Fragment, value: Tensor) -> RegisterImage:
        if (type(value) is not Tensor or value.type.shape != fragment.shape
                or value.type.dtype != fragment.dtype):
            raise InvalidIR(f"expected a {fragment.spec} fragment operand")
        width = fragment.dtype.bytes
        raw = bytearray(fragment.spec.nbytes)
        for piece in fragment.pieces():
            start = value.type.byte_offset((piece.row, piece.column))
            register = piece.physical - fragment.role.first_register
            pos = (piece.lane * WORDS + register) * WORD_BYTES + piece.slot * width
            raw[pos:pos + width] = value.data[start:start + width]
        return cls(fragment, bytes(raw))

    def read(self, lane: int, physical: int) -> int:
        integer(lane, "register lane", 0, LANES - 1)
        index = physical - self.fragment.role.first_register
        integer(index, "physical register offset", 0, WORDS - 1)
        start = (lane * WORDS + index) * WORD_BYTES
        return int.from_bytes(self.data[start:start + WORD_BYTES], "little")

    def tensor(self) -> Tensor:
        spec = self.fragment.spec
        raw = bytearray(spec.nbytes)
        width = spec.dtype.bytes
        for piece in self.fragment.pieces():
            word = self.read(piece.lane, piece.physical)
            scalar = self.fragment.unpack(word)[piece.slot]
            byte = spec.byte_offset((piece.row, piece.column))
            raw[byte:byte + width] = scalar.to_bytes(width, "little")
        return Tensor(spec, bytes(raw))

    def physical_words(self, lane: int) -> dict[int, int]:
        return {number: self.read(lane, number) for number in self.fragment.role.registers}


@lru_cache(maxsize=4)
def verify_collective(kind: MatrixType):
    """Cross-check packed operand broadcasts and every multiply against the dense signature."""
    a = Fragment(kind, Role.A)
    b = Fragment(kind, Role.B)
    c = Fragment(kind, Role.C)
    for fragment in (a, b, c):
        fragment.verify()
    registers = {r for role in Role for r in role.registers}
    if len(registers) != WORDS * len(Role):
        raise InvalidIR("WMMA operand registers overlap")
    products = set()
    for op in micro_operations():
        for lane in range(LANES):
            row, col = op.destination(lane)
            target = c.locate(row, col)
            if target.lane != lane or target.physical != op.c_register:
                raise InvalidIR("accumulator routing differs from register mapping")
            for word in range(2):
                for slot in range(kind.packing):
                    k = (op.k * 2 + word) * kind.packing + slot
                    left = a.locate(row, k)
                    right = b.locate(k, col)
                    if (left.lane, left.physical) != op.source_a(lane, word):
                        raise InvalidIR("left input comes from the wrong lane or register")
                    if (right.lane, right.physical) != op.source_b(lane, word):
                        raise InvalidIR("right input comes from the wrong lane or register")
                    if left.slot != slot or right.slot != slot:
                        raise InvalidIR("packed scalar ordering mismatch")
                    products.add((row, col, k))
    if len(products) != 64 * kind.depth:
        raise InvalidIR("WMMA expansion misses products")
