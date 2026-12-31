# SPDX-License-Identifier: Apache-2.0
"""Lower dynamic per-row and per-batch adapter choices to gather and contractions."""

from __future__ import annotations

from ..ir import Builder, DType, InvalidIR
from ..ir.graph import MAX_USES
from .layout import access


class _Emit:
    def __init__(self, source, tables, controls, policy, names):
        self.builder = Builder(source.name)
        self.policy = policy
        self.names = names
        self.node_count = self.uses = 0
        self.selection = {}
        self.indices = {}
        self.is_base = {}
        for arg in source.inputs:
            self.builder.input(arg.name, arg.type)
        for constant in source.constants:
            self.builder.constant(constant.name, constant.value)
        for table in tables:
            for name, spec in table.types.items():
                self.builder.input(name, spec)
        for control in controls:
            self.builder.input(control.input, control.type)

    def op(self, kind, *inputs, name=None, **opts):
        self.node_count += 1
        self.uses += len(inputs)
        if self.node_count > self.policy.max_nodes or self.uses > MAX_USES:
            raise InvalidIR("adapter router graph exceeds expansion capacity")
        return self.builder.op(kind, *inputs, name=name or self.names.new("expr"), **opts)

    def reshape(self, name, *shape):
        if self.builder.type(name).shape == shape:
            return name
        return self.op("reshape", name, shape=shape)

    def cast(self, value, dtype):
        if self.builder.type(value).dtype == dtype:
            return value
        return self.op("cast", value, dtype=dtype)

    def select(self, name, control):
        """Reuse gathered matrices across tied projections addressed by the same control."""
        key = name, control.name
        if key not in self.selection:
            if control.name not in self.indices:
                self.indices[control.name] = self.reshape(control.input, control.type.numel)
            ids = self.indices[control.name]
            self.selection[key] = self.op("gather", name, ids, axis=0)
        return self.selection[key]

    def base_mask(self, control):
        if control.name not in self.is_base:
            zero = self.op("fill", shape=(), dtype=DType.I32, value=0)
            self.is_base[control.name] = self.op("eq", control.input, zero)
        return self.is_base[control.name]

    def finish(self, source):
        graph = self.builder.finish(*source.outputs).slice(source.outputs, keep_inputs=True)
        self.policy.limits.check(graph)
        return graph


def _matrix(e, node, table, control):
    """Flatten contiguous groups of contraction rows to a batch of independent products."""
    x = node.inputs[0]
    g = table.geometry
    rows = node.type.numel//(control.type.numel*g.outputs)
    if node.options["transpose_a"]:
        rank = e.builder.type(x).rank
        x = e.op("transpose", x, axes=(*range(rank-2), rank-1, rank-2))
    x = e.reshape(x, control.type.numel, rows, g.features)
    first = e.select(table.first, control)
    y = e.op("matmul", e.cast(x, table.dtype), first, transpose_b=True)
    if not table.materialized:
        second = e.select(table.second, control)
        y = e.op("matmul", e.cast(y, table.dtype), second, transpose_b=True)
    return e.reshape(y, *node.type.shape)


def _convolution(e, node, table, control):
    """Fold batch into channels to apply a different bank of grouped kernels to each item."""
    x = node.inputs[0]
    g = table.geometry
    count = control.type.numel
    opts = node.options
    shape = e.builder.type(x).shape
    # One selection leaves the entire batch intact. Per-example
    # selections make one large independently grouped convolution.
    x = e.reshape(x, shape[0]//count, count*shape[1], *shape[2:])
    groups = count*g.groups
    outputs = g.outputs if table.materialized else table.rank
    first = e.reshape(e.select(table.first, control), groups*outputs, *g.base.shape[1:])
    y = e.op("conv2d", e.cast(x, table.dtype), first, stride=opts["stride"], padding=opts["padding"],
             dilation=opts["dilation"], groups=groups)
    if not table.materialized:
        second = e.reshape(e.select(table.second, control), groups*g.outputs, table.rank, 1, 1)
        y = e.op("conv2d", e.cast(y, table.dtype), second, groups=groups)
    return e.reshape(y, *node.type.shape)


def _project(e, node, table, control):
    g = table.geometry
    value = (_convolution if g.convolution else _matrix)(e, node, table, control)
    if table.materialized:
        if len(node.inputs) == 3:
            bias = node.inputs[2]
            if g.convolution:
                bias = e.reshape(bias, 1, g.groups*g.outputs, 1, 1)
            value = e.op("add", value, bias)
    else:
        expand = (*control.type.shape, *((1,)*(node.type.rank-control.type.rank)))
        scale = e.reshape(e.select(table.scales, control), *expand)
        delta = e.op("mul", value, scale)
        original = e.op(node.kind, *node.inputs, **{**node.options, "activation": "none"})
        # A real base selection bypasses the additive update, preserving
        # signed zeros even if the inactive factor path underflows.
        mask = e.reshape(e.base_mask(control), *expand)
        value = e.op("where", mask, original, e.op("add", original, delta))
    activation = node.options["activation"]
    return e.op("copy" if activation == "none" else activation, value, name=node.name)


def lower(original, tables, controls, policy, names):
    e = _Emit(original, tables, controls, policy, names)
    by_site = {key: table for table in tables for key in table.geometry.sites}
    selection = {key: route for route in controls for key in route.sites}
    live = original.reachable()
    records = []
    for node in original.nodes:
        if node.name not in live:
            continue
        if node.name not in selection:
            result = e.op(node.kind, *node.inputs, name=node.name, **node.options)
        else:
            table = by_site[node.name]
            control = selection[node.name]
            result = _project(e, node, table, control)
            records.append(access(node, table, control))
        if e.builder.type(result) != node.type:
            raise InvalidIR(f"{node.name}: routed projection changes result type")
    return e.finish(original), tuple(records)
