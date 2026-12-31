# SPDX-License-Identifier: Apache-2.0
"""Recover an affine iteration space for a typed dense matrix product."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Mapping

from ..ir import DType, Graph, InvalidIR, Node, TensorType
from ..ir.neural import matrix_dimensions
from ..ir.types import integer
from .affine import Access, Affine, Box, Interval


@dataclass(frozen=True, slots=True)
class Panel:
    """A 2D slice of a batched affine access in logical operand order."""

    access: Access
    row: str
    column: str
    row_stride: int = field(init=False)
    column_stride: int = field(init=False)

    def __post_init__(self):
        if type(self.access) is not Access or (self.row, self.column) not in (("m", "k"), ("k", "n")):
            raise InvalidIR("expected a left or right matrix panel")
        offset = self.access.offset
        object.__setattr__(self, "row_stride", offset.coefficient(self.row))
        object.__setattr__(self, "column_stride", offset.coefficient(self.column))

    @property
    def contiguous_rows(self) -> bool:
        """Whether adjacent threads should move down rows, holding the column fixed."""
        return bool(self.row_stride and (not self.column_stride or self.row_stride < self.column_stride))

    def element(self, row: int, column: int) -> int:
        return row * self.row_stride + column * self.column_stride

    def describe(self) -> dict:
        return {
            "axes": (self.row, self.column),
            "strides": (self.row_stride, self.column_stride),
            "contiguous_rows": self.contiguous_rows,
            "access": self.access.describe(),
        }


@dataclass(frozen=True, slots=True)
class Footprint:
    left: int
    right: int
    bias: int
    result: int

    @property
    def reads(self) -> int:
        return self.left + self.right + self.bias

    @property
    def total(self) -> int:
        return self.reads + self.result


@dataclass(frozen=True, slots=True)
class Contraction:
    """The reduction axis is k. All other loop axes index disjoint output elements."""

    operation: Node
    inputs: tuple[TensorType, ...]
    domain: Box = field(init=False)
    batch: tuple[int, ...] = field(init=False)
    batch_axes: tuple[str, ...] = field(init=False)
    left: Panel = field(init=False)
    right: Panel = field(init=False)
    bias: Access | None = field(init=False)
    result: Access = field(init=False)

    def __post_init__(self):
        op = self.operation
        if type(op) is not Node or op.kind != "matmul":
            raise InvalidIR("expected a matrix multiplication operation")
        if (type(self.inputs) is not tuple or len(self.inputs) != len(op.inputs)
                or not all(type(spec) is TensorType for spec in self.inputs)):
            raise InvalidIR("operand type list differs from the matrix product signature")
        arguments = dict(zip(op.inputs, self.inputs))
        if any(arguments[name] != spec for name, spec in zip(op.inputs, self.inputs)):
            raise InvalidIR("one matrix operand carries incompatible type declarations")
        op = op.checked(arguments)
        left, right = self.inputs[:2]
        ta = op.options["transpose_a"]
        tb = op.options["transpose_b"]
        batch, m, k, n = matrix_dimensions(left, right, ta, tb)
        axes = tuple(f"b{i}" for i in range(len(batch)))
        domain = Box.of({**dict(zip(axes, batch)), "m": m, "n": n, "k": k})
        lhs = Access.broadcast(left, domain, axes + (("k", "m") if ta else ("m", "k")))
        rhs = Access.broadcast(right, domain, axes + (("n", "k") if tb else ("k", "n")))
        parallel = axes + ("m", "n")
        output = Access(op.type, tuple(Affine.variable(name) for name in parallel))
        bias = None if len(self.inputs) == 2 else Access.broadcast(self.inputs[2], domain, parallel)
        lhs.verify(domain)
        rhs.verify(domain)
        if bias is not None:
            bias.verify(domain)
        if not output.covers(domain.project(parallel)):
            raise InvalidIR("parallel iteration does not cover the output exactly once")
        object.__setattr__(self, "operation", op)
        object.__setattr__(self, "domain", domain)
        object.__setattr__(self, "batch", batch)
        object.__setattr__(self, "batch_axes", axes)
        object.__setattr__(self, "left", Panel(lhs, "m", "k"))
        object.__setattr__(self, "right", Panel(rhs, "k", "n"))
        object.__setattr__(self, "bias", bias)
        object.__setattr__(self, "result", output)

    @classmethod
    def from_graph(cls, graph: Graph, name: str) -> Contraction:
        operation = graph.values.get(name)
        if type(operation) is not Node or operation.kind != "matmul":
            raise InvalidIR(f"{name}: no matrix product definition")
        return cls(operation, tuple(graph.types[key] for key in operation.inputs))

    @property
    def batches(self) -> int:
        return math.prod(self.batch)

    @property
    def m(self) -> int:
        return self.domain["m"].extent

    @property
    def n(self) -> int:
        return self.domain["n"].extent

    @property
    def k(self) -> int:
        return self.domain["k"].extent

    @property
    def operand_dtype(self) -> DType:
        return self.inputs[0].dtype

    @property
    def accumulator(self) -> DType:
        return self.operation.type.dtype

    @property
    def macs(self) -> int:
        return self.domain.elements

    def batch_point(self, index: int) -> dict[str, int]:
        index = integer(index, "flat batch", 0, self.batches - 1)
        coords = []
        for extent in reversed(self.batch):
            index, digit = divmod(index, extent)
            coords.append(digit)
        return dict(zip(self.batch_axes, reversed(coords)))

    def batch_number(self, point: Mapping[str, int]) -> int:
        index = 0
        for axis, extent in zip(self.batch_axes, self.batch):
            if axis not in point:
                raise InvalidIR(f"missing batch coordinate {axis}")
            index = index * extent + integer(point[axis], axis, 0, extent - 1)
        return index

    def window(self, batch: int, row: int, column: int, inner: int,
               rows: int, columns: int, depth: int) -> Box:
        """Clip the logical domain to one (possibly ragged) contraction tile."""
        coords = self.batch_point(batch)
        origin = {**coords, "m": row, "n": column, "k": inner}
        self.domain.validate(origin)
        extent = {**dict.fromkeys(self.batch_axes, 1), "m": rows, "n": columns, "k": depth}
        result = self.domain.clipped(origin, extent)
        if result is None:
            raise InvalidIR("empty contraction tile")
        return result

    def footprint(self, box: Box | None = None) -> Footprint:
        """Count distinct bytes per operand. Repeated SSA operands count as separate reads."""
        domain = self.domain if box is None else box
        if set(domain.variables) != set(self.domain.variables):
            raise InvalidIR("expected the contraction iteration variables")
        for name, interval in domain.axes:
            if not self.domain[name].contains(interval):
                raise InvalidIR("tile exceeds the contraction domain")
        return Footprint(self.left.access.footprint(domain), self.right.access.footprint(domain),
                         self.bias.footprint(domain) if self.bias else 0, self.result.footprint(domain))

    def address_envelopes(self, box: Box) -> dict[str, Interval]:
        result = {
            "a": self.left.access.byte_interval(box),
            "b": self.right.access.byte_interval(box),
            "c": self.result.byte_interval(box),
        }
        if self.bias:
            result["bias"] = self.bias.byte_interval(box)
        return result

    def describe(self) -> dict:
        return {
            "name": self.operation.name,
            "domain": self.domain.describe(),
            "macs": self.macs,
            "left": self.left.describe(),
            "right": self.right.describe(),
            "bias": self.bias.describe() if self.bias else None,
            "activation": self.operation.options["activation"],
            "result": self.result.describe(),
        }
