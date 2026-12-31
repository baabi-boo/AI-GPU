# SPDX-License-Identifier: Apache-2.0
"""Constrain the RV64 floating register bank at a dense WMMA instruction boundary."""

from __future__ import annotations

from dataclasses import dataclass

from ..ir import InvalidIR
from ..ir.types import integer
from .matrix import MatrixInstruction, Role, WORDS


@dataclass(frozen=True, slots=True)
class Bank:
    role: Role
    value: int

    def __post_init__(self):
        if type(self.role) is not Role:
            raise InvalidIR("invalid matrix operand")
        integer(self.value, "operand SSA number", 0, 63)

    def name(self, logical: int) -> str:
        return f"v{self.value}_{integer(logical, 'operand word', 0, WORDS - 1)}"

    def variable(self, physical: int) -> str:
        return f"reg_{self.role.value}_{physical}"

    def inputs(self) -> tuple[str, ...]:
        result = []
        for physical in self.role.registers:
            variable = self.variable(physical)
            source = self.name(self.role.logical(physical))
            result.append(f'register float {variable} __asm__("f{physical}") = {source};')
        return tuple(result)

    def constraints(self) -> str:
        constraint = "+f" if self.role is Role.C else "f"
        return ", ".join(f'"{constraint}"({self.variable(n)})' for n in self.role.registers)


@dataclass(frozen=True, slots=True)
class Inline:
    instruction: MatrixInstruction
    left: Bank
    right: Bank
    accumulator: Bank
    result: Bank

    def __post_init__(self):
        if type(self.instruction) is not MatrixInstruction:
            raise InvalidIR("expected a checked matrix instruction")
        banks = (self.left, self.right, self.accumulator, self.result)
        expected = (Role.A, Role.B, Role.C, Role.C)
        if any(type(b) is not Bank or b.role is not role for b, role in zip(banks, expected)):
            raise InvalidIR("incorrect WMMA source or destination register group")
        if len({b.value for b in banks}) != len(banks):
            raise InvalidIR("aliased matrix SSA values")

    def compile(self) -> tuple[str, ...]:
        c, a, b = self.accumulator, self.left, self.right
        code = [*c.inputs(), *a.inputs(), *b.inputs()]
        # The two input groups are live-in and consumed by one instruction.
        # The accumulator is explicitly read/write in the same eight FPRs.
        code.extend((
            f'__asm__ volatile ("{self.instruction.asm}"',
            f"  : {c.constraints()}",
            f"  : {a.constraints()},",
            f"    {b.constraints()});",
        ))
        for logical in range(WORDS):
            name = self.result.name(logical)
            register = c.variable(Role.C.physical(logical))
            code.append(f"const float {name} = {register};")
        return tuple(code)


def guards(instruction: MatrixInstruction) -> tuple[str, ...]:
    return (
        "#if !defined(VX_CFG_EXT_TCU_ENABLE) || VX_CFG_NUM_THREADS != 8",
        '#error "This dense WMMA program requires an eight-lane Vortex tensor core"',
        "#endif",
        f"#ifndef {instruction.kind.capability}",
        f'#error "TCU lacks support for {instruction.kind.value}"',
        "#endif",
    )
