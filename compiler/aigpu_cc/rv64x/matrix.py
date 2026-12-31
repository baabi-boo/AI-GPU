# SPDX-License-Identifier: Apache-2.0
"""RV64 Vortex dense warp-matrix instruction encodings for the eight-lane B2 tile."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from ..ir import DType, InvalidIR
from ..ir.types import integer


LANES = 8
WORDS = 8
WORD_BYTES = 4
CUSTOM0 = 0x0B
MATRIX_FUNCTION = 2
DENSE_MASK = 0xFE00707F
DENSE_BITS = MATRIX_FUNCTION << 25 | CUSTOM0


class MatrixType(str, Enum):
    """Input formats with an exact TensorIR storage representation on this target."""

    I8 = "i8"
    U8 = "u8"
    FP16 = "fp16"
    BF16 = "bf16"

    @classmethod
    def from_dtype(cls, dtype: DType) -> MatrixType:
        if type(dtype) is not DType:
            raise InvalidIR("expected an input element type")
        try:
            return cls(dtype.value)
        except ValueError as exc:
            raise InvalidIR(f"no exact dense WMMA input encoding for {dtype.value}") from exc

    @classmethod
    def decode(cls, code: int) -> MatrixType:
        integer(code, "matrix input format", 0, 31)
        for item in cls:
            if item.code == code:
                return item
        raise InvalidIR(f"unsupported matrix input format {code}")

    @property
    def code(self) -> int:
        return {
            MatrixType.I8: 17,
            MatrixType.U8: 18,
            MatrixType.FP16: 2,
            MatrixType.BF16: 3,
        }[self]

    @property
    def destination(self) -> int:
        return 16 if self.input.integral else 0

    @property
    def input(self) -> DType:
        return DType(self.value)

    @property
    def accumulator(self) -> DType:
        return self.input.accumulator

    @property
    def packing(self) -> int:
        return WORD_BYTES // self.input.bytes

    @property
    def depth(self) -> int:
        return WORDS * self.packing

    @property
    def capability(self) -> str:
        return "VX_CFG_TCU_INT8_ENABLE" if self.input.integral else "VX_CFG_TCU_FP16_ENABLE"


@dataclass(frozen=True, slots=True)
class MatrixInstruction:
    """Dense register-resident WMMA_SYNC. rd and rs1 encode formats, rs2 is zero."""

    kind: MatrixType

    def __post_init__(self):
        if type(self.kind) is not MatrixType:
            raise InvalidIR("expected a supported WMMA input type")

    @property
    def word(self) -> int:
        return DENSE_BITS | self.kind.code << 15 | self.kind.destination << 7

    @property
    def bytes(self) -> bytes:
        return self.word.to_bytes(4, "little")

    @property
    def asm(self) -> str:
        return (f".insn r {CUSTOM0}, 0, {MATRIX_FUNCTION}, "
                f"x{self.kind.destination}, x{self.kind.code}, x0")

    @staticmethod
    def matches(word: int) -> bool:
        integer(word, "RV64 instruction word", 0, (1 << 32) - 1)
        return word & DENSE_MASK == DENSE_BITS

    @classmethod
    def decode(cls, word: int) -> MatrixInstruction:
        if not cls.matches(word):
            raise InvalidIR("not a Vortex warp matrix instruction")
        if (word >> 20) & 31:
            raise InvalidIR("dense WMMA must have a zero flag field")
        kind = MatrixType.decode((word >> 15) & 31)
        if (word >> 7) & 31 != kind.destination:
            raise InvalidIR("matrix input and accumulator encodings disagree")
        return cls(kind)

    def describe(self) -> dict:
        return {
            "op": "wmma_sync",
            "word": f"0x{self.word:08x}",
            "input": self.kind.input.value,
            "accumulator": self.kind.accumulator.value,
            "shape": [8, 8, self.kind.depth],
            "lanes": LANES,
            "products": 64 * self.kind.depth,
        }


class Role(str, Enum):
    A = "left"
    B = "right"
    C = "accumulator"

    @property
    def first_register(self) -> int:
        return {Role.A: 10, Role.B: 24, Role.C: 0}[self]

    @property
    def registers(self) -> tuple[int, ...]:
        first = self.first_register
        return tuple(range(first, first + WORDS))

    def physical(self, logical: int) -> int:
        """Assign a logical fragment word to an ABI-constrained FPR."""
        integer(logical, "logical fragment register", 0, WORDS - 1)
        if self is Role.A:
            row, depth = divmod(logical, 4)
            offset = ((depth & 1) << 2) | ((row ^ 1) << 1) | (row ^ (depth >> 1))
        elif self is Role.B:
            depth, pair = divmod(logical, 2)
            offset = ((depth & 1) << 2) | (((depth >> 1) ^ pair) << 1) | (1 ^ pair)
        else:
            row, col = divmod(logical, 4)
            offset = ((col & 1) << 2) | ((row ^ 1) << 1) | (col >> 1)
        return self.first_register + offset

    def logical(self, physical: int) -> int:
        """Recover the word consumed by one physical register at the instruction boundary."""
        integer(physical, "matrix register", self.first_register, self.first_register + WORDS - 1)
        offset = physical - self.first_register
        high, middle, low = offset >> 2, (offset >> 1) & 1, offset & 1
        if self is Role.A:
            row = middle ^ 1
            depth = ((row ^ low) << 1) | high
            return row * 4 + depth
        if self is Role.B:
            pair = low ^ 1
            depth = ((middle ^ pair) << 1) | high
            return depth * 2 + pair
        return ((middle ^ 1) << 2) | (low << 1) | high

    def verify(self):
        if {self.physical(i) for i in range(WORDS)} != set(self.registers):
            raise InvalidIR(f"matrix register allocation for {self.value} is not bijective")
        for register in self.registers:
            if self.physical(self.logical(register)) != register:
                raise InvalidIR("logical and physical matrix register orders disagree")

    def describe(self) -> dict:
        return {
            "role": self.value,
            "fpr_by_word": [self.physical(i) for i in range(WORDS)],
            "word_by_fpr": {f"f{r}": self.logical(r) for r in self.registers},
        }


@dataclass(frozen=True, slots=True)
class MicroOp:
    """Register selection for one 4×2 microtile and two packed reduction words."""

    m: int
    n: int
    k: int

    def __post_init__(self):
        integer(self.m, "WMMA output row step", 0, 1)
        integer(self.n, "WMMA output column step", 0, 3)
        integer(self.k, "WMMA reduction step", 0, 3)

    @property
    def a_register(self) -> int:
        return Role.A.physical(self.m * 4 + self.k)

    @property
    def b_register(self) -> int:
        return Role.B.physical(self.k * 2 + self.n // 2)

    @property
    def c_register(self) -> int:
        return Role.C.physical(self.m * 4 + self.n)

    @property
    def b_first_lane(self) -> int:
        return (self.n % 2) * 4

    def source_a(self, lane: int, word: int) -> tuple[int, int]:
        """Return the lane and physical register broadcasting a packed left operand."""
        integer(lane, "consumer lane", 0, LANES - 1)
        integer(word, "word in micro-op", 0, 1)
        return (lane // 2) * 2 + word, self.a_register

    def source_b(self, lane: int, word: int) -> tuple[int, int]:
        integer(lane, "consumer lane", 0, LANES - 1)
        integer(word, "word in micro-op", 0, 1)
        return self.b_first_lane + (lane % 2) * 2 + word, self.b_register

    def destination(self, lane: int) -> tuple[int, int]:
        integer(lane, "consumer lane", 0, LANES - 1)
        return self.m * 4 + lane // 2, self.n * 2 + lane % 2

    def describe(self) -> dict:
        return {
            "m": self.m, "n": self.n, "k": self.k,
            "a": self.a_register, "b": self.b_register, "c": self.c_register,
            "b_first_lane": self.b_first_lane,
        }


def micro_operations() -> tuple[MicroOp, ...]:
    """Logical expansion grouped by K. The issue sequence is hardware-defined."""
    return tuple(MicroOp(m, n, k) for k in range(4) for m in range(2) for n in range(4))
