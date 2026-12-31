# SPDX-License-Identifier: Apache-2.0
"""Register assignment and metadata-load ABI for the eight-lane WMMA_SP."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import CUSTOM0, DENSE_BITS, DENSE_MASK, MATRIX_FUNCTION, MatrixType, Role


_LOAD = DENSE_BITS | 2 << 12
_MATRIX = DENSE_BITS | 1 << 20
_MAX_WORD = (1 << 32)-1


@dataclass(frozen=True, slots=True)
class Instruction:
    kind: MatrixType

    def __post_init__(self):
        if type(self.kind) is not MatrixType:
            raise InvalidIR("expected an encodable sparse element type")

    @property
    def word(self):
        return _MATRIX | self.kind.code << 15 | self.kind.destination << 7

    @property
    def asm(self):
        return (f".insn r {CUSTOM0}, 0, {MATRIX_FUNCTION}, x{self.kind.destination}, "
                f"x{self.kind.code}, x1")

    @staticmethod
    def matches(word: int):
        integer(word, "sparse matrix word", 0, _MAX_WORD)
        return word & (DENSE_MASK | 31 << 20) == _MATRIX

    @classmethod
    def decode(cls, word: int):
        if not cls.matches(word):
            raise InvalidIR("not a sparse matrix instruction")
        op = cls(MatrixType.decode((word >> 15) & 31))
        if op.word != word:
            raise InvalidIR("sparse accumulator format mismatch")
        return op

    def describe(self):
        return {
            "op": "wmma_sp", "input": self.kind.value, "word": f"0x{self.word:08x}",
            "accumulator": self.kind.accumulator.value, "lanes": 8, "micro_ops": 16,
            "shape": [8, 8, self.kind.depth], "stored_k": self.kind.depth//2,
            "products": 32*self.kind.depth,
        }


@dataclass(frozen=True, slots=True)
class Load:
    """One slot covers the four banks and up to two words per bank."""

    matrix: Instruction
    base: int

    def __post_init__(self):
        if type(self.matrix) is not Instruction:
            raise InvalidIR("expected a sparse matrix load")
        integer(self.base, "sparse metadata address register", 1, 31)

    @property
    def word(self):
        return _LOAD | self.base << 15 | self.matrix.kind.code << 20

    @staticmethod
    def matches(word: int):
        integer(word, "sparse selector load", 0, _MAX_WORD)
        return word & (DENSE_MASK | 16 << 7) == _LOAD

    @classmethod
    def decode(cls, word: int):
        if not cls.matches(word):
            raise InvalidIR("not a sparse selector load")
        op = Instruction(MatrixType.decode((word >> 20) & 31))
        load = cls(op, (word >> 15) & 31)
        if load.word != word:
            raise InvalidIR("unsupported sparse selector slot")
        return load

    def describe(self):
        return {
            "op": "tcu_ld.sp", "word": f"0x{self.word:08x}",
            "address": f"x{self.base}", "input": self.matrix.kind.value,
            "bytes": 32, "active_bytes": self.matrix.kind.depth,
        }


def words(role: Role) -> range:
    if type(role) is not Role:
        raise InvalidIR("expected a matrix operand")
    return range(4 if role is Role.A else 8)


def physical(role: Role, logical: int) -> int:
    """Logical order is (M,K) for A, (K,N) for B and (M,N) for C."""
    integer(logical, "sparse fragment word", 0, len(words(role))-1)
    if role is Role.A:
        return 10+logical
    outer, n = divmod(logical, 4)
    high = (n >> 1) << 2
    parity = 1 ^ (outer ^ (n & 1))
    if role is Role.B:
        offset = high | (parity << 1) | (1 ^ outer)
    else:
        offset = high | (outer << 1) | parity
    return role.first_register + offset


def logical(role: Role, register: int) -> int:
    """Inverse assignment from a linked FPR to a producer fragment word."""
    count = len(words(role))
    integer(register, "sparse FPR", role.first_register, role.first_register+count-1)
    offset = register-role.first_register
    if role is Role.A:
        return offset
    first, second = (offset >> 1) & 1, offset & 1
    outer = first if role is Role.C else 1 ^ second
    parity = second if role is Role.C else first
    return 4*outer + 2*(offset >> 2) + (1 ^ parity ^ outer)


@dataclass(frozen=True, slots=True)
class MicroOp:
    """One 4x2 result tile. Each left word selects from two adjacent right words."""

    m: int
    n: int
    k: int

    def __post_init__(self):
        integer(self.m, "sparse M step", 0, 1)
        integer(self.n, "sparse N step", 0, 3)
        integer(self.k, "sparse K step", 0, 1)

    @property
    def bank(self):
        return self.m*2 + self.k

    @property
    def registers(self):
        return (physical(Role.A, self.bank), physical(Role.B, self.k*4+self.n),
                physical(Role.C, self.m*4+self.n))

    def destination(self, lane: int):
        integer(lane, "accumulator lane", 0, 7)
        return self.m*4 + lane//2, self.n*2 + lane%2

    def sources(self, lane: int, word: int):
        integer(lane, "accumulator lane", 0, 7)
        integer(word, "compressed source word", 0, 1)
        first = (lane % 2)*4 + word*2
        return (lane//2)*2 + word, first, first+1

    def describe(self):
        a, b, c = self.registers
        return {"m": self.m, "n": self.n, "k": self.k, "bank": self.bank,
                "fpr_a": a, "fpr_b": b, "fpr_c": c}


@lru_cache(maxsize=1)
def micro_ops():
    for role in Role:
        for index in words(role):
            if logical(role, physical(role, index)) != index:
                raise InvalidIR("sparse register layout is not invertible")
    steps = tuple(MicroOp(m, n, k) for k in range(2) for m in range(2) for n in range(4))
    for k in range(2):
        cells = {op.destination(lane) for op in steps if op.k == k for lane in range(8)}
        if len(cells) != 64:
            raise InvalidIR("sparse micro-ops do not cover every output")
    return steps


def issue_instruction(op: Instruction):
    """A single assembly statement keeps the load next to its matrix consumer."""
    if type(op) is not Instruction:
        raise InvalidIR("expected a sparse instruction")
    micro_ops()

    def constraints(role):
        modifier = "+f" if role is Role.C else "f"
        return ", ".join(f'"{modifier}"(reg_{physical(role, i)})' for i in words(role))

    for role, name in ((Role.A, "a"), (Role.B, "b"), (Role.C, "acc")):
        for index in words(role):
            reg = physical(role, index)
            yield f'register float reg_{reg} __asm__("f{reg}") = {name}_{index};'
    yield "__asm__ volatile ("
    yield f'  ".insn r {CUSTOM0}, 2, {MATRIX_FUNCTION}, x0, %[packet], x{op.kind.code}\\n\\t"'
    yield f'  "{op.asm}"'
    yield f"  : {constraints(Role.C)}"
    yield f"  : {constraints(Role.A)},"
    yield f"    {constraints(Role.B)},"
    yield '    [packet] "r"(metadata)'
    yield '  : "memory");'
    for i in words(Role.C):
        yield f"acc_{i} = reg_{physical(Role.C, i)};"
