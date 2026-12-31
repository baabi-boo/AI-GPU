# SPDX-License-Identifier: Apache-2.0
"""Typed source coordinates for packed byte planes, scale groups and FP32 destinations."""

from __future__ import annotations

from dataclasses import dataclass, field
import math

from ..ir import InvalidIR, Node, TensorType
from ..ir.types import integer
from ..lowp.geometry import Blocks, Dot
from ..rv64x.matrix import Role
from .instruction import Instruction


def expand_batch(ordinal: int, shape: tuple[int, ...]):
    index = integer(ordinal, "batch ordinal", 0, math.prod(shape)-1)
    result = []
    for size in reversed(shape):
        index, value = divmod(index, size)
        result.append(value)
    return tuple(reversed(result))


def ordinal(batch: tuple[int, ...], shape: tuple[int, ...]):
    if type(batch) is not tuple or len(batch) != len(shape):
        raise InvalidIR("unexpected batch rank")
    result = 0
    for digit, size in zip(batch, shape, strict=True):
        result = result * size + integer(digit, "batch coordinate", 0, size-1)
    return result


@dataclass(frozen=True, slots=True)
class Strides:
    """Offsets in bytes, mapping the broadcast product to one source plane."""

    batch: tuple[int, ...]
    line: int
    contracted: int

    def offset(self, batch: tuple[int, ...], line: int, k: int):
        start = sum(x*s for x, s in zip(batch, self.batch, strict=True))
        return start + self.line * line + self.contracted * k


@dataclass(frozen=True, slots=True)
class Operand:
    role: Role
    values: TensorType
    scales: TensorType
    blocks: Blocks
    batch: tuple[int, ...]

    def __post_init__(self):
        if type(self.role) is not Role or self.role is Role.C:
            raise InvalidIR("an MX operand is either A or B")
        self.blocks.check_values(self.values)
        self.blocks.check_scales(self.scales)
        if len(self.blocks.shape) < 2 or self.blocks.axis < len(self.blocks.shape)-2:
            raise InvalidIR("MX contraction must use the last or penultimate axis")
        self.values.broadcast_strides((*self.batch, *self.values.shape[-2:]))
        self.scales.broadcast_strides((*self.batch, *self.scales.shape[-2:]))

    @property
    def port(self):
        return 0 if self.role is Role.A else 2

    @property
    def axis(self):
        return "m" if self.role is Role.A else "n"

    @property
    def lines(self):
        return self.blocks.outer[-1]

    @property
    def k_last(self):
        return self.blocks.axis == len(self.blocks.shape) - 1

    @property
    def data_strides(self):
        offsets = self.values.broadcast_strides((*self.batch, *self.values.shape[-2:]))
        line, k = offsets[-2:]
        if not self.k_last:
            line, k = k, line
        return Strides(offsets[:-2], line, k)

    @property
    def scale_strides(self):
        offsets = self.scales.broadcast_strides((*self.batch, *self.scales.shape[-2:]))
        return Strides(offsets[:-2], *offsets[-2:])

    @property
    def whole_words(self):
        steps = self.data_strides
        return steps.contracted == 1 and steps.line % 4 == 0 and self.blocks.width % 4 == 0

    def _outer(self, batch, line):
        ordinal(batch, self.batch)
        integer(line, "matrix line", 0, self.lines-1)
        source = self.blocks.shape[:-2]
        skip = len(self.batch)-len(source)
        return tuple(0 if extent == 1 else value for value, extent in zip(batch[skip:], source, strict=True))

    def value_offset(self, batch: tuple[int, ...], line: int, byte: int) -> int:
        outer = self._outer(batch, line)
        integer(byte, "K byte", 0, self.blocks.width-1)
        final = (line, byte) if self.k_last else (byte, line)
        return self.values.byte_offset((*outer, *final))

    def scale_offset(self, batch: tuple[int, ...], line: int, group: int) -> int:
        outer = self._outer(batch, line)
        integer(group, "K group", 0, self.blocks.groups-1)
        return self.scales.byte_offset((*outer, line, group))

    def describe(self):
        from dataclasses import asdict

        return {
            "operand": self.role.value,
            "lines": self.lines,
            "axis": self.axis,
            "encoding": self.blocks.describe(),
            "values": asdict(self.data_strides),
            "scales": asdict(self.scale_strides),
            "whole_word_addressing": self.whole_words,
        }


@dataclass(frozen=True, slots=True)
class Problem:
    operation: Node
    inputs: tuple[TensorType, ...]
    dot: Dot = field(init=False)
    instruction: Instruction = field(init=False)
    left: Operand = field(init=False)
    right: Operand = field(init=False)

    def __post_init__(self):
        node = self.operation
        if type(node) is not Node or node.kind != "dot_scaled" or len(node.inputs) != 4:
            raise InvalidIR("expected a scaled TensorIR contraction")
        if (type(self.inputs) is not tuple or len(self.inputs) != 4
                or any(type(spec) is not TensorType for spec in self.inputs)):
            raise InvalidIR("expected four packed tensor types")
        bindings = dict(zip(node.inputs, self.inputs, strict=True))
        if tuple(bindings[name] for name in node.inputs) != self.inputs or node.checked(bindings) != node:
            raise InvalidIR("scaled contraction must carry canonical shapes and attributes")
        problem = Dot.infer(*self.inputs, **node.options)
        if problem.lhs.format is not problem.rhs.format:
            raise InvalidIR(f"{node.name}: MX WMMA requires identical left and right formats")
        instruction = Instruction(problem.lhs.format)
        left = Operand(Role.A, self.inputs[0], self.inputs[1], problem.lhs, problem.batch)
        right = Operand(Role.B, self.inputs[2], self.inputs[3], problem.rhs, problem.batch)
        object.__setattr__(self, "dot", problem)
        object.__setattr__(self, "instruction", instruction)
        object.__setattr__(self, "left", left)
        object.__setattr__(self, "right", right)

    def operand(self, role: Role):
        if role is Role.A:
            return self.left
        if role is Role.B:
            return self.right
        raise InvalidIR("expected an MX source operand")

    @property
    def m(self):
        return self.dot.rows

    @property
    def n(self):
        return self.dot.cols

    @property
    def k(self):
        return self.dot.length

    @property
    def batch(self):
        return self.dot.batch

    @property
    def batch_axes(self):
        return tuple(f"b{i}" for i in range(len(self.batch)))

    @property
    def batches(self):
        return math.prod(self.batch)

    @property
    def products(self):
        return self.batches * self.m * self.n * self.k

    def describe(self):
        return {
            "name": self.operation.name,
            "batch": self.batch,
            "m": self.m,
            "n": self.n,
            "k": self.k,
            "logical_products": self.products,
            "left": self.left.describe(),
            "right": self.right.describe(),
            "instruction": self.instruction.describe(),
        }
