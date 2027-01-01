# SPDX-License-Identifier: Apache-2.0
"""TensorIR dimensions and row ordering for cooperative fold programs."""

from __future__ import annotations

from dataclasses import dataclass
import math

from ..ir import DType, InvalidIR, Node, TensorType
from ..ir.codec import type_record
from ..ir.types import integer


EXTREMA = frozenset(("min", "max"))
INDEXED = frozenset(("argmin", "argmax", "topk_indices"))
SELECTION = EXTREMA | INDEXED
LOGICAL = frozenset(("all", "any"))
SUMMATION = frozenset(("sum", "mean", "variance"))
SUPPORTED = SELECTION | LOGICAL | SUMMATION
_LIMIT = (1 << 31)-1


def _coordinates(shape, ordinal):
    result = []
    for size in reversed(shape):
        ordinal, axis = divmod(ordinal, size)
        result.append(axis)
    if ordinal:
        raise InvalidIR("reduction coordinate outside tensor")
    return tuple(reversed(result))


def _linear(shape, index):
    if type(index) is not tuple or len(index) != len(shape):
        raise InvalidIR("expected an index for every tensor dimension")
    n = 0
    for value, size in zip(index, shape, strict=True):
        n = n*size + integer(value, "tensor coordinate", 0, size-1)
    return n


def _physical(spec, index):
    return sum(coordinate * stride for coordinate, stride in zip(index, spec.strides, strict=True))


@dataclass(frozen=True, slots=True)
class Problem:
    """One materialized reduction. Row ordinals always exclude reduced axes."""

    operation: Node
    source: TensorType

    def __post_init__(self):
        node = self.operation
        if (type(node) is not Node or type(self.source) is not TensorType
                or node.kind not in SUPPORTED or len(node.inputs) != 1
                or node != node.checked({node.inputs[0]: self.source})):
            raise InvalidIR("expected a typed reduction, index selection or top-k operation")
        integer(self.source.numel, "reduction element count", 1, _LIMIT)
        if self.width*self.rows != self.source.numel or self.columns*self.rows != node.type.numel:
            raise InvalidIR("inconsistent reduction domain")

    @property
    def kind(self):
        return self.operation.kind

    @property
    def output(self):
        return self.operation.type

    @property
    def axes(self):
        opts = self.operation.options
        return (opts["axis"],) if self.kind in INDEXED else opts["axes"]

    @property
    def free(self):
        axes = self.axes
        return tuple(i for i in range(self.source.rank) if i not in axes)

    @property
    def window(self):
        return tuple(self.source.shape[i] for i in self.axes)

    @property
    def batch(self):
        return tuple(self.source.shape[i] for i in self.free)

    @property
    def rows(self):
        return math.prod(self.batch)

    @property
    def width(self):
        return math.prod(self.window)

    @property
    def columns(self):
        """Number of output elements per independent reduction domain."""
        return self.operation.options["k"] if self.kind == "topk_indices" else 1

    @property
    def passes(self):
        return 2 if self.kind == "variance" else self.columns

    @property
    def adjustment(self):
        return self.operation.options["correction"] if self.kind == "variance" else 0

    @property
    def largest(self):
        if self.kind == "topk_indices":
            return self.operation.options["largest"]
        if self.kind not in SELECTION:
            raise InvalidIR("no candidate order for this reduction")
        return self.kind in ("max", "argmax")

    @property
    def stable_first(self):
        """Index operations select the first occurrence. Value extrema keep the last equal value."""
        return self.kind in INDEXED

    @property
    def checked_store(self):
        return self.kind == "sum" and self.output.dtype is DType.I32

    @property
    def floating_sum(self):
        return self.kind in SUMMATION and self.source.dtype.floating

    def input_index(self, row, position):
        integer(row, "reduction row", 0, self.rows-1)
        integer(position, "position in reduction", 0, self.width-1)
        index = [0]*self.source.rank
        for i, value in zip(self.free, _coordinates(self.batch, row), strict=True):
            index[i] = value
        for i, value in zip(self.axes, _coordinates(self.window, position), strict=True):
            index[i] = value
        return tuple(index)

    def input_offset(self, row, position):
        """Return a physical element offset, before arena byte scaling."""
        return _physical(self.source, self.input_index(row, position))

    def locate(self, index):
        """Invert the two ordinals without assuming a dense suffix reduction."""
        _linear(self.source.shape, index)
        row = _linear(self.batch, tuple(index[i] for i in self.free))
        position = _linear(self.window, tuple(index[i] for i in self.axes))
        return row, position

    def output_index(self, row, column=0):
        integer(row, "reduction row", 0, self.rows-1)
        integer(column, "selected rank", 0, self.columns-1)
        if self.kind != "topk_indices":
            return _coordinates(self.output.shape, row)
        axis, = self.axes
        free = _coordinates(self.batch, row)
        return (*free[:axis], column, *free[axis:])

    def output_offset(self, row, column=0):
        return _physical(self.output, self.output_index(row, column))

    def describe(self):
        return {
            "operator": self.kind, "source": type_record(self.source), "output": type_record(self.output),
            "axes": self.axes, "free_axes": self.free, "rows": self.rows, "width": self.width,
            "columns": self.columns, "passes": self.passes,
            **({"largest": self.largest, "first_on_tie": self.stable_first} if self.kind in SELECTION else {}),
            **({"correction": self.adjustment} if self.kind == "variance" else {}),
        }
