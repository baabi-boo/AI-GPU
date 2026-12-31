# SPDX-License-Identifier: Apache-2.0
"""Compose matrix-free Jacobian normal products as a single typed program."""

from __future__ import annotations

from dataclasses import dataclass
import struct
from types import MappingProxyType
from typing import Mapping

from ..ir import Graph, InvalidIR, Tensor, fingerprint
from ..reference import Limits, evaluate
from .emit import Emitter, Statistics
from .linear import LinearMap
from .reverse import Pullback, _checked


def _inline(e, graph, incoming):
    """Substitute typed ports and share the original primal, avoiding textual name capture."""
    if set(incoming) != {i.name for i in graph.inputs}:
        raise InvalidIR("incomplete input substitution for a nested product")
    values = dict(incoming)
    for key, source in values.items():
        if e.type(source) != graph.types[key]:
            raise InvalidIR(f"{key}: incompatible port substitution")
    for item in graph.constants:
        same = e.source.values.get(item.name) == item
        values[item.name] = item.name if same else e.constant(item.value)
    for node in graph.nodes:
        operands = tuple(values[k] for k in node.inputs)
        if operands == node.inputs and e.source.values.get(node.name) == node:
            value = node.name
        else:
            value = e.op(node.kind, *operands, **node.options)
        if e.type(value) != node.type:
            raise InvalidIR(f"{node.name}: nested product changed type")
        values[node.name] = value
    return {k: values[k] for k in graph.outputs}


def _shift(value):
    if type(value) not in (int, float) or not 0 <= value <= 3.4028234663852886e38:
        raise InvalidIR("expected a finite nonnegative FP32 shift")
    rounded, = struct.unpack("<f", struct.pack("<f", value))
    if value and not rounded:
        raise InvalidIR("normal shift underflows FP32")
    return rounded


@dataclass(frozen=True, slots=True)
class Response:
    """Primal outputs, optional inner products Jv or Jᵀv, and normal products."""

    forward: Mapping[str, Tensor]
    inner: Mapping[str, Tensor]
    products: Mapping[str, Tensor]


class _Step:
    def __init__(self, program):
        if type(program) is Pullback:
            self.domain = program.seeds
            self.image = program.gradients
        else:
            self.domain = program.directions
            self.image = program.products
        self.graph = program.graph

    def apply(self, e, arguments):
        incoming = {x.name: x.name for x in e.source.inputs}
        incoming.update({port: arguments[k] for k, port in self.domain.items()})
        outputs = _inline(e, self.graph, incoming)
        return {k: outputs[v] for k, v in self.image.items()}


def _construct(program, side, weighted, keep_inner, shift):
    push = LinearMap(program)
    first, second = _Step(push), _Step(program)
    if side == "output":
        first, second = second, first
    e = Emitter(program.source, program.request.policy)
    directions = {k: e.seed(first.graph.types[v], "vector") for k, v in first.domain.items()}
    projection = first.apply(e, directions)
    inner, weights = {}, {}
    for name, key in projection.items():
        if keep_inner:
            inner[name] = e.op("copy", key, distinct=True)
        if weighted:
            layout = e.type(key).layout
            weights[name] = e.seed(e.type(key), "weight")
            projection[name] = e.relayout(e.times(key, weights[name]), layout)
    transformed = second.apply(e, projection)
    products = {}
    for name, vec in directions.items():
        result = transformed[name]
        if shift:
            regularizer = e.times(vec, e.fill(shift))
            result = e.relayout(e.op("add", result, regularizer), e.type(vec).layout)
        products[name] = e.op("copy", result, distinct=True)
    graph, stats = e.finish((*program.retained, *inner.values(), *products.values()))
    return graph, stats, directions, weights, inner, products


@dataclass(frozen=True, slots=True, init=False)
class NormalMap:
    """One compiled Jᵀ W J or J W Jᵀ action with an optional diagonal shift.

    J denotes the local input-output Jacobian. W is the identity unless
    per-coordinate weights are requested, in which case it is diagonal
    in the intermediate frame. The graph accepts signed real weights.
    Solvers requiring nonnegative weights check them separately.
    """

    pullback: Pullback
    graph: Graph
    stats: Statistics
    side: str
    shift: float
    directions: Mapping[str, str]
    weights: Mapping[str, str]
    inner: Mapping[str, str]
    products: Mapping[str, str]

    def __init__(self, program: Pullback, *, side="input", shift=0., weighted=False, keep_inner=False):
        if type(program) is not Pullback or program.request.seed != "inputs":
            raise InvalidIR("normal products require a dynamic vector pullback")
        if type(side) is not str or side not in ("input", "output"):
            raise InvalidIR("expected input or output normal product")
        if type(weighted) is not bool or type(keep_inner) is not bool:
            raise InvalidIR("weighted and keep_inner must be booleans")
        shift = _shift(shift)
        parts = _construct(program, side, weighted, keep_inner, shift)
        graph, stats, directions, weights, inner, products = parts
        object.__setattr__(self, "pullback", program)
        object.__setattr__(self, "side", side)
        object.__setattr__(self, "shift", shift)
        object.__setattr__(self, "graph", graph)
        object.__setattr__(self, "stats", stats)
        object.__setattr__(self, "directions", MappingProxyType(directions))
        object.__setattr__(self, "weights", MappingProxyType(weights))
        object.__setattr__(self, "inner", MappingProxyType(inner))
        object.__setattr__(self, "products", MappingProxyType(products))

    @property
    def source(self):
        return self.pullback.source

    @property
    def direction_types(self):
        return {k: self.graph.types[v] for k, v in self.directions.items()}

    @property
    def weight_types(self):
        return {k: self.graph.types[v] for k, v in self.weights.items()}

    def feed(self, inputs, directions, weights=None):
        data = _checked(inputs, {i.name: i.type for i in self.source.inputs}, "forward input")
        values = _checked(directions, self.direction_types, "direction")
        weights = _checked({} if weights is None else weights, self.weight_types, "normal weight")
        data.update({self.directions[k]: v for k, v in values.items()})
        data.update({self.weights[k]: v for k, v in weights.items()})
        return data

    def split(self, outputs):
        values = _checked(outputs, {k: self.graph.types[k] for k in self.graph.outputs}, "output")

        def selected(items):
            return MappingProxyType({k: values[v] for k, v in items.items()})

        forward = MappingProxyType({k: values[k] for k in self.pullback.retained})
        return Response(forward, selected(self.inner), selected(self.products))

    def run(self, inputs, directions, weights=None, *, limits: Limits = Limits()):
        return self.split(evaluate(self.graph, self.feed(inputs, directions, weights), limits=limits))

    def describe(self):
        return {
            "schema": "aigpu.autodiff.normal.v1", "side": self.side, "shift": self.shift,
            "pullback_sha256": self.pullback.digest, "graph_sha256": fingerprint(self.graph),
            "live_nodes": len(self.graph.nodes), "generated_work": self.stats.generated_work,
            "directions": dict(self.directions), "weights": dict(self.weights),
            "inner": dict(self.inner), "products": dict(self.products),
        }
