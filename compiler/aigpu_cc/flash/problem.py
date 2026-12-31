# SPDX-License-Identifier: Apache-2.0
"""Logical grouped-query attention domains, mask intervals and physical byte offsets."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Mapping

from ..ir import DType, Graph, InvalidIR, Node, Tensor, TensorType, infer
from ..ir.codec import type_record
from ..ir.types import integer


class Operand(str, Enum):
    QUERY = "q"
    KEY = "k"
    VALUE = "v"
    MASK = "mask"
    OUTPUT = "output"


@dataclass(frozen=True, slots=True)
class Row:
    batch: int
    head: int
    query: int

    def point(self, channel: int):
        return self.batch, self.head, self.query, channel


@dataclass(frozen=True, slots=True)
class Interval:
    """Half-open key indices after structural masking but before the mask operand."""

    center: int
    start: int
    stop: int

    def __contains__(self, key: int):
        return self.start <= key < self.stop

    @property
    def length(self):
        return self.stop-self.start

    def describe(self):
        return {**asdict(self), "length": self.length}


def _sum_ramp(rows: int, offset: int, columns: int):
    """Sum clamp(query + offset, 0, columns) over [0, rows)."""
    low = min(rows, max(0, -offset))
    high = min(rows, max(0, columns-offset))
    ramp = (low+high-1 + 2*offset)*(high-low)//2
    return ramp + columns*(rows-high)


@dataclass(frozen=True, slots=True)
class Problem:
    operation: Node
    inputs: tuple[TensorType, ...]

    def __post_init__(self):
        if type(self.operation) is not Node or self.operation.kind != "attention":
            raise InvalidIR("expected a TensorIR attention node")
        if (type(self.inputs) is not tuple or len(self.inputs) != len(self.operation.inputs)
                or any(type(spec) is not TensorType for spec in self.inputs)):
            raise InvalidIR("expected attention input types in source order")
        dtype, attrs = infer("attention", self.inputs, self.operation.attrs)
        if dtype != self.operation.type or attrs != self.operation.attrs:
            raise InvalidIR("attention type or attributes differ from inference")
        bindings = {}
        for name, spec in zip(self.operation.inputs, self.inputs, strict=True):
            if bindings.setdefault(name, spec) != spec:
                raise InvalidIR("inconsistent types for repeated attention operands")

    @classmethod
    def from_graph(cls, graph: Graph, name: str):
        if type(graph) is not Graph or type(name) is not str or name not in graph.values:
            raise InvalidIR("expected an attention result name")
        node = graph.values[name]
        if type(node) is not Node:
            raise InvalidIR("attention must be a computed result")
        return cls(node, tuple(graph.types[key] for key in node.inputs))

    @property
    def dtype(self):
        return self.inputs[0].dtype

    @property
    def batch(self):
        return self.inputs[0].shape[0]

    @property
    def heads(self):
        return self.inputs[0].shape[1]

    @property
    def queries(self):
        return self.inputs[0].shape[2]

    @property
    def width(self):
        return self.inputs[0].shape[3]

    @property
    def kv_heads(self):
        return self.inputs[1].shape[1]

    @property
    def group(self):
        return self.heads//self.kv_heads

    @property
    def keys(self):
        return self.inputs[1].shape[2]

    @property
    def channels(self):
        return self.inputs[2].shape[3]

    @property
    def mask(self):
        return self.inputs[3] if len(self.inputs) > 3 else None

    @property
    def mask_kind(self):
        if not self.mask:
            return "none"
        return "boolean" if self.mask.dtype == DType.BOOL else "additive"

    @property
    def rows(self):
        return self.batch*self.heads*self.queries

    @property
    def score_shape(self):
        return self.batch, self.heads, self.queries, self.keys

    @property
    def align(self):
        return self.keys - self.queries

    @property
    def left(self):
        return self.operation.options["window_left"]

    @property
    def right(self):
        return 0 if self.operation.options["causal"] else self.operation.options["window_right"]

    @property
    def scale(self):
        return self.operation.options["scale"]

    @property
    def allow_empty(self):
        return self.operation.options.get("empty", "zero") == "zero"

    def interval(self, query: int):
        center = integer(query, "query index", 0, self.queries-1) + self.align
        start = 0 if self.left < 0 else max(0, center-self.left)
        stop = self.keys if self.right < 0 else min(self.keys, max(0, center+self.right+1))
        return Interval(center, start, stop)

    @property
    def active_scores(self):
        """Structurally permitted scores, without reading a data-dependent mask."""
        starts = 0 if self.left < 0 else _sum_ramp(self.queries, self.align-self.left, self.keys)
        stops = self.queries*self.keys if self.right < 0 else _sum_ramp(
            self.queries, self.align+self.right+1, self.keys)
        return self.batch*self.heads*(stops-starts)

    def row(self, index: int):
        group, query = divmod(integer(index, "attention row", 0, self.rows-1), self.queries)
        batch, head = divmod(group, self.heads)
        return Row(batch, head, query)

    def number(self, row: Row):
        if type(row) is not Row:
            raise InvalidIR("expected an attention row")
        integer(row.batch, "attention batch", 0, self.batch-1)
        integer(row.head, "attention head", 0, self.heads-1)
        integer(row.query, "attention query", 0, self.queries-1)
        return (row.batch*self.heads+row.head)*self.queries+row.query

    def spec(self, operand: Operand):
        if type(operand) is not Operand:
            raise InvalidIR("invalid attention tensor index")
        if operand is Operand.OUTPUT:
            return self.operation.type
        if operand is Operand.MASK and not self.mask:
            raise InvalidIR("no attention mask operand")
        return self.inputs[tuple(Operand).index(operand)]

    def name(self, operand: Operand):
        self.spec(operand)
        if operand is Operand.OUTPUT:
            return self.operation.name
        return self.operation.inputs[tuple(Operand).index(operand)]

    def strides(self, operand: Operand):
        spec = self.spec(operand)
        if operand is Operand.MASK:
            return spec.broadcast_strides(self.score_shape)
        return spec.strides

    def offset(self, operand: Operand, position: tuple[int, int, int, int]):
        """Map an operand's own logical index to a byte, including mask broadcasts."""
        spec = self.spec(operand)
        shape = self.score_shape if operand is Operand.MASK else spec.shape
        if type(position) is not tuple or len(position) != 4:
            raise InvalidIR("expected four logical attention coordinates")
        strides = self.strides(operand)
        index = sum(integer(v, "attention coordinate", 0, extent-1)*stride
                    for v, extent, stride in zip(position, shape, strides, strict=True))
        return index*spec.dtype.bytes

    def arguments(self, inputs: Mapping[str, Tensor]):
        if not isinstance(inputs, Mapping) or set(inputs) != set(self.operation.inputs):
            raise InvalidIR("expected exactly the attention stage arguments")
        values = []
        for name, spec in zip(self.operation.inputs, self.inputs, strict=True):
            tensor = inputs[name]
            if type(tensor) is not Tensor or tensor.type != spec:
                raise InvalidIR(f"{name}: attention input type mismatch")
            values.append(tensor)
        return tuple(values)

    def describe(self):
        return {
            "node": self.operation.name,
            "inputs": [{"name": k, **type_record(t)} for k, t in zip(self.operation.inputs, self.inputs)],
            "result": type_record(self.operation.type),
            "score_shape": self.score_shape,
            "score_bytes_if_materialized": self.rows*self.keys*4,
            "scale": self.scale,
            "queries_per_kv_head": self.group,
            "mask_kind": self.mask_kind,
            "causal": self.operation.options["causal"],
            "window_left": self.left,
            "window_right": self.right,
            "allow_empty": self.allow_empty,
            "structurally_active_scores": self.active_scores,
        }
