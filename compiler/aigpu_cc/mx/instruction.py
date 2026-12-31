# SPDX-License-Identifier: Apache-2.0
"""Checked MX metadata loads and scaled warp matrix instructions for the B2 tile."""

from __future__ import annotations

from dataclasses import dataclass

from ..ir import InvalidIR
from ..ir.types import integer
from ..lowp.formats import Format
from ..rv64x.emit import Bank
from ..rv64x.matrix import CUSTOM0, DENSE_BITS, DENSE_MASK, MATRIX_FUNCTION, Role, WORDS


_FORMATS = {
    Format.MXFP8: (8, "VX_CFG_TCU_FP8_ENABLE"),
    Format.MXBF8: (9, "VX_CFG_TCU_FP8_ENABLE"),
    Format.MXFP4: (10, "VX_CFG_TCU_MXFP4_ENABLE"),
    Format.NVFP4: (11, "VX_CFG_TCU_NVFP4_ENABLE"),
}
METADATA_WORDS = 8
METADATA_BYTES = 4*METADATA_WORDS
_LOAD_BASE = DENSE_BITS | (2 << 12)
_MAX_WORD = (1 << 32) - 1


@dataclass(frozen=True, slots=True)
class Instruction:
    """An MX register-register WMMA_SYNC accumulating into fixed FP32 registers."""

    format: Format

    def __post_init__(self):
        kind = Format.parse(self.format)
        if kind not in _FORMATS:
            raise InvalidIR(f"no scaled WMMA encoding for {kind.value}")
        object.__setattr__(self, "format", kind)

    @property
    def code(self):
        return _FORMATS[self.format][0]

    @property
    def capability(self):
        return _FORMATS[self.format][1]

    @property
    def word(self):
        return DENSE_BITS | self.code << 15

    @property
    def scalar_slots(self):
        return 32 // self.format.bits

    @property
    def depth(self):
        return WORDS * self.scalar_slots

    @property
    def factors(self):
        return self.depth // self.format.group

    @property
    def asm(self):
        return f".insn r {CUSTOM0}, 0, {MATRIX_FUNCTION}, x0, x{self.code}, x0"

    def describe(self):
        return {
            "op": "wmma_sync",
            "word": f"0x{self.word:08x}",
            "input": self.format.value,
            "accumulator": "fp32",
            "shape": [8, 8, self.depth],
            "lanes": 8,
            "products": 64*self.depth,
            "groups_per_line": self.factors,
            "scales_per_operand": 8*self.factors,
        }

    @classmethod
    def from_code(cls, code):
        integer(code, "MX format", 0, 31)
        for kind, (value, _) in _FORMATS.items():
            if value == code:
                return cls(kind)
        raise InvalidIR(f"unsupported MX matrix format {code}")

    @staticmethod
    def matches(word):
        integer(word, "instruction", 0, _MAX_WORD)
        return word & DENSE_MASK == DENSE_BITS and 8 <= (word >> 15 & 31) <= 11

    @classmethod
    def decode(cls, word):
        if not cls.matches(word):
            raise InvalidIR("not a scaled warp matrix instruction")
        result = cls.from_code(word >> 15 & 31)
        if result.word != word:
            raise InvalidIR("expected a dense MX format with FP32 accumulation")
        return result


