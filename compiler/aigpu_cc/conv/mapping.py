# SPDX-License-Identifier: Apache-2.0
"""Virtual matrices for forward convolution and both first derivatives.

The first operand is always dense on its logical axes. The second
indexes a sparse spatial receptive field. Only tile-local words ever
need to exist in the device implementation.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum

from ..ir import InvalidIR, Node, TensorType
from ..ir.types import integer
from ..rv64x.matrix import Role
from ..tile.contraction import Contraction
from .signature import Direction, Problem


class Order(str, Enum):
    """Fastest reduction coordinate within a direction-specific triple."""

    SPATIAL = "spatial"
    OUTER = "outer"


def _unravel(index, height, width):
    t, column = divmod(index, width)
    outer, row = divmod(t, height)
    return outer, row, column


def _flatten(i, j, k, height, width):
    return (i*height+j)*width+k


@dataclass(frozen=True, slots=True)
class Term:
    """One scalar triple product, including the original argument order."""

    group: int
    row: int
    column: int
    step: int
    result: tuple[int, ...]
    left: tuple[int, ...]
    right: tuple[int, ...] | None
    left_port: int
    output_byte: int
    left_byte: int
    right_byte: int | None

    @property
    def padding(self):
        return self.right is None

    def describe(self):
        return {**asdict(self), "right_port": 1-self.left_port, "padding": self.padding}


@dataclass(frozen=True, slots=True)
class Mapping:
    problem: Problem
    order: Order = Order.SPATIAL

    def __post_init__(self):
        if type(self.problem) is not Problem:
            raise InvalidIR("expected a convolution problem")
        try:
            object.__setattr__(self, "order", Order(self.order))
        except (TypeError, ValueError) as exc:
            raise InvalidIR("expected spatial or outer reduction order") from exc

    @property
    def reduction(self):
        p = self.problem
        if p.direction is Direction.FILTER:
            return p.batch, p.height.outputs, p.width.outputs
        return (p.filters if p.direction is Direction.DATA else p.channels,
                p.height.taps, p.width.taps)

    @property
    def axes(self):
        """Names in memory order, slowest first."""
        channels = "filter" if self.problem.direction is Direction.DATA else "channel"
        if self.problem.direction is Direction.FILTER:
            labels = ("batch", "output_row", "output_column")
        else:
            labels = (channels, "tap_row", "tap_column")
        return labels if self.order is Order.SPATIAL else (labels[1], labels[2], labels[0])

    def split(self, step):
        integer(step, "convolution step", 0, self.problem.k-1)
        extent, rows, cols = self.reduction
        if self.order is Order.SPATIAL:
            return _unravel(step, rows, cols)
        plane, outer = divmod(step, extent)
        return outer, *divmod(plane, cols)

    def combine(self, i, j, k):
        extent, rows, cols = self.reduction
        integer(i, "outer position", 0, extent-1)
        integer(j, "row", 0, rows-1)
        integer(k, "column", 0, cols-1)
        if self.order is Order.SPATIAL:
            return _flatten(i, j, k, rows, cols)
        return _flatten(j, k, i, cols, extent)

    @property
    def left_port(self):
        # Argument order is (x, w), (dy, w) or (x, dy) respectively.
        return 1

    def port(self, role):
        if role is Role.A:
            return self.left_port
        if role is Role.B:
            return 1-self.left_port
        raise InvalidIR("implicit source must be A or B")

    def _group(self, value):
        return integer(value, "channel group", 0, self.problem.groups-1)

    def left(self, group, row, step):
        """Map A[g,m,k] to OIHW weights or the incoming output gradient."""
        p = self.problem
        self._group(group)
        integer(row, "matrix row", 0, p.m-1)
        outer, i, j = self.split(step)
        if p.direction is Direction.FILTER:
            return outer, group*p.filters+row, i, j
        if p.direction is Direction.DATA:
            return group*p.filters+outer, row, i, j
        return group*p.filters+row, outer, i, j

    def right(self, group, column, step):
        """Map B[g,n,k] to NCHW, returning None for padding and stride holes."""
        p = self.problem
        self._group(group)
        integer(column, "matrix column", 0, p.n-1)
        outer, i, j = self.split(step)
        h, w = p.height, p.width
        if p.direction is Direction.DATA:
            batch, y, x = _unravel(column, h.length, w.length)
            row, col = h.output(y, i), w.output(x, j)
            channel = group*p.filters+outer
        else:
            if p.direction is Direction.FILTER:
                batch, y, x = outer, i, j
                outer, i, j = _unravel(column, h.taps, w.taps)
            else:
                batch, y, x = _unravel(column, h.outputs, w.outputs)
            row, col = h.input(y, i), w.input(x, j)
            channel = group*p.channels+outer
        return (batch, channel, row, col) if row is not None and col is not None else None

    def source(self, role, group, line, step):
        port = self.port(role)
        point = self.left(group, line, step) if role is Role.A else self.right(group, line, step)
        if point is not None:
            self.problem.inputs[port].byte_offset(point)
        return point

    def destination(self, group, row, column):
        p = self.problem
        self._group(group)
        integer(row, "matrix row", 0, p.m-1)
        integer(column, "matrix column", 0, p.n-1)
        height, width = p.operation.type.shape[-2:]
        outer, y, x = _unravel(column, height, width)
        channel = group*p.m+row
        if p.direction is Direction.FILTER:
            return channel, outer, y, x
        return outer, channel, y, x

    def cell(self, point):
        p = self.problem
        if type(point) is not tuple:
            raise InvalidIR("expected NCHW or OIHW output coordinates")
        spec = p.operation.type
        spec.byte_offset(point)
        outer, channel, y, x = point
        if p.direction is Direction.FILTER:
            outer, channel = channel, outer
        group, row = divmod(channel, p.m)
        return group, row, _flatten(outer, y, x, *spec.shape[-2:])

    def term(self, point, step):
        group, row, col = self.cell(point)
        left = self.left(group, row, step)
        right = self.right(group, col, step)
        p = self.problem
        return Term(group, row, col, step, point, left, right, self.left_port,
                    p.operation.type.byte_offset(point), p.inputs[self.left_port].byte_offset(left),
                    p.inputs[1-self.left_port].byte_offset(right) if right is not None else None)

    def virtual(self):
        """Describe the matrix iteration domain without allocating either virtual operand."""
        p = self.problem
        if not p.tcu:
            raise InvalidIR("implicit WMMA requires equal FP16, BF16 or I8 convolution operands")
        dtype = p.inputs[0].dtype
        # B uses column layout on its final axes when consecutive N
        # positions correspond to adjacent image columns. The scheduler
        # can then assign those lines to adjacent producers.
        order = "row" if p.direction is Direction.FILTER else "column"
        a = TensorType((p.groups, p.m, p.k), dtype)
        b = TensorType((p.groups, p.n, p.k), dtype, order)
        dest = TensorType((p.groups, p.m, p.n), p.operation.type.dtype)
        args = ("implicit_a", "implicit_b")
        inputs = (a, b)
        if p.bias:
            args += ("channel_bias",)
            inputs += (TensorType((p.groups, p.m, 1), p.bias.dtype),)
        op = Node("implicit_result", "matmul", args, dest,
                  dict(transpose_b=True, activation=p.activation)).checked(dict(zip(args, inputs)))
        return Contraction(op, inputs)

    def describe(self):
        p = self.problem
        left = p.groups*p.m*p.k
        right = p.groups*p.n*p.k
        return {
            "a": p.operation.inputs[self.left_port], "b": p.operation.inputs[1-self.left_port],
            "shape_a": [p.groups, p.m, p.k], "shape_b": [p.groups, p.n, p.k],
            "order": self.order.value, "depth_axes": self.axes,
            "logical_a_bytes": left*p.inputs[self.left_port].dtype.bytes,
            "logical_b_bytes": right*p.inputs[1-self.left_port].dtype.bytes,
            "zero_b_elements": right-p.valid_products//p.m, "materialized_activations_bytes": 0,
        }
