# SPDX-License-Identifier: Apache-2.0
"""Physical FP32 accumulator and MX source register images at a collective boundary."""

from __future__ import annotations

from dataclasses import dataclass

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import LANES, WORDS, MicroOp, Role, micro_operations
from .fedp import Reduction, fedp
from .grid import RESULT
from .instruction import METADATA_BYTES, Instruction


@dataclass(frozen=True, slots=True)
class Registers:
    """Raw 32-bit words ordered by (lane, physical FPR) within one operand."""

    role: Role
    words: tuple[int, ...]

    def __post_init__(self):
        if type(self.role) is not Role or type(self.words) is not tuple or len(self.words) != LANES*WORDS:
            raise InvalidIR("expected a complete MX FPR image")
        for value in self.words:
            integer(value, "FPR word", 0, 0xFFFFFFFF)

    @classmethod
    def clear(cls):
        return cls(Role.C, (0,)*(LANES*WORDS))

    def get(self, lane: int, physical: int):
        integer(lane, "MX lane", 0, LANES-1)
        first = self.role.first_register
        integer(physical, "MX physical register", first, first+WORDS-1)
        return self.words[lane*WORDS + physical-first]

    def describe(self, lane: int | None = None):
        lanes = range(LANES) if lane is None else (integer(lane, "MX lane", 0, LANES-1),)
        return [
            {"lane": i, "registers": {f"f{r}": f"0x{self.get(i, r):08x}" for r in self.role.registers}}
            for i in lanes
        ]


@dataclass(frozen=True, slots=True)
class InputBank:
    registers: Registers
    metadata: bytes
    address: int

    def __post_init__(self):
        if type(self.registers) is not Registers or self.registers.role is Role.C:
            raise InvalidIR("expected MX input registers")
        if type(self.metadata) is not bytes or len(self.metadata) != METADATA_BYTES:
            raise InvalidIR("expected a complete MX metadata fetch")
        if integer(self.address, "MX metadata address", 0, (1 << 14)-METADATA_BYTES) % METADATA_BYTES:
            raise InvalidIR("misaligned MX metadata address")

    def describe(self, lane: int | None = None):
        return {
            "address": self.address,
            "metadata": self.metadata.hex(),
            "values": self.registers.describe(lane),
        }


@dataclass(frozen=True, slots=True)
class Step:
    op: MicroOp
    lane: int
    left: tuple[int, int]
    right: tuple[int, int]
    scale_a: int
    scale_b: int
    prior: int
    reduction: Reduction

    @property
    def word(self):
        return self.reduction.rounding.word

    def describe(self):
        return {
            "op": self.op.describe(),
            "lane": self.lane,
            "left": [f"0x{word:08x}" for word in self.left],
            "right": [f"0x{word:08x}" for word in self.right],
            "scale_a": self.scale_a,
            "scale_b": self.scale_b,
            "prior": f"0x{self.prior:08x}",
            "reduction": self.reduction.describe(),
        }


@dataclass(frozen=True, slots=True)
class Warp:
    instruction: Instruction
    left: InputBank
    right: InputBank
    prior: Registers

    def __post_init__(self):
        if (type(self.instruction) is not Instruction or type(self.left) is not InputBank
                or type(self.right) is not InputBank or type(self.prior) is not Registers):
            raise InvalidIR("expected checked MX physical sources")
        if (self.left.registers.role is not Role.A or self.right.registers.role is not Role.B
                or self.prior.role is not Role.C or self.left.address == self.right.address):
            raise InvalidIR("inconsistent MX physical source assignment")

    def _micro(self, op: MicroOp, lane: int, prior: int):
        left = tuple(self.left.registers.get(*op.source_a(lane, w)) for w in range(2))
        right = tuple(self.right.registers.get(*op.source_b(lane, w)) for w in range(2))
        row, col = op.destination(lane)
        first = op.k * self.instruction.scalar_slots * 2
        group = first // self.instruction.format.group
        sa = self.left.metadata[row*self.instruction.factors + group]
        sb = self.right.metadata[col*self.instruction.factors + group]
        reduction = fedp(self.instruction, left, right, sa, sb, prior)
        return Step(op, lane, left, right, sa, sb, prior, reduction)

    def inspect(self, row: int, column: int):
        """All four consecutive rounding boundaries affecting a single destination."""
        piece = RESULT.locate(row, column)
        word = self.prior.get(piece.lane, piece.physical)
        results = []
        for k in range(4):
            op = MicroOp(row//4, column//2, k)
            result = self._micro(op, piece.lane, word)
            results.append(result)
            word = result.word
        return tuple(results)

    def execute(self):
        output = list(self.prior.words)
        for op in micro_operations():
            for lane in range(LANES):
                index = lane*WORDS + op.c_register - Role.C.first_register
                output[index] = self._micro(op, lane, output[index]).word
        return Registers(Role.C, tuple(output))


@dataclass(frozen=True, slots=True)
class Capture:
    tile: int
    warp: int
    step: int
    operands: Warp
    result: Registers

    def describe(self, lane: int | None = None):
        return {
            "tile": self.tile,
            "warp": self.warp,
            "step": self.step,
            "instruction": self.operands.instruction.describe(),
            "left": self.operands.left.describe(lane),
            "right": self.operands.right.describe(lane),
            "prior": self.operands.prior.describe(lane),
            "result": self.result.describe(lane),
        }
