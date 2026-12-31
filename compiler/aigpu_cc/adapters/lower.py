# SPDX-License-Identifier: Apache-2.0
"""Emit ordinary TensorIR for low-rank branches, direction normalization and merging."""

from __future__ import annotations

from ..ir import Builder, DType, Graph, InvalidIR
from ..ir.graph import MAX_USES
from ..reference import element_work


def graph_work(graph):
    return sum(element_work(n, tuple(graph.types[i] for i in n.inputs)) for n in graph.nodes)


class _Builder:
    """Preserve source identities while adding bounded, collision-free definitions."""

    def __init__(self, graph, layers, policy, *, merge=False, training=False):
        self.b = Builder("adapter_merge" if merge else graph.name)
        self.policy = policy
        self.reserved = set(graph.values)
        self.nodes = self.uses = 0
        self.index = 0
        desired = {layer.geometry.weight for layer in layers} if merge else set(graph.values)
        for arg in graph.inputs:
            if arg.name in desired:
                self.b.input(arg.name, arg.type)
        for constant in graph.constants:
            if constant.name in desired:
                self.b.constant(constant.name, constant.value)
        self.masks = {}
        for layer in layers:
            for name, spec in layer.types.items():
                self.b.input(name, spec)
                self.reserved.add(name)
            self.reserved.add(layer.merged)
            if training:
                for mask in layer.masks:
                    self.b.input(mask.name, mask.type)
                    self.reserved.add(mask.name)
                    self.masks[mask.site] = mask.name

    def fresh(self):
        while True:
            key = f"adapter_expr_{self.index}"
            self.index += 1
            if key not in self.reserved:
                return key

    def op(self, kind, *inputs, name=None, **opts):
        self.nodes += 1
        self.uses += len(inputs)
        if self.nodes > self.policy.max_nodes or self.uses > MAX_USES:
            raise InvalidIR("adapter transformation exceeds graph expansion budget")
        return self.b.op(kind, *inputs, name=name if name is not None else self.fresh(), **opts)

    def fill(self, value):
        return self.op("fill", dtype=DType.FP32, shape=(), value=value)

    def cast(self, value, dtype):
        if self.b.type(value).dtype == dtype:
            return value
        return self.op("cast", value, dtype=dtype)

    def reshape(self, value, shape):
        if self.b.type(value).shape == shape:
            return value
        return self.op("reshape", value, shape=shape)

    def mask(self, layer, site, x):
        if site not in self.masks:
            return self.cast(x, layer.dtype)
        scaled = self.op("mul", self.cast(x, DType.FP32), self.fill(layer.target.multiplier))
        kept = self.op("where", self.masks[site], scaled, self.fill(0.))
        return self.cast(kept, layer.dtype)

    def finish(self, outputs):
        graph = self.b.finish(*outputs)
        self.policy.limits.check(graph)
        return graph


def _scale(e, layer, value):
    if layer.target.scale == 1.:
        return value
    return e.op("mul", value, e.fill(layer.target.scale))


def _direction(e, layer, combined):
    """Normalize per output row with an explicit lower bound at zero."""
    floor = e.fill(layer.target.floor)
    peak = e.op("max", e.op("abs", combined), axes=(-1,), keepdims=True)
    scale = e.op("maximum", peak, floor)
    unit = e.op("div", combined, scale)
    power = e.op("sum", e.op("square", unit), axes=(-1,), keepdims=True)
    lower = e.op("square", e.op("div", floor, scale))
    denominator = e.op("sqrt", e.op("maximum", power, lower))
    magnitude = e.op("unsqueeze", layer.magnitude, axis=-1)
    return e.op("mul", unit, e.op("div", magnitude, denominator))


def _combined(e, layer):
    """Materialize W + scale*B@A in storage order. One conversion sets projection precision."""
    g = layer.geometry
    base = e.cast(g.weight, DType.FP32)
    if g.transpose:
        base = e.op("transpose", base)
    base = e.reshape(base, g.matrix_shape)
    update = _scale(e, layer, e.op("matmul", layer.b, layer.a))
    result = e.op("add", base, update)
    if layer.magnitude is not None:
        result = _direction(e, layer, result)
    if g.transpose:
        result = e.op("transpose", result)
    result = e.reshape(result, g.base.shape)
    result = e.cast(result, g.base.dtype)
    if e.b.type(result).layout != g.base.layout:
        result = e.op("relayout", result, layout=g.base.layout)
    if e.b.type(result) != g.base:
        raise InvalidIR(f"{g.weight}: materialized adapter changed storage type")
    return e.op("copy", result, name=layer.merged)


def _branch(e, layer, node):
    """Compute the factor path without materializing a full weight perturbation."""
    x = e.mask(layer, node.name, node.inputs[0])
    g = layer.geometry
    if not g.convolution:
        y = e.op("matmul", x, layer.a, transpose_a=node.options["transpose_a"], transpose_b=True)
        return e.op("matmul", e.cast(y, layer.dtype), layer.b, transpose_b=True)
    rank = layer.target.rank
    input_shape = (g.groups*rank, *g.base.shape[1:])
    output_shape = (g.base.shape[0], rank, 1, 1)
    a = e.reshape(layer.a, input_shape)
    b = e.reshape(layer.b, output_shape)
    geometry = {k: node.options[k] for k in ("stride", "padding", "dilation", "groups")}
    y = e.op("conv2d", x, a, **geometry)
    return e.op("conv2d", e.cast(y, layer.dtype), b, groups=g.groups)


def _parallel(e, layer, node):
    # Keeping bias in the original contraction preserves its broadcasting
    # and the original FP32 accumulation order for a zero update.
    activation = node.options["activation"]
    old = e.op(node.kind, *node.inputs, **{**node.options, "activation": "none"})
    extra = _scale(e, layer, _branch(e, layer, node))
    if activation == "none":
        return e.op("add", old, extra, name=node.name)
    return e.op(activation, e.op("add", old, extra), name=node.name)


def adapted_graph(source: Graph, layers, policy, *, training):
    e = _Builder(source, layers, policy, training=training)
    sites = {name: layer for layer in layers for name in layer.geometry.sites}
    bank = {}
    for node in source.nodes:
        layer = sites.get(node.name)
        if layer is None:
            result = e.op(node.kind, *node.inputs, name=node.name, **node.options)
        elif layer.target.mode == "parallel":
            result = _parallel(e, layer, node)
        else:
            key = layer.geometry.weight
            if key not in bank:
                bank[key] = _combined(e, layer)
            inputs = (node.inputs[0], bank[key], *node.inputs[2:])
            result = e.op(node.kind, *inputs, name=node.name, **node.options)
        if e.b.type(result) != node.type:
            raise InvalidIR(f"{node.name}: adaptation changed a source result type")
    return e.finish(source.outputs)


def merge_graph(source: Graph, layers, policy):
    """Independent executable merge program retaining the storage type of every target."""
    e = _Builder(source, layers, policy, merge=True)
    return e.finish([_combined(e, layer) for layer in layers])
