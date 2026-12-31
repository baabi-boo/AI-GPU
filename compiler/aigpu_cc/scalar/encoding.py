# SPDX-License-Identifier: Apache-2.0
"""RV64F encodings for a register stream and independent linked entry validation."""

from __future__ import annotations

from dataclasses import dataclass
import struct

from ..ir import InvalidIR
from ..ir.types import integer
from .policy import FREGS


# Field values are taken from the F extension of the RISC-V unprivileged ISA.
_ARITH = {
    "fadd.s": (0x00, 0),
    "fsub.s": (0x04, 0),
    "fmul.s": (0x08, 0),
    "fdiv.s": (0x0c, 0),
    "fsqrt.s": (0x2c, 0),
    "fsgnjn.s": (0x10, 1),
    "fsgnjx.s": (0x10, 2),
}
_BASE_FIELD = 31 << 15
_FLOAT = (0x07, 0x27, 0x43, 0x47, 0x4b, 0x4f, 0x53)


@dataclass(frozen=True, slots=True)
class Word:
    """One 32-bit instruction. Memory words leave the base GPR for the C++ caller."""

    bits: int
    text: str
    address: str | None = None

    def bind(self, registers):
        """Apply one physical GPR assignment to the symbolic memory operands."""
        if self.address is None:
            return self.bits
        value = integer(registers.get(self.address), "address register", 1, 31)
        return self.bits | (value << 15)

    def describe(self):
        result = {"asm": self.text, "encoding": f"{self.bits:08x}"}
        if self.address is not None:
            result["base"] = self.address
        return result


def _arithmetic(op, dest, sources):
    funct7, mode = _ARITH[op]
    one = sources[0]
    if op == "fsqrt.s":
        two = 0
        args = f"f{one}"
    else:
        # abs/neg inject a sign from the same operand. The square
        # instruction uses the same multiplier twice.
        two = sources[-1]
        args = f"f{one}, f{two}"
    mode_text = "" if funct7 == 0x10 else ", rne"
    bits = funct7 << 25 | two << 20 | one << 15 | mode << 12 | dest << 7 | 0x53
    return Word(bits, f"{op} f{dest}, {args}{mode_text}")


def _memory(load, reg, address, offset):
    integer(offset, "RV64F displacement", 0, 2047)
    if load:
        bits = offset << 20 | 2 << 12 | reg << 7 | 0x07
        name = "flw"
    else:
        bits = (offset >> 5) << 25 | reg << 20 | 2 << 12 | (offset & 31) << 7 | 0x27
        name = "fsw"
    return Word(bits, f"{name} f{reg}, {offset}(%[{address}])", address)


def encode(selection, allocation, scratch):
    for action in allocation.actions:
        value = action.value
        reg = FREGS[action.register]
        if action.kind == "load":
            yield _memory(True, reg, f"src{value}", 0)
        elif action.kind == "write":
            yield _memory(False, reg, "out", 0)
        elif action.kind in ("reload", "spill"):
            displacement = scratch.displacement(action.slot)
            yield _memory(action.kind == "reload", reg, "scratch", displacement)
        else:
            sources = tuple(FREGS[i] for i in action.sources)
            yield _arithmetic(selection.opcode(value), reg, sources)


@dataclass(frozen=True, slots=True)
class Site:
    """A complete instance of the selected register stream inside a linked entry."""

    pc: int
    addresses: tuple[tuple[str, int], ...]

    def describe(self):
        return {"pc": self.pc, "bases": dict(self.addresses)}


def validate_entry(words, data, pc):
    """Match every FP instruction. Allow repeated copies if a loop was unrolled.

    No base-register number is assumed ahead of linking. Within an
    instance, all transfers to the same named operand must use the same
    base. This tests the static instruction contract, not dynamic pointer
    values or the existence of a path to each instruction.
    """
    integer(pc, "entry address", 0, (1 << 64)-1)
    if type(words) is not tuple or not words or not all(type(w) is Word for w in words):
        raise InvalidIR("expected a nonempty map instruction stream")
    if type(data) is not bytes or not data or len(data) % 4 or pc % 4:
        raise InvalidIR("expected word-aligned RV64 entry bytes")
    position = 0
    sites = []
    while position < len(data):
        first = data[position] & 127
        if first not in _FLOAT:
            position += 4
            continue
        bases = {}
        start = pc+position
        for word in words:
            if position >= len(data):
                raise InvalidIR(f"truncated map kernel at {start:#x}")
            value, = struct.unpack_from("<I", data, position)
            if word.address is not None:
                reg = (value & _BASE_FIELD) >> 15
                if reg == 0 or bases.setdefault(word.address, reg) != reg:
                    raise InvalidIR(f"{pc+position:#x}: inconsistent base for {word.address}")
                value &= ~_BASE_FIELD
            if value != word.bits:
                raise InvalidIR(f"{pc+position:#x}: expected {word.text} in linked map kernel")
            position += 4
        sites.append(Site(start, tuple(bases.items())))
    if not sites:
        raise InvalidIR(f"{pc:#x}: missing FP32 register stream")
    return tuple(sites)
