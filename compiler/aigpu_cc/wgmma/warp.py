# SPDX-License-Identifier: Apache-2.0
"""Reconstruct the register and tile-buffer inputs to a dense WGMMA instruction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.dense import Dot, dot
from ..rv64x.matrix import LANES, Role
from ..rv64x.reduction import U32
from .fetch import Fetch, Refill
from .instruction import Instruction, MicroOp, ROWS


@dataclass(frozen=True, slots=True)
class Registers:
    """Register-major physical bank. Every register has exactly eight 32-bit lanes."""

    first: int
    values: tuple[tuple[int, ...], ...]

    def __post_init__(self):
        if type(self.values) is not tuple or not self.values:
            raise InvalidIR("expected a nonempty WGMMA register bank")
        integer(self.first, "first WGMMA register", 0, 32-len(self.values))
        for reg in self.values:
            if type(reg) is not tuple or len(reg) != LANES:
                raise InvalidIR("expected eight words per WGMMA register")
            for value in reg:
                integer(value, "WGMMA register word", 0, U32)

    @classmethod
    def clear(cls, instruction: Instruction):
        if type(instruction) is not Instruction:
            raise InvalidIR("expected a WGMMA instruction")
        return cls(0, ((0,)*LANES,)*instruction.accumulators)

    def word(self, lane: int, register: int):
        integer(lane, "WGMMA lane", 0, LANES-1)
        integer(register, "WGMMA FPR", self.first, self.first+len(self.values)-1)
        return self.values[register-self.first][lane]

    def describe(self, lane: int | None = None):
        lanes = range(LANES) if lane is None else (integer(lane, "WGMMA lane", 0, LANES-1),)
        return {
            f"f{self.first+i}": [f"0x{reg[index]:08x}" for index in lanes]
            for i, reg in enumerate(self.values)
        }


@dataclass(frozen=True, slots=True)
class Payload:
    refill: Refill
    words: tuple[int, ...]

    def __post_init__(self):
        if (type(self.refill) is not Refill or type(self.words) is not tuple
                or len(self.words) != len(self.refill.bytes)):
            raise InvalidIR("WGMMA tile-buffer payload size mismatch")
        for word in self.words:
            integer(word, "WGMMA tile-buffer word", 0, U32)

    def lookup(self, op: MicroOp, line: int):
        """Decode the descriptor a second time from its packed register bits."""
        record = self.refill
        if not record.start <= op.ordinal < record.stop:
            raise InvalidIR("WGMMA tile buffer is not resident for this micro-op")
        width = ROWS if record.role is Role.A else op.instruction.accumulators
        descriptor = record.descriptor.decode(record.descriptor.word)
        values = []
        for group in (op.group, op.group+1):
            byte = descriptor.address(line, group, width)
            try:
                values.append(self.words[record.bytes.index(byte)])
            except ValueError as exc:
                raise InvalidIR("missing WGMMA tile-buffer word") from exc
        return tuple(values)

    def describe(self):
        return {**self.refill.describe(), "contents": [f"0x{word:08x}" for word in self.words]}


@dataclass(frozen=True, slots=True)
class Inputs:
    fetch: Fetch
    registers: Registers | None
    payloads: tuple[Payload, ...]

    def __post_init__(self):
        if type(self.fetch) is not Fetch or type(self.payloads) is not tuple:
            raise InvalidIR("expected a WGMMA fetch and tile-buffer images")
        if self.instruction.register_left:
            if (type(self.registers) is not Registers or self.registers.first != 24
                    or len(self.registers.values) != 4):
                raise InvalidIR("RS requires the four WGMMA source registers")
        elif self.registers is not None:
            raise InvalidIR("SS expects descriptor operands only")
        if (any(type(entry) is not Payload for entry in self.payloads)
                or tuple(entry.refill for entry in self.payloads) != tuple(self.fetch.stream())):
            raise InvalidIR("WGMMA tile buffers do not match the descriptor stream")

    @property
    def instruction(self):
        return self.fetch.storage.grid.instruction

    @classmethod
    def receive(cls, fetch: Fetch, registers: Registers | None, read: Callable[[Role, int], int]):
        payloads = []
        for refill in fetch.stream():
            words = tuple(read(refill.role, offset) for offset in refill.bytes)
            payloads.append(Payload(refill, words))
        return cls(fetch, registers, tuple(payloads))

    def left(self, op: MicroOp, row: int):
        if self.registers is None:
            raise InvalidIR("expected WGMMA RS registers")
        values = []
        for group in (op.group, op.group+1):
            lane, reg = self.instruction.input_register(row, group)
            if reg != op.left:
                raise InvalidIR("wrong RS source register for this micro-op")
            values.append(self.registers.word(lane, reg))
        return tuple(values)

    def stream(self):
        """Present only payloads resident at each micro-op, in the scheduled order."""
        resident = {}
        cursor = 0
        for op in self.instruction.micro_ops():
            while cursor < len(self.payloads) and self.payloads[cursor].refill.start == op.ordinal:
                data = self.payloads[cursor]
                resident[data.refill.role] = data
                cursor += 1
            a = {}
            for row in op.lines(Role.A):
                if self.registers is not None:
                    a[row] = self.left(op, row)
                else:
                    a[row] = resident[Role.A].lookup(op, row)
            b = {col: resident[Role.B].lookup(op, col) for col in op.lines(Role.B)}
            yield op, a, b
        if cursor != len(self.payloads):
            raise InvalidIR("unconsumed WGMMA tile buffers")

    def execute(self, prior: Registers, observer: Callable[[MicroOp, int, Dot], None] | None = None):
        """Run each 4×2 submatrix, forwarding accumulators to the second K half."""
        if type(prior) is not Registers or prior.first or len(prior.values) != self.instruction.accumulators:
            raise InvalidIR("WGMMA accumulator register count mismatch")
        working = list(prior.values)
        for op, a, b in self.stream():
            register = op.accumulator
            lanes = []
            for lane in range(LANES):
                row, column = self.instruction.result_position(lane, register)
                result = dot(self.instruction.kind, a[row], b[column], working[register][lane])
                if observer is not None:
                    observer(op, lane, result)
                lanes.append(result.word)
            working[register] = tuple(lanes)
        return Registers(0, tuple(working))


@dataclass(frozen=True, slots=True)
class Capture:
    tile: int
    inputs: Inputs
    prior: Registers
    result: Registers

    def describe(self, *, lane: int | None = None):
        fetch = self.inputs.fetch
        descriptors = {"x11": fetch.base(Role.B).describe()}
        registers = self.inputs.registers
        if not registers:
            descriptors["x10"] = fetch.base(Role.A).describe()
        return {
            "tile": self.tile,
            "step": fetch.step,
            "warp": fetch.warp,
            "lane": lane,
            "instruction": self.inputs.instruction.describe(),
            "descriptors": descriptors,
            "a_registers": registers.describe(lane) if registers else None,
            "prior": self.prior.describe(lane),
            "result": self.result.describe(lane),
            "refills": [p.describe() for p in self.inputs.payloads],
        }
