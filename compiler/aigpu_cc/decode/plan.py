# SPDX-License-Identifier: Apache-2.0
"""Compose a routed projection and a streaming attention program in one TensorIR graph."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

from .. import kv, routing
from ..adapters.lower import graph_work
from ..ir import Builder, Graph, Input, InvalidIR, TensorType, fingerprint
from ..ir.codec import type_record
from ..kv.state import identity
from ..reference import Limits
from .projection import Packing, ROLES, validate


def _inline(builder, graph):
    """Namespace the incoming graph by position, including arbitrary external argument names."""
    mapping = {k: f"projection_{i}" for i, k in enumerate(graph.values)}
    for arg in graph.inputs:
        builder.input(mapping[arg.name], arg.type)
    for c in graph.constants:
        builder.constant(mapping[c.name], c.value)
    for node in graph.nodes:
        args = tuple(mapping[k] for k in node.inputs)
        builder.op(node.kind, *args, name=mapping[node.name], **node.options)
    return {arg.name: mapping[arg.name] for arg in graph.inputs}, tuple(mapping[k] for k in graph.outputs)


def _planes(builder, packing, spec, outputs):
    if len(outputs) == 3:
        return dict(zip(packing.order, outputs, strict=True))
    packed, = outputs
    groups = spec.kv_heads if packing.grouped else 1
    plane = builder.op("reshape", packed, name="packed_heads", shape=(spec.batch, spec.chunk, groups, -1))
    return {
        key: builder.op("slice", plane, name=key+"_channels", starts=(0, 0, 0, first),
                        ends=(spec.batch, spec.chunk, groups, end))
        for key, (first, end) in packing.spans(spec).items()
    }


def _format(builder, name, t, plane):
    """Inputs are token-major. Attention consumes [batch, heads, tokens, features]."""
    b, h, n, d = t.shape
    source = builder.op("reshape", plane, name=name+"_split", shape=(b, n, h, d))
    if builder.type(source).dtype != t.dtype:
        source = builder.op("cast", source, name=name+"_rounded", dtype=t.dtype)
    if t.layout.value == "row":
        builder.op("transpose", source, name=name, axes=(0, 2, 1, 3))
    else:
        head = builder.op("transpose", source, name=name+"_heads", axes=(0, 2, 1, 3))
        builder.op("relayout", head, name=name, layout=t.layout)
    if builder.type(name) != t:
        raise InvalidIR(f"{name}: generated head tensor differs from the attention format")


def _lower(router, layer, packing):
    builder = Builder("routed_attention")
    ports, results = _inline(builder, router.graph)
    planes = _planes(builder, packing, layer.spec, results)
    for key, t in layer.spec.features.items():
        _format(builder, key, t, planes[key])
    for arg in layer.graph.inputs:
        if arg.name not in planes:
            builder.input(arg.name, arg.type)
    for c in layer.graph.constants:
        builder.constant(c.name, c.value)
    for node in layer.graph.nodes:
        builder.op(node.kind, *node.inputs, name=node.name, **node.options)
    # Retain the three unrotated projections so a run can prove that
    # even a rejected proposal or an all-zero context used the right slot.
    graph = builder.finish(*layer.graph.outputs, *ROLES)
    return graph, MappingProxyType(ports)


@dataclass(frozen=True, slots=True)
class Plan:
    """Program reusable across model publications with the same routing layout."""

    router: routing.Plan = field(repr=False)
    layer: kv.Plan = field(repr=False)
    packing: Packing = Packing()
    limits: Limits = Limits()
    source: Input = field(init=False)
    graph: Graph = field(init=False, repr=False)
    ports: Mapping[str, str] = field(init=False, repr=False)
    work: int = field(init=False)
    digest: str = field(init=False)

    def __post_init__(self):
        if type(self.layer) is not kv.Plan or type(self.limits) is not Limits:
            raise InvalidIR("expected a streaming layer plan and interpreter limits")
        source = validate(self.router, self.layer.spec, self.packing)
        graph, ports = _lower(self.router, self.layer, self.packing)
        self.limits.check(graph)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "graph", graph)
        object.__setattr__(self, "ports", ports)
        object.__setattr__(self, "work", graph_work(graph))
        object.__setattr__(self, "digest", identity(self.describe()))

    @property
    def spec(self):
        return self.layer.spec

    @property
    def hidden_width(self):
        return self.source.type.shape[-1]

    def token_type(self, count):
        return TensorType((count, self.hidden_width), self.source.type.dtype)

    @property
    def input_bytes(self):
        return sum(arg.type.nbytes for arg in self.graph.inputs)

    @property
    def output_bytes(self):
        return sum(self.graph.types[name].nbytes for name in self.graph.outputs)

    @property
    def io_bytes(self):
        return self.input_bytes+self.output_bytes

    def empty(self):
        from .state import Snapshot
        return Snapshot.empty(self)

    def check_model(self, model):
        if type(model) is not routing.Model or model.plan.digest != self.router.digest:
            raise InvalidIR("resident model belongs to a different decoder plan")

    def describe(self):
        return {
            "format": "aigpu.decode.plan.v1", "router_sha256": self.router.digest,
            "streaming_sha256": self.layer.digest, "packing": self.packing.describe(),
            "graph_sha256": fingerprint(self.graph), "inputs": dict(self.ports),
            "tokens": type_record(self.source.type), "width": self.hidden_width,
            "outputs": {k: type_record(self.graph.types[k]) for k in self.graph.outputs},
            "work": self.work, "input_bytes": self.input_bytes, "output_bytes": self.output_bytes,
            "limits": {k: getattr(self.limits, k) for k in self.limits.__slots__},
        }
