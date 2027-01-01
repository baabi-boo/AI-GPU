# SPDX-License-Identifier: Apache-2.0
"""Logical scan rows, broadcast state and physical memory coordinates."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..ir import InvalidIR, Node, Tensor, TensorType
from ..ir.codec import type_record
from ..ir.types import MAX_DIM, integer


SUPPORTED = frozenset(("cumsum", "segmented_sum"))


def _offset(spec, shape, indices):
    strides = spec.broadcast_strides(shape)
    return spec.dtype.bytes * sum(i*s for i, s in zip(indices, strides, strict=True))


@dataclass(frozen=True, slots=True)
class Sample:
    """Byte offsets inside the operand buffers, before the arena allocation."""

    index: tuple[int, ...]
    row: int
    position: int
    step: int
    source: int
    head: int | None
    seed: int | None
    output: int

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Problem:
    """One row per tuple of free coordinates. Steps are always in execution order."""

    operation: Node
    inputs: tuple[TensorType, ...]

    def __post_init__(self):
        op = self.operation
        if (type(op) is not Node or op.kind not in SUPPORTED or type(self.inputs) is not tuple
                or len(self.inputs) != len(op.inputs) or any(type(t) is not TensorType for t in self.inputs)):
            raise InvalidIR("expected a typed cumulative or segmented sum")
        table = dict(zip(op.inputs, self.inputs, strict=True))
        if op.checked(table) != op or tuple(map(table.get, op.inputs)) != self.inputs:
            raise InvalidIR("inconsistent scan operation types")
        integer(self.source.numel, "scan elements", 1, MAX_DIM)

    @property
    def segmented(self):
        return self.operation.kind == "segmented_sum"

    @property
    def seeded(self):
        return len(self.inputs) == 3

    @property
    def source(self):
        return self.inputs[0]

    @property
    def output(self):
        return self.operation.type

    @property
    def axis(self):
        return self.operation.options["axis"]

    @property
    def reverse(self):
        return self.operation.options["reverse"]

    @property
    def exclusive(self):
        return self.operation.options["exclusive"]

    @property
    def width(self):
        return self.source.shape[self.axis]

    @property
    def batch(self):
        shape = self.source.shape
        return shape[:self.axis]+shape[self.axis+1:]

    @property
    def rows(self):
        return self.source.numel//self.width

    def validate(self, operands):
        if (type(operands) is not tuple or any(type(v) is not Tensor for v in operands)
                or tuple(t.type for t in operands) != self.inputs):
            raise InvalidIR("expected scan operands with their scheduled types")
        bound = dict(zip(self.operation.inputs, operands, strict=True))
        if tuple(map(bound.get, self.operation.inputs)) != operands:
            raise InvalidIR("conflicting bindings for a scan operand")

    def position(self, step):
        """Convert between traversal order and the corresponding absolute position."""
        integer(step, "scan position", 0, self.width-1)
        return self.width-1-step if self.reverse else step

    def logical(self, row, step):
        integer(row, "scan row", 0, self.rows-1)
        result = []
        for extent in reversed(self.batch):
            row, value = divmod(row, extent)
            result.append(value)
        free = tuple(reversed(result))
        return (*free[:self.axis], self.position(step), *free[self.axis:])

    def sample(self, index):
        if type(index) is not tuple:
            raise InvalidIR("expected a tuple of scan coordinates")
        source = self.source.byte_offset(index)
        outer = index[:self.axis]+index[self.axis+1:]
        row = 0
        for extent, point in zip(self.batch, outer, strict=True):
            row = row*extent+point
        position = index[self.axis]
        head = _offset(self.inputs[1], self.source.shape, index) if self.segmented else None
        seed = _offset(self.inputs[2], self.batch, outer) if self.seeded else None
        return Sample(index, row, position, self.position(position), source, head, seed,
                      self.output.byte_offset(index))

    def describe(self):
        return {
            "name": self.operation.name, "kind": self.operation.kind, "axis": self.axis,
            "shape": self.source.shape, "rows": self.rows, "width": self.width,
            "reverse": self.reverse, "exclusive": self.exclusive,
            "operands": [{"name": name, **type_record(spec)}
                         for name, spec in zip(self.operation.inputs, self.inputs, strict=True)],
            "output": type_record(self.output),
        }