@dataclass(frozen=True, slots=True)
class Load:
    """The selector is encoded in rd, the LMEM base in rs1 and the format in rs2."""

    matrix: Instruction
    role: Role
    base: int

    def __post_init__(self):
        if type(self.matrix) is not Instruction or self.role not in (Role.A, Role.B) or type(self.role) is not Role:
            raise InvalidIR("expected a checked MX matrix and A or B metadata")
        integer(self.base, "MX metadata base register", 1, 31)

    @property
    def selector(self):
        return 16 if self.role is Role.A else 17

    @property
    def word(self):
        return _LOAD_BASE | self.selector << 7 | self.base << 15 | self.matrix.code << 20

    def describe(self):
        return {
            "op": "tcu_ld.mx",
            "word": f"0x{self.word:08x}",
            "input": self.matrix.format.value,
            "operand": self.role.value,
            "bytes": METADATA_BYTES,
            "active_bytes": 8*self.matrix.factors,
            "address": f"x{self.base}",
        }

    @staticmethod
    def matches(word):
        integer(word, "instruction", 0, _MAX_WORD)
        return word & DENSE_MASK == _LOAD_BASE and bool(word & (16 << 7))

    @classmethod
    def decode(cls, word):
        if not cls.matches(word):
            raise InvalidIR("not a scaled TCU metadata load")
        matrix = Instruction.from_code(word >> 20 & 31)
        role = Role.B if word & (1 << 7) else Role.A
        result = cls(matrix, role, word >> 15 & 31)
        if result.word != word:
            raise InvalidIR("reserved MX metadata selector")
        return result


@dataclass(frozen=True, slots=True)
class Sequence:
    """Keep metadata updates adjacent to the dependent WMMA in the linked binary."""

    matrix: Instruction
    left: Load
    right: Load

    def __post_init__(self):
        if type(self.matrix) is not Instruction or type(self.left) is not Load or type(self.right) is not Load:
            raise InvalidIR("invalid MX instruction bundle")
        if (self.left.role is not Role.A or self.right.role is not Role.B or self.left.base == self.right.base
                or self.left.matrix != self.matrix or self.right.matrix != self.matrix):
            raise InvalidIR("expected independent A and B scale loads for the same matrix format")

    @classmethod
    def decode(cls, a: int, b: int, matrix: int):
        return cls(Instruction.decode(matrix), Load.decode(a), Load.decode(b))

    @property
    def words(self):
        return self.left.word, self.right.word, self.matrix.word

    def describe(self):
        return {"left": self.left.describe(), "right": self.right.describe(), "matrix": self.matrix.describe()}


def guards(matrix: Instruction):
    return (
        "#if !defined(VX_CFG_EXT_TCU_ENABLE) || VX_CFG_NUM_THREADS != 8 || !defined(VX_CFG_TCU_TYPE_TFR)",
        '#error "This MX program requires the eight-lane TFR tensor core"',
        "#endif",
        f"#if !defined(VX_CFG_TCU_MX_ENABLE) || !defined({matrix.capability})",
        f'#error "The TCU lacks support for {matrix.format.value}"',
        "#endif",
    )


def issue(matrix: Instruction, a: Bank, b: Bank, c: Bank, out: Bank):
    """One indivisible assembly template with two checked scale addresses and all fixed FPRs."""
    if type(matrix) is not Instruction:
        raise InvalidIR("expected a scaled matrix instruction")
    banks = (a, b, c, out)
    if any(type(bank) is not Bank or bank.role is not role
           for bank, role in zip(banks, (Role.A, Role.B, Role.C, Role.C), strict=True)):
        raise InvalidIR("invalid MX register constraints")
    if len({x.value for x in banks}) != 4:
        raise InvalidIR("duplicate MX register assignment")
    load = f".insn r {CUSTOM0}, 2, {MATRIX_FUNCTION}, "
    code = [*c.inputs(), *a.inputs(), *b.inputs()]
    code.extend((
        "__asm__ volatile (",
        f'  "{load}x16, %[scale_a], x{matrix.code}\\n\\t"',
        f'  "{load}x17, %[scale_b], x{matrix.code}\\n\\t"',
        f'  "{matrix.asm}"',
        f"  : {c.constraints()}",
        f"  : {a.constraints()},",
        f"    {b.constraints()},",
        '    [scale_a] "r"(meta_a), [scale_b] "r"(meta_b)',
        '  : "memory");',
    ))
    for logical in range(WORDS):
        register = c.variable(Role.C.physical(logical))
        code.append(f"const float {out.name(logical)} = {register};")
    return tuple(code)
