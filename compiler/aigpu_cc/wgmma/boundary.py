# SPDX-License-Identifier: Apache-2.0
"""Replay a single physical WGMMA issue without a TensorIR graph or a launch plan.

An issue contains only core-local inputs. The global-to-local copies
and preceding accumulator updates need not be available. This lets a
caller use a debugger's pre-instruction dumps to isolate register and
descriptor mapping from producer and epilogue errors.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import struct
from typing import Iterator

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x import Dot, Role, dot
from ..tile.shared import LOCAL_LIMIT
from .instruction import K_WORDS, ROWS, Descriptor, Instruction, MicroOp
from .warp import Capture, Registers


_REGISTER = struct.Struct("<8I")
_WORD = struct.Struct("<I")


def register_bytes(values: Registers):
    """Encode consecutive physical FPRs, lanes 0 through 7 in little-endian order."""
    if type(values) is not Registers:
        raise InvalidIR("expected a physical register bank")
    return b"".join(_REGISTER.pack(*row) for row in values.values)


def register_bank(data: bytes, *, count: int, first: int = 0):
    """Read the low 32 bits of every lane of each register."""
    integer(count, "register count", 1, 32)
    integer(first, "first register", 0, 32-count)
    if type(data) is not bytes or len(data) != count*_REGISTER.size:
        raise InvalidIR(f"expected {count*_REGISTER.size} bytes of register words")
    return Registers(first, tuple(_REGISTER.iter_unpack(data)))


@dataclass(frozen=True, slots=True)
class LocalImage:
    """A contiguous slice of one core's local SRAM, addressed from that SRAM's byte zero."""

    base: int
    data: bytes

    def __post_init__(self):
        integer(self.base, "local image offset", 0, LOCAL_LIMIT-4)
        if self.base % 4:
            raise InvalidIR("local image offset must be word-aligned")
        if (type(self.data) is not bytes or not self.data or len(self.data) % 4
                or len(self.data) > LOCAL_LIMIT-self.base):
            raise InvalidIR("expected complete local words fitting the B2 tile memory")

    @property
    def stop(self):
        return self.base+len(self.data)

    def word(self, offset: int):
        pos = integer(offset, "local read", self.base, self.stop-4) - self.base
        if pos % 4:
            raise InvalidIR("unaligned WGMMA input read")
        return _WORD.unpack_from(self.data, pos)[0]

    def digest(self):
        return hashlib.sha256(self.data).hexdigest()

    def describe(self):
        return {"offset": self.base, "bytes": len(self.data), "sha256": self.digest()}


@dataclass(frozen=True, slots=True)
class Selection:
    """A packed source and the exact lane or local address supplying it."""

    role: Role
    line: int
    group: int
    data: int
    byte: int | None
    lane: int | None
    register: int | None

    @property
    def origin(self):
        if self.byte is not None:
            return f"local[{self.byte}]"
        return f"f{self.register}[{self.lane}]"

    def describe(self):
        return {
            "operand": self.role.value,
            "line": self.line,
            "k_group": self.group,
            "word": f"0x{self.data:08x}",
            "origin": self.origin,
        }


@dataclass(frozen=True, slots=True)
class Update:
    """Contributors to one register lane for one half of a dense instruction."""

    op: MicroOp
    lane: int
    row: int
    column: int
    left: tuple[Selection, Selection]
    right: tuple[Selection, Selection]
    reduction: Dot

    def describe(self):
        return {
            "micro_op": self.op.ordinal,
            "accumulator": self.op.accumulator,
            "lane": self.lane,
            "row": self.row,
            "column": self.column,
            "left": [cell.describe() for cell in self.left],
            "right": [cell.describe() for cell in self.right],
            "fedp": self.reduction.describe(),
        }


@dataclass(frozen=True, slots=True)
class Boundary:
    """Physical operands at a dense WGMMA issue.

    Both input descriptors may reference the same bytes. Unused local
    bytes have no effect on arithmetic. Input register addressing remains
    relative to the physical FPR numbers even in register-A mode.
    """

    instruction: Instruction
    a: Descriptor | None
    b: Descriptor
    local: LocalImage
    prior: Registers
    registers: Registers | None

    def __post_init__(self):
        insn = self.instruction
        if type(insn) is not Instruction or type(self.local) is not LocalImage:
            raise InvalidIR("expected a WGMMA instruction and local input bytes")
        if type(self.prior) is not Registers or self.prior.first or len(self.prior.values) != insn.accumulators:
            raise InvalidIR("incorrect WGMMA pre-instruction accumulator bank")
        if type(self.b) is not Descriptor:
            raise InvalidIR("expected WGMMA x11 descriptor")
        self.b.verify(insn.accumulators, self.local.base, self.local.stop)
        if insn.register_left:
            if (self.a is not None or type(self.registers) is not Registers
                    or self.registers.first != 24 or len(self.registers.values) != 4):
                raise InvalidIR("RS needs physical f24 through f27 instead of an A descriptor")
        else:
            if type(self.a) is not Descriptor or self.registers is not None:
                raise InvalidIR("SS needs an A descriptor and no source register bank")
            self.a.verify(ROWS, self.local.base, self.local.stop)

    @classmethod
    def from_dumps(cls, word: int, x11: int, local: LocalImage, prior: bytes, *,
                   x10: int | None = None, f24: bytes | None = None):
        instruction = Instruction.decode(word)
        a = None if x10 is None else Descriptor.decode(x10)
        b = Descriptor.decode(x11)
        acc = register_bank(prior, count=instruction.accumulators)
        registers = None if f24 is None else register_bank(f24, count=4, first=24)
        return cls(instruction, a, b, local, acc, registers)

    @classmethod
    def from_capture(cls, capture: Capture, *, origin: int = 0):
        """Export a scheduled capture, zeroing gaps never fetched by this warp."""
        if type(capture) is not Capture:
            raise InvalidIR("expected a WGMMA capture")
        inputs = capture.inputs
        fetch = inputs.fetch
        desc_a = None
        if not inputs.instruction.register_left:
            desc_a = fetch.storage.descriptor(Role.A, fetch.step, fetch.warp, local_origin=origin)
        desc_b = fetch.storage.descriptor(Role.B, fetch.step, fetch.warp, local_origin=origin)
        words = {}
        for payload in inputs.payloads:
            for offset, word in zip(payload.refill.bytes, payload.words, strict=True):
                key = offset - fetch.local_origin + origin
                if key in words and words[key] != word:
                    raise InvalidIR("WGMMA capture contains contradictory local words")
                words[key] = word
        start = min(words)
        data = bytearray(max(words)+4-start)
        for offset, word in words.items():
            _WORD.pack_into(data, offset-start, word)
        image = cls(inputs.instruction, desc_a, desc_b, LocalImage(start, bytes(data)),
                    capture.prior, inputs.registers)
        if image.execute() != capture.result:
            raise InvalidIR("WGMMA raw operands disagree with the fetched micro-op results")
        return image

    def select(self, role: Role, line: int, group: int):
        """Select a packed word using only physical register and descriptor fields."""
        if role is Role.A:
            if self.a is None:
                lane, register = self.instruction.input_register(line, group)
                return Selection(role, line, group, self.registers.word(lane, register), None, lane, register)
            byte = self.a.address(line, group, ROWS)
        elif role is Role.B:
            byte = self.b.address(line, group, self.instruction.accumulators)
        else:
            raise InvalidIR("only WGMMA input words can be selected")
        return Selection(role, line, group, self.local.word(byte), byte, None, None)

    def selections(self) -> Iterator[Selection]:
        for role, lines in ((Role.A, ROWS), (Role.B, self.instruction.accumulators)):
            for line in range(lines):
                for group in range(K_WORDS):
                    yield self.select(role, line, group)

    def _update(self, op: MicroOp, lane: int, previous: int):
        row, column = self.instruction.result_position(lane, op.accumulator)
        left = (self.select(Role.A, row, op.group), self.select(Role.A, row, op.group+1))
        right = (self.select(Role.B, column, op.group), self.select(Role.B, column, op.group+1))
        result = dot(self.instruction.kind, (left[0].data, left[1].data), (right[0].data, right[1].data),
                     previous)
        return Update(op, lane, row, column, left, right, result)

    def trace(self, lane: int, register: int) -> tuple[Update, Update]:
        """Reconstruct both K halves contributing to a single destination."""
        prior = self.prior.word(lane, register)
        first = self._update(MicroOp(self.instruction, 0, register), lane, prior)
        second = self._update(MicroOp(self.instruction, 1, register), lane, first.reduction.word)
        return first, second

    def execute(self):
        """Evaluate from raw selectors, independent of the scheduled tile-buffer model."""
        registers = []
        for register in range(self.instruction.accumulators):
            lanes = []
            for lane in range(8):
                _, update = self.trace(lane, register)
                lanes.append(update.reduction.word)
            registers.append(tuple(lanes))
        return Registers(0, tuple(registers))

    def describe(self):
        reads = [cell.byte for cell in self.selections() if cell.byte is not None]
        distinct = len(set(reads))
        return {
            "instruction": self.instruction.describe(),
            "x10": self.a.describe() if self.a else None,
            "x11": self.b.describe(),
            "local": self.local.describe(),
            "local_reads": len(reads),
            "unique_local_words": distinct,
            "unused_local_bytes": len(self.local.data)-4*distinct,
            "prior_sha256": hashlib.sha256(register_bytes(self.prior)).hexdigest(),
            "f24_sha256": (hashlib.sha256(register_bytes(self.registers)).hexdigest()
                           if self.registers else None),
        }
