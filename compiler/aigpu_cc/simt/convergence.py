# SPDX-License-Identifier: Apache-2.0
"""Map structured collectives to whole-warp regions and unconditional CTA barriers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterator

from ..ir import InvalidIR
from .ir import Block, Opcode, Operation, Program, Region
from .workers import Group


class Work(str, Enum):
    INITIALIZE = "initialize"
    SYNCHRONIZE = "synchronize"
    COPY = "copy"
    MULTIPLY = "multiply"
    FINISH = "finish"


@dataclass(frozen=True, slots=True)
class Bundle:
    """A single whole-warp control predicate and the full instruction sequence it governs."""

    work: Work
    group: Group
    operations: tuple[Operation, ...]

    def __post_init__(self):
        if type(self.work) is not Work or type(self.group) is not Group:
            raise InvalidIR("invalid warp bundle")
        if (type(self.operations) is not tuple or not self.operations
                or any(type(op) is not Operation for op in self.operations)):
            raise InvalidIR("expected nonempty SIMT warp operations")
        codes = tuple(op.code for op in self.operations)
        if self.work is Work.MULTIPLY:
            loads = (Opcode.GLOBAL, Opcode.LOCAL)
            if len(codes) != 3 or codes[0] not in loads or codes[1] not in loads or codes[2] != Opcode.MMA:
                raise InvalidIR("the two fragment reads and matrix operation must remain converged")
        elif self.work is Work.FINISH:
            if codes[-1] != Opcode.STORE or Opcode.BARRIER in codes:
                raise InvalidIR("a masked output region cannot contain a CTA fence")
        else:
            single = {
                Work.INITIALIZE: Opcode.CLEAR,
                Work.SYNCHRONIZE: Opcode.BARRIER,
                Work.COPY: Opcode.PACK,
            }[self.work]
            if codes != (single,):
                raise InvalidIR("unexpected instruction in warp control bundle")

    def verify(self, program: Program):
        workers = program.allocation.workers
        if self.work is Work.SYNCHRONIZE:
            expected = workers.participants
        elif self.work is Work.COPY:
            expected = workers.job(self.operations[0].panel).writers
        else:
            expected = workers.consumers
        if self.group != expected:
            raise InvalidIR(f"incorrect warp mask for {self.work.value}")

    def describe(self) -> dict:
        return {
            "action": self.work.value,
            "group": self.group.describe(),
            "operations": [item.code.value for item in self.operations],
        }


def _bundles(program: Program, block: Block) -> Iterator[Bundle]:
    workers = program.allocation.workers
    if block.region is Region.END:
        yield Bundle(Work.FINISH, workers.consumers, block.instructions)
        return
    instructions = block.instructions
    index = 0
    while index < len(instructions):
        op = instructions[index]
        if op.code in (Opcode.GLOBAL, Opcode.LOCAL):
            yield Bundle(Work.MULTIPLY, workers.consumers, instructions[index:index + 3])
            index += 3
        elif op.code is Opcode.CLEAR:
            yield Bundle(Work.INITIALIZE, workers.consumers, (op,))
            index += 1
        elif op.code is Opcode.PACK:
            yield Bundle(Work.COPY, workers.job(op.panel).writers, (op,))
            index += 1
        elif op.code is Opcode.BARRIER:
            yield Bundle(Work.SYNCHRONIZE, workers.participants, (op,))
            index += 1
        else:
            raise InvalidIR("matrix fragment lies outside a complete warp collective")


@dataclass(frozen=True, slots=True)
class Schedule:
    begin: tuple[Bundle, ...]
    loop: tuple[Bundle, ...]
    end: tuple[Bundle, ...]

    def verify(self, program: Program):
        workers = program.allocation.workers
        for block, bundles in ((program.begin, self.begin), (program.loop, self.loop),
                               (program.end, self.end)):
            if type(bundles) is not tuple or any(type(bundle) is not Bundle for bundle in bundles):
                raise InvalidIR("invalid warp bundle list")
            flattened = tuple(op for bundle in bundles for op in bundle.operations)
            if block.instructions != flattened:
                raise InvalidIR("warp convergence scheduling reordered the SIMT program")
            for bundle in bundles:
                bundle.verify(program)
        # Each participating warp must encounter the same sequence of
        # barriers, including on the last reduction step and tile reuse.
        steps = program.grid.depth.count
        expected = program.selection.best.geometry
        reductions = 0
        for warp in workers.participants.warps:
            fences = 0
            outputs = 0
            matrices = 0
            clear = 0
            for commands, repeats in ((self.begin, 1), (self.loop, steps), (self.end, 1)):
                for bundle in commands:
                    if warp not in bundle.group.warps:
                        continue
                    if bundle.work is Work.SYNCHRONIZE:
                        fences += repeats
                    elif bundle.work is Work.MULTIPLY:
                        matrices += repeats
                    elif bundle.work is Work.INITIALIZE:
                        clear += repeats
                    elif bundle.work is Work.FINISH:
                        outputs += repeats
            consumes = int(warp in workers.consumers.warps)
            if clear != consumes or outputs != consumes or matrices != steps * consumes:
                raise InvalidIR("one warp skips a required matrix region")
            if fences * program.grid.tiles != expected.fences:
                raise InvalidIR("per-warp fence count differs from the CTA contract")
            reductions += matrices
        if reductions * program.grid.tiles != expected.reductions:
            raise InvalidIR("specialized warps issue the wrong number of matrix operations")

    def describe(self) -> dict:
        return {
            "begin": [b.describe() for b in self.begin],
            "loop": [b.describe() for b in self.loop],
            "end": [b.describe() for b in self.end],
        }


def converge(program: Program) -> Schedule:
    if type(program) is not Program:
        raise InvalidIR("expected a SIMT matrix program")
    result = Schedule(*(tuple(_bundles(program, block))
                        for block in (program.begin, program.loop, program.end)))
    result.verify(program)
    return result
