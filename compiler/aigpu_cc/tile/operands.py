# SPDX-License-Identifier: Apache-2.0
"""Aligned tensor base addresses for typed programs with varying operand lists."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from ..ir import InvalidIR
from ..ir.types import MAX_ADDRESS, integer


@dataclass(frozen=True, slots=True)
class Addresses:
    inputs: tuple[int, ...]
    result: int

    def verify(self, program):
        p = program.problem
        if type(self.inputs) is not tuple or len(self.inputs) != len(p.inputs):
            raise InvalidIR("tensor base count mismatch")
        bound = {}
        for name, spec, offset in zip((*p.operation.inputs, p.operation.name),
                                      (*p.inputs, p.operation.type), (*self.inputs, self.result)):
            integer(offset, f"base of {name}", 0, MAX_ADDRESS-spec.nbytes+1)
            if offset % spec.dtype.bytes:
                raise InvalidIR(f"misaligned tensor operand {name}")
            if bound.setdefault(name, offset) != offset:
                raise InvalidIR(f"inconsistent repeated operand {name}")
        return self

    @classmethod
    def bind(cls, program, addresses: Mapping[str, int]):
        p = program.problem
        if not isinstance(addresses, Mapping):
            raise InvalidIR("expected named tensor addresses")
        try:
            values = tuple(addresses[k] for k in p.operation.inputs)
            output = addresses[p.operation.name]
        except KeyError as exc:
            raise InvalidIR(f"missing tensor address for {exc.args[0]}") from exc
        return cls(values, output).verify(program)

    @classmethod
    def dense(cls, program):
        p = program.problem
        cursor = 0
        addresses = {}
        for name, spec in zip((*p.operation.inputs, p.operation.name), (*p.inputs, p.operation.type)):
            if name in addresses:
                continue
            addresses[name] = cursor
            cursor = (cursor+spec.nbytes+63) & -64
        return cls.bind(program, addresses)
