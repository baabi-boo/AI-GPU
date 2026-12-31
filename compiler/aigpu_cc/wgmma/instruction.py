# SPDX-License-Identifier: Apache-2.0
"""Dense WGMMA operand descriptors and constrained eight-lane register bundles."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import CUSTOM0, DENSE_BITS, DENSE_MASK, MATRIX_FUNCTION, MatrixType, Role


ROWS = 8
K_WORDS = 4
HALF_WORDS = 2
BYTES_PER_LINE = K_WORDS*4
_ACCUMULATORS = (8, 16, 32)
_OPCODE = DENSE_BITS | (1 << 12)
_OFFSET_WIDTH = 18
_OFFSET_MASK = (1 << _OFFSET_WIDTH)-1


class Source(str, Enum):
    """Memory layout or register sourcing for a WGMMA input."""

    BLOCK = "block"
    LINEAR = "linear"
    REGISTER = "register"


@dataclass(frozen=True, slots=True)
class Descriptor:
    """Byte offset from the core-local base plus a 14-bit pitch in words.

    A zero pitch traverses two K blocks, each carrying two consecutive
    words from each row (A) or column (B). Otherwise each line starts one
    pitch after the preceding line and contains four consecutive words.
    """

    offset: int
    pitch: int

    def __post_init__(self):
        if integer(self.offset, "WGMMA descriptor byte offset", 0, _OFFSET_MASK) % 4:
            raise InvalidIR("descriptor base must be word aligned")
        if integer(self.pitch, "WGMMA stride", 0, 65532) % 4:
            raise InvalidIR("descriptor stride must be a multiple of four bytes")
        if 0 < self.pitch < BYTES_PER_LINE:
            raise InvalidIR("WGMMA stride would overlap consecutive lines")

    @property
    def word(self):
        return self.offset | ((self.pitch // 4) << _OFFSET_WIDTH)

    @property
    def layout(self):
        return Source.BLOCK if self.pitch == 0 else Source.LINEAR

    @classmethod
    def decode(cls, word: int):
        integer(word, "WGMMA descriptor", 0, 0xffffffff)
        return cls(word & _OFFSET_MASK, (word >> _OFFSET_WIDTH) * 4)

    def address(self, line: int, group: int, lines: int):
        """Resolve one 32-bit input fetch in bytes relative to the LMEM origin."""
        width(lines)
        integer(line, "WGMMA line", 0, lines-1)
        integer(group, "WGMMA K group", 0, K_WORDS-1)
        if self.pitch:
            return self.offset + self.pitch*line + 4*group
        half, inner = divmod(group, HALF_WORDS)
        return self.offset + 4*((half * lines + line)*HALF_WORDS + inner)

    def locate(self, byte: int, lines: int):
        """Invert a byte address, including its position within a fetched word."""
        width(lines)
        span = self.address(lines-1, K_WORDS-1, lines)-self.offset+4
        delta = integer(byte, "LMEM address", self.offset, self.offset+span-1)-self.offset
        word, sub = divmod(delta, 4)
        if self.pitch:
            line, group = divmod(word, self.pitch//4)
            if group >= K_WORDS:
                raise InvalidIR("address falls into descriptor padding")
        else:
            slot, inner = divmod(word, HALF_WORDS)
            half, line = divmod(slot, lines)
            group = half*HALF_WORDS + inner
        return line, group, sub

    def verify(self, lines: int, start: int, stop: int):
        integer(start, "LMEM lower bound", 0, _OFFSET_MASK)
        integer(stop, "LMEM upper bound", start+1, _OFFSET_MASK+1)
        if self.offset < start or self.address(lines-1, K_WORDS-1, lines) + 4 > stop:
            raise InvalidIR("WGMMA operand escapes its local storage")
        if self.decode(self.word) != self:
            raise InvalidIR("descriptor encoding does not round-trip")

    def describe(self):
        return {
            "word": f"0x{self.word:08x}",
            "offset_bytes": self.offset,
            "stride_bytes": self.pitch,
            "source": self.layout.value,
        }


def width(value: int):
    if integer(value, "WGMMA accumulator count", 8, 32) not in _ACCUMULATORS:
        raise InvalidIR("expected 8, 16 or 32 accumulator registers")
    return value


@dataclass(frozen=True, slots=True)
class Instruction:
    """Input/accumulator types and explicit SS/RS mode encoded in a single RV64X word."""

    kind: MatrixType
    accumulators: int
    register_left: bool

    def __post_init__(self):
        if type(self.kind) is not MatrixType or type(self.register_left) is not bool:
            raise InvalidIR("expected a WGMMA element type and register source flag")
        if width(self.accumulators) == 32 and self.register_left:
            raise InvalidIR("32 accumulators leave no FPRs for register A")

    @property
    def depth(self):
        return K_WORDS*self.kind.packing

    @property
    def flags(self):
        fields = _ACCUMULATORS.index(self.accumulators)
        return (fields << 1) | (0 if self.register_left else 8)

    @property
    def mode(self):
        return "rs" if self.register_left else "ss"

    @property
    def word(self):
        return _OPCODE | (self.kind.destination << 7) | (self.kind.code << 15) | (self.flags << 20)

    @property
    def fixed_fprs(self):
        return self.accumulators + (4 if self.register_left else 0)

    @property
    def asm(self):
        return (f".insn r {CUSTOM0}, 1, {MATRIX_FUNCTION}, x{self.kind.destination}, "
                f"x{self.kind.code}, x{self.flags}")

    @staticmethod
    def matches(word: int):
        integer(word, "instruction word", 0, 0xffffffff)
        return word & DENSE_MASK == _OPCODE

    @classmethod
    def decode(cls, word: int):
        if not cls.matches(word):
            raise InvalidIR("expected a WGMMA instruction")
        fields = (word >> 20) & 31
        count = (fields >> 1) & 3
        if fields & 17 or count == 3:
            raise InvalidIR("expected dense WGMMA with a supported register count")
        kind = MatrixType.decode((word >> 15) & 31)
        result = cls(kind, _ACCUMULATORS[count], not bool(fields & 8))
        if result.word != word:
            raise InvalidIR("incorrect destination type in WGMMA")
        return result

    def describe(self):
        return {
            "op": "wgmma_sync",
            "mode": self.mode,
            "word": f"0x{self.word:08x}",
            "input": self.kind.input.value,
            "accumulator": self.kind.accumulator.value,
            "shape": [ROWS, self.accumulators, self.depth],
            "matrix_products": ROWS*self.accumulators*self.depth,
            "compute_micro_ops": self.accumulators*2,
            "descriptors": ["x11"] if self.register_left else ["x10", "x11"],
            "left_fprs": [24, 25, 26, 27] if self.register_left else [],
            "accumulator_fprs": list(range(self.accumulators)),
        }

    def input_register(self, row: int, group: int):
        """Find the source lane and physical FPR of one RS word."""
        if not self.register_left:
            raise InvalidIR("SS matrix operations have no input FPRs")
        m, line = divmod(integer(row, "RS row", 0, ROWS-1), 4)
        k, side = divmod(integer(group, "RS K group", 0, K_WORDS-1), 2)
        return 2*line + side, 24 + 2*m + k

    def input_position(self, lane: int, register: int):
        if not self.register_left:
            raise InvalidIR("SS matrix operations have no input FPRs")
        line, side = divmod(integer(lane, "RS lane", 0, 7), 2)
        m, k = divmod(integer(register, "RS input register", 24, 27) - 24, 2)
        return m*4 + line, k*2 + side

    def result_register(self, row: int, column: int):
        m, sub_row = divmod(integer(row, "WGMMA row", 0, ROWS-1), 4)
        n, sub_col = divmod(integer(column, "WGMMA column", 0, self.accumulators-1), 2)
        return sub_row*2 + sub_col, n*2 + m

    def result_position(self, lane: int, register: int):
        n, m = divmod(integer(register, "accumulator register", 0, self.accumulators-1), 2)
        row, column = divmod(integer(lane, "WGMMA lane", 0, 7), 2)
        return m*4 + row, n*2 + column

    def micro_ops(self):
        return tuple(MicroOp(self, k, r) for k in range(2) for r in range(self.accumulators))


@dataclass(frozen=True, slots=True)
class MicroOp:
    """One contribution by two packed K words to a 4×2 output fragment."""

    instruction: Instruction
    half: int
    accumulator: int

    def __post_init__(self):
        if type(self.instruction) is not Instruction:
            raise InvalidIR("expected a WGMMA instruction")
        integer(self.half, "WGMMA half", 0, 1)
        integer(self.accumulator, "result register", 0, self.instruction.accumulators-1)

    @property
    def ordinal(self):
        return self.half*self.instruction.accumulators + self.accumulator

    @property
    def m(self):
        return self.accumulator % 2

    @property
    def n(self):
        return self.accumulator // 2

    @property
    def group(self):
        return self.half*2

    @property
    def left(self):
        return 24 + self.m*2 + self.half if self.instruction.register_left else None

    def lines(self, role: Role):
        if role is Role.A:
            return range(self.m*4, self.m*4 + 4)
        if role is Role.B:
            return range(self.n*2, self.n*2 + 2)
        raise InvalidIR("expected a WGMMA input operand")

    def describe(self):
        return {
            "ordinal": self.ordinal,
            "m": self.m,
            "n": self.n,
            "half": self.half,
            "first_group": self.group,
            "input_fpr": self.left,
            "accumulator_fpr": self.accumulator,
            "acquire": self.ordinal == 0,
            "release": self.ordinal + 1 == self.instruction.accumulators*2,
        }
