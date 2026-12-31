# SPDX-License-Identifier: Apache-2.0
"""Budgeted SSA emission for symbolic adjoints, with no opaque execution callbacks."""

from __future__ import annotations

from dataclasses import dataclass
import math

from ..ir import Constant, DType, Graph, Input, InvalidIR, Layout, Node, Tensor, TensorType, infer
from ..ir.attributes import freeze
from ..ir.graph import MAX_USES, MAX_VALUES
from ..ir.types import broadcast_shape
from ..reference import Limits
from .request import Policy


@dataclass(frozen=True, slots=True)
class Statistics:
    forward_nodes: int
    generated_nodes: int
    generated_uses: int
    generated_work: int
    peak_elements: int
    shared_expressions: int


class Emitter:
    def __init__(self, source: Graph, policy: Policy):
        self.source = source
        self.policy = policy
        self.types = dict(source.types)
        self.inputs = []
        self.constants = []
        self.nodes = []
        self._counter = 0
        self._cache = {}
        self._reused = 0
        self._uses = 0
        self._peak = 0
        self._work = 0
        self._source_uses = sum(len(node.inputs) for node in source.nodes)
        self._limits = Limits(max_elements=policy.max_elements, max_work=policy.max_work,
                              max_attention_scores=policy.max_scores)

    def _fresh(self, role):
        while True:
            candidate = f"ad_{role}_{self._counter}"
            self._counter += 1
            if candidate not in self.types:
                return candidate

    def type(self, key):
        if key not in self.types:
            raise InvalidIR(f"unresolved argument in reverse graph {key!r}")
        return self.types[key]

    def shape(self, key):
        return self.type(key).shape

    def _add(self, definition):
        if len(self.types) >= MAX_VALUES:
            raise InvalidIR("differentiation would exceed the TensorIR definition limit")
        spec = definition.type
        if spec.numel > self.policy.max_elements:
            raise InvalidIR(f"{definition.name}: generated value exceeds differentiation element limit")
        self.types[definition.name] = spec
        self._peak = max(self._peak, spec.numel)
        return definition.name

    def seed(self, spec: TensorType, role="seed"):
        item = Input(self._fresh(role), spec)
        key = self._add(item)
        self.inputs.append(item)
        return key

    def constant(self, value: Tensor):
        key = ("tensor", value)
        if key not in self._cache:
            item = Constant(self._fresh("constant"), value)
            self._cache[key] = self._add(item)
            self.constants.append(item)
        return self._cache[key]

    def op(self, kind, *inputs, distinct=False, **attributes):
        key = kind, inputs, freeze(attributes)
        if not distinct and key in self._cache:
            self._reused += 1
            return self._cache[key]
        if len(self.nodes) >= self.policy.max_nodes:
            raise InvalidIR("adjoint exceeds generated node limit")
        self._uses += len(inputs)
        if self._uses > self.policy.max_uses or self._source_uses+self._uses > MAX_USES:
            raise InvalidIR("adjoint exceeds generated operand limit")
        types = tuple(map(self.type, inputs))
        spec, canonical = infer(kind, types, key[2])
        item = Node(self._fresh(kind), kind, inputs, spec, canonical)
        self._work += self._limits.check_node(item, types)
        if self._work > self.policy.max_work:
            raise InvalidIR("adjoint exceeds aggregate generated work limit")
        name = self._add(item)
        self.nodes.append(item)
        if not distinct:
            self._cache[key] = name
        return name

    def fill(self, value, shape=(), dtype=DType.FP32):
        return self.op("fill", value=value, shape=shape, dtype=dtype)

    def negative_infinity(self):
        """Represent the masked softmax sentinel as typed data, never a nonfinite JSON number."""
        key = ("fp32_negative_infinity",)
        if key not in self._cache:
            value = Tensor.splat(TensorType((), DType.FP32), -math.inf)
            item = Constant(self._fresh("masked"), value)
            self._cache[key] = self._add(item)
            self.constants.append(item)
        return self._cache[key]

    def cast(self, key, dtype):
        if self.type(key).dtype is dtype:
            return key
        return self.op("cast", key, dtype=dtype)

    def wide(self, key):
        if not self.type(key).dtype.floating:
            raise InvalidIR(f"{key}: expected a real-valued operand")
        return self.cast(key, DType.FP32)

    def relayout(self, key, layout=Layout.ROW):
        if self.type(key).layout is layout:
            return key
        return self.op("relayout", key, layout=layout)

    def reshape(self, key, shape):
        if self.shape(key) == shape:
            return key
        return self.op("reshape", key, shape=shape)

    def transpose(self, key, axes):
        if axes == tuple(range(self.type(key).rank)):
            return key
        return self.op("transpose", key, axes=axes)

    def transpose_matrix(self, key):
        rank = self.type(key).rank
        if rank < 2:
            raise InvalidIR("cannot transpose a non-matrix gradient")
        return self.transpose(key, (*range(rank-2), rank-1, rank-2))

    def broadcast(self, key, shape):
        if self.shape(key) == shape:
            return key
        return self.op("broadcast", key, shape=shape)

    def reduce_to(self, key, shape):
        """Transpose an implicit broadcast and restore even zero-rank scalar arguments."""
        original = self.shape(key)
        if original == shape:
            return key
        if broadcast_shape(shape, original) != original:
            raise InvalidIR(f"cannot reduce adjoint {original} to operand {shape}")
        target = (1,)*(len(original)-len(shape))+shape
        axes = tuple(i for i, (a, b) in enumerate(zip(original, target, strict=True)) if a != b)
        if axes:
            key = self.op("sum", key, axes=axes, keepdims=True)
        return self.reshape(key, shape)

    def expand_reduced(self, key, shape, axes):
        collapsed = tuple(1 if i in axes else n for i, n in enumerate(shape))
        return self.broadcast(self.reshape(key, collapsed), shape)

    def cut(self, key, axis, start, stop, step=1):
        shape = self.shape(key)
        if start == 0 and stop == shape[axis] and step == 1:
            return key
        starts = [0]*len(shape)
        ends = list(shape)
        steps = [1]*len(shape)
        starts[axis], ends[axis], steps[axis] = start, stop, step
        return self.op("slice", key, starts=starts, ends=ends, steps=steps)

    def pad(self, key, before, after):
        if any(before) or any(after):
            return self.op("pad", key, before=before, after=after, value=0.)
        return key

    def axis(self, extent, rank, dimension):
        """Integer coordinate along one broadcastable logical axis."""
        key = self.op("arange", stop=extent)
        return self.reshape(key, (1,)*dimension+(extent,)+(1,)*(rank-dimension-1))

    def times(self, *items):
        value, *rest = items
        for item in rest:
            value = self.op("mul", value, item)
        return value

    def total(self, values):
        """Consume contributions in deterministic reverse-SSA order."""
        row = tuple(values)
        if not row:
            raise InvalidIR("cannot combine an empty derivative list")
        if self.policy.accumulation == "linear":
            result = row[0]
            for term in row[1:]:
                result = self.op("add", result, term)
            return result
        while len(row) > 1:
            pairs = tuple(self.op("add", row[i], row[i+1]) for i in range(0, len(row)-1, 2))
            row = pairs+(row[-1],) if len(row) % 2 else pairs
        return row[0]

    def with_product_precision(self, key, primal):
        target = self.type(primal).dtype if self.policy.low_precision_products else DType.FP32
        return self.cast(key, target)

    def finish(self, outputs):
        graph = Graph(self.source.name, self.source.inputs+tuple(self.inputs),
                      self.source.constants+tuple(self.constants), self.source.nodes+tuple(self.nodes),
                      tuple(outputs))
        graph = graph.slice(graph.outputs, keep_inputs=True)
        data = Statistics(len(self.source.nodes), len(self.nodes), self._uses, self._work,
                          self._peak, self._reused)
        return graph, data
