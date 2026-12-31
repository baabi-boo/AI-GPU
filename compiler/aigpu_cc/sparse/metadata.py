# SPDX-License-Identifier: Apache-2.0
"""Convert logical two-of-four masks to the four banks of a warp selector packet."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ..ir import ArithmeticFault, InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import MatrixType
from .geometry import positions


@dataclass(frozen=True, slots=True)
class Location:
    """One selected candidate in the dense stream packed into a metadata bit."""

    row: int
    candidate: int
    lane: int
    bit: int

    @property
    def bank(self):
        return self.lane % 4

    @property
    def column(self):
        return self.lane // 4

    @property
    def group(self):
        return self.candidate // 4

    @property
    def mask_bit(self):
        return self.candidate % 4

    @property
    def packet_byte(self):
        return self.lane*4 + self.bit//8


def locate(kind: MatrixType, row: int, candidate: int) -> Location:
    if type(kind) is not MatrixType:
        raise InvalidIR("expected a sparse matrix format")
    integer(row, "packet row", 0, 7)
    integer(candidate, "packet candidate", 0, kind.depth-1)
    size = kind.packing
    m, local = divmod(row, 4)
    k, offset = divmod(candidate, 4*size)
    # Candidates arrive in adjacent word pairs. The low words of
    # both pairs precede the high words of both pairs in each bank.
    pair, inside = divmod(offset, size*2)
    half, field = divmod(inside, size)
    index = local*4*size + (2*half+pair)*size + field
    column, bit = divmod(index, 32)
    return Location(row, candidate, 4*column+2*m+k, bit)


def origin(kind: MatrixType, lane: int, bit: int) -> Location | None:
    if type(kind) is not MatrixType:
        raise InvalidIR("expected a sparse matrix format")
    integer(lane, "metadata lane", 0, 7)
    integer(bit, "metadata bit", 0, 31)
    size = kind.packing
    column, bank = divmod(lane, 4)
    m, k = divmod(bank, 2)
    row, index = divmod(32*column+bit, 4*size)
    if row >= 4:
        return None
    half, index = divmod(index, size*2)
    pair, field = divmod(index, size)
    point = Location(m*4+row, ((k*2+pair)*2+half)*size+field, lane, bit)
    if locate(kind, point.row, point.candidate) != point:
        raise InvalidIR("inconsistent sparse selector address inversion")
    return point


@dataclass(frozen=True, slots=True)
class Packet:
    """Exactly one TCU_LD transfer in lane order, with canonical zero padding."""

    kind: MatrixType
    words: tuple[int, ...]

    def __post_init__(self):
        if type(self.kind) is not MatrixType or type(self.words) is not tuple or len(self.words) != 8:
            raise InvalidIR("a sparse packet requires a format and eight selector words")
        for lane, word in enumerate(self.words):
            integer(word, "sparse selector word", 0, 0xffffffff)
            if lane >= self.kind.depth//4 and word:
                raise ArithmeticFault(f"nonzero sparse metadata padding in lane {lane}")
        for row in range(8):
            for group in range(self.kind.depth//4):
                mask = self.mask(row, group)
                if mask.bit_count() != 2:
                    raise ArithmeticFault(f"invalid packet selector {mask:#x} at row {row}, group {group}")

    @classmethod
    def pack(cls, kind: MatrixType, get: Callable[[int, int], int]):
        """The callback provides one checked logical nibble per row and quartet."""
        if type(kind) is not MatrixType or not callable(get):
            raise InvalidIR("expected a matrix type and a selector source")
        words = [0]*8
        for row in range(8):
            for group in range(kind.depth//4):
                for offset in positions(get(row, group)):
                    point = locate(kind, row, group*4+offset)
                    words[point.lane] |= 1 << point.bit
        return cls(kind, tuple(words))

    @classmethod
    def read(cls, kind: MatrixType, data: bytes):
        if type(data) is not bytes or len(data) != 32:
            raise InvalidIR("sparse metadata transfer is 32 bytes")
        return cls(kind, tuple(int.from_bytes(data[i:i+4], "little") for i in range(0, 32, 4)))

    def bytes(self):
        return b"".join(word.to_bytes(4, "little") for word in self.words)

    def pair_mask(self, row: int, pair: int):
        """Candidate mask for one compressed A word in one row."""
        integer(row, "metadata row", 0, 7)
        integer(pair, "sparse candidate pair", 0, 3)
        size = self.kind.packing
        bank = (row//4)*2 + pair//2
        bit = (row%4)*(size*4)+(pair%2)*size
        low = self.words[bank + 4*(bit//32)] >> (bit%32)
        high = low >> (2*size)
        mask = (1 << size)-1
        return (low & mask) | ((high & mask) << size)

    def mask(self, row: int, group: int):
        integer(group, "metadata group", 0, self.kind.depth//4-1)
        pair, digit = divmod(group, self.kind.packing//2)
        return (self.pair_mask(row, pair) >> (4*digit)) & 15

    def gather(self, row: int, pair: int, first: int, second: int):
        """Filter two candidate words into one packed right operand."""
        integer(first, "first B word", 0, 0xffffffff)
        integer(second, "second B word", 0, 0xffffffff)
        source = (second << 32) | first
        mask = self.pair_mask(row, pair)
        bits = self.kind.input.bits
        result = rank = 0
        while mask:
            selected = mask & -mask
            i = selected.bit_length()-1
            value = (source >> (i*bits)) & ((1 << bits)-1)
            result |= value << (rank*bits)
            rank += 1
            mask ^= selected
        if rank != self.kind.packing:
            raise ArithmeticFault("sparse selection did not fill a source word")
        return result

    def describe(self):
        return {
            "kind": self.kind.value, "lane_words": [f"0x{word:08x}" for word in self.words],
            "selectors": [[self.mask(r, g) for g in range(self.kind.depth//4)] for r in range(8)],
        }
