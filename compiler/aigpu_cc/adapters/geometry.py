# SPDX-License-Identifier: Apache-2.0
"""Project physical matrix and OIHW weight layouts onto output-major low-rank banks."""

from __future__ import annotations

from dataclasses import dataclass
import math

from ..ir import Constant, DType, Graph, Input, InvalidIR, Node, Tensor, TensorType
from ..ir.codec import type_record
from .config import Recipe, Target


@dataclass(frozen=True, slots=True)
class Geometry:
    weight: str
    base: TensorType
    constant: bool
    sites: tuple[str, ...]
    transpose: bool
    groups: int
    outputs: int
    features: int

    @property
    def convolution(self):
        return self.base.rank == 4

    @property
    def prefix(self):
        return (self.groups,) if self.convolution else ()

    @property
    def matrix_shape(self):
        return (*self.prefix, self.outputs, self.features)

    @property
    def rank_limit(self):
        return min(self.features, self.outputs)

    @property
    def per_rank(self):
        return self.groups*(self.outputs+self.features)

    def canonical(self, tensor):
        if type(tensor) is not Tensor or tensor.type != self.base:
            raise InvalidIR(f"{self.weight}: expected original weight type {self.base}")
        logical = tensor.array()
        if self.transpose:
            logical = logical.T
        return logical.reshape(self.matrix_shape)

    def physical(self, values):
        if tuple(values.shape) != self.matrix_shape:
            raise InvalidIR("expected a bank of output-major matrices")
        return (values.T if self.transpose else values).reshape(self.base.shape)

    def describe(self):
        return {
            "weight": self.weight, "type": type_record(self.base), "embedded": self.constant,
            "consumers": self.sites, "transpose": self.transpose, "groups": self.groups,
            "outputs_per_group": self.outputs, "input_features": self.features,
            "maximum_rank": self.rank_limit, "parameters_per_rank": self.per_rank,
        }


def _orientation(node: Node):
    if node.kind == "matmul":
        return not node.options["transpose_b"], 1
    return False, node.options["groups"]


def geometry(graph, weight):
    """Accept a frozen weight only when all sites can share the same factorization."""
    value = graph.values.get(weight)
    if not isinstance(value, (Input, Constant)):
        raise InvalidIR(f"{weight}: a target must be a graph parameter or constant")
    spec = value.type
    if spec.rank not in (2, 4) or not spec.dtype.floating:
        raise InvalidIR(f"{weight}: expected a floating matrix or OIHW kernel")
    if weight in graph.outputs or not graph.uses[weight]:
        raise InvalidIR(f"{weight}: a target must have consumers and cannot be a public result")
    kind = "matmul" if spec.rank == 2 else "conv2d"
    orientation = None
    for name in graph.uses[weight]:
        node = graph.values[name]
        if node.kind != kind or node.inputs[1] != weight or node.inputs.count(weight) != 1:
            raise InvalidIR(f"{weight}: incompatible use by {name}")
        current = _orientation(node)
        if orientation is not None and orientation != current:
            raise InvalidIR(f"{weight}: inconsistent tied weight orientation or groups at {name}")
        orientation = current
    transpose, groups = orientation
    shape = spec.shape[::-1] if transpose else spec.shape
    return Geometry(weight, spec, isinstance(value, Constant), graph.uses[weight],
                    transpose, groups, shape[0]//groups, math.prod(shape[1:]))


def discover(graph: Graph):
    """Return compatible matrix and convolution targets, including tied consumers."""
    if type(graph) is not Graph:
        raise InvalidIR("expected a typed projection graph")
    live = graph.reachable()
    result = []
    for arg in (*graph.inputs, *graph.constants):
        if arg.name not in live:
            continue
        try:
            site = geometry(graph, arg.name)
        except InvalidIR:
            continue
        result.append(site)
    return tuple(result)


@dataclass(frozen=True, slots=True)
class Keep:
    site: str
    name: str
    type: TensorType
    probability: float

    def describe(self):
        return {
            "site": self.site, "input": self.name, "type": type_record(self.type),
            "drop_probability": self.probability,
        }


@dataclass(frozen=True, slots=True)
class Projection:
    target: Target
    geometry: Geometry
    a: str
    b: str
    magnitude: str | None
    merged: str
    masks: tuple[Keep, ...]

    @property
    def dtype(self):
        return self.geometry.base.dtype if self.target.precision == "base" else DType.FP32

    @property
    def types(self):
        shape = self.geometry
        rank = self.target.rank
        specs = {
            self.a: TensorType((*shape.prefix, rank, shape.features), self.dtype),
            self.b: TensorType((*shape.prefix, shape.outputs, rank), self.dtype),
        }
        if self.magnitude is not None:
            specs[self.magnitude] = TensorType((*shape.prefix, shape.outputs), DType.FP32)
        return specs

    @property
    def parameter_bytes(self):
        return sum(t.nbytes for t in self.types.values())

    def describe(self):
        return {
            **self.geometry.describe(), "rank": self.target.rank, "mode": self.target.mode,
            "scale": self.target.scale, "a": self.a, "b": self.b, "magnitude": self.magnitude,
            "merged": self.merged, "parameters": {k: type_record(v) for k, v in self.types.items()},
            "parameter_bytes": self.parameter_bytes, "keep": [m.describe() for m in self.masks],
        }


def projections(graph: Graph, recipe: Recipe):
    if type(graph) is not Graph or type(recipe) is not Recipe:
        raise InvalidIR("expected a typed source graph and adapter recipe")
    live = graph.reachable()
    result = []
    mask_bytes = parameter_bytes = 0
    reserved = set(graph.values)

    def fresh(prefix):
        key = prefix
        suffix = 0
        while key in reserved:
            suffix += 1
            key = f"{prefix}_{suffix}"
        reserved.add(key)
        return key

    for index, target in enumerate(recipe.targets):
        shape = geometry(graph, target.weight)
        if target.weight not in live:
            raise InvalidIR(f"{target.weight}: target is unreachable from source results")
        if target.rank > shape.rank_limit:
            raise InvalidIR(f"{target.weight}: rank exceeds {shape.rank_limit}")
        prefix = f"adapter_{index}"
        masks = []
        if target.dropout:
            for i, site in enumerate(shape.sites):
                node = graph.values[site]
                arg = graph.types[node.inputs[0]]
                spec = TensorType(arg.shape, DType.BOOL)
                masks.append(Keep(site, fresh(f"{prefix}_keep_{i}"), spec, target.dropout))
                mask_bytes += spec.nbytes
        layer = Projection(target, shape, fresh(prefix+"_a"), fresh(prefix+"_b"),
                           fresh(prefix+"_magnitude") if target.mode == "dora" else None,
                           fresh(prefix+"_merged"), tuple(masks))
        parameter_bytes += layer.parameter_bytes
        if parameter_bytes > recipe.policy.max_parameter_bytes or mask_bytes > recipe.policy.max_mask_bytes:
            raise InvalidIR("adapter inputs exceed parameter or mask byte limits")
        result.append(layer)
    return tuple(result)
