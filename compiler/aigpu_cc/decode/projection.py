# SPDX-License-Identifier: Apache-2.0
"""Validate a pointwise projection and map its output channels to grouped attention heads."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass

import numpy as np

from .. import kv, routing
from ..ir import Builder, Graph, InvalidIR, Tensor, TensorType
from ..ir.infer import ELEMENTWISE


ROLES = ("query", "key", "value")


@dataclass(frozen=True, slots=True)
class Packing:
    """Physical order of Q, K, V channels or output planes from the source graph.

    Grouped packing stores one group of query heads and the corresponding
    single key and value heads before the next group.
    """

    order: tuple[str, str, str] = ROLES
    grouped: bool = False

    def __post_init__(self):
        if (type(self.order) not in (list, tuple) or len(self.order) != 3
                or any(type(k) is not str for k in self.order) or set(self.order) != set(ROLES)):
            raise InvalidIR("declare the three projection roles once each")
        if type(self.grouped) is not bool:
            raise InvalidIR("grouped packing choice must be boolean")
        object.__setattr__(self, "order", tuple(self.order))

    def describe(self):
        return asdict(self)

    def spans(self, spec):
        """Channel intervals within each packed group, or within a single concatenation."""
        groups = spec.kv_heads if self.grouped else 1
        offset = 0
        result = {}
        features = spec.features
        for role in self.order:
            _, count, _, width = features[role].shape
            length = (count//groups)*width
            result[role] = (offset, offset+length)
            offset += length
        return result


def channels(spec):
    """Return the exact sizes of the three projection outputs before splitting into heads."""
    if type(spec) is not kv.Spec:
        raise InvalidIR("expected a streaming layer specification")
    return {role: t.shape[1]*t.shape[3] for role, t in spec.features.items()}


def linear(spec, weights, biases=None):
    """Build an adapter-ready linear graph with one packed matrix or three output-major matrices.

    For separate matrices use a mapping by role. For one matrix its
    channel order is interpreted later using the plan's Packing.
    """
    sizes = channels(spec)
    packed = type(weights) is Tensor
    if packed:
        weights = {"qkv": weights}
        sizes = {"qkv": sum(sizes.values())}
        if biases is not None:
            biases = {"qkv": biases}
    elif not isinstance(weights, Mapping) or set(weights) != set(sizes):
        raise InvalidIR("expected one packed tensor or a matrix for each QKV role")
    if biases is None:
        biases = {}
    if not isinstance(biases, Mapping) or not set(biases) <= set(sizes):
        raise InvalidIR("provide bias vectors by projection name")
    hidden = None
    for role, count in sizes.items():
        weight = weights[role]
        if (type(weight) is not Tensor or weight.type.rank != 2 or not weight.type.dtype.floating
                or weight.type.shape[0] != count):
            raise InvalidIR(f"{role}: expected floating matrix with {count} output rows")
        source = TensorType((spec.batch, spec.chunk, weight.type.shape[1]), weight.type.dtype)
        if hidden is not None and hidden != source:
            raise InvalidIR("all projection inputs need the same token type")
        hidden = source
        if role in biases:
            bias = biases[role]
            if type(bias) is not Tensor or bias.type != TensorType((count,), "fp32"):
                raise InvalidIR(f"{role}: expected FP32 bias vector")
    b = Builder("decoder_projection")
    x = b.input("hidden", hidden)
    outputs = []
    for role in sizes:
        w = b.constant(role+"_weight", weights[role])
        args = [x, w]
        if role in biases:
            args.append(b.constant(role+"_bias", biases[role]))
        outputs.append(b.op("matmul", *args, transpose_b=True, name=role))
    return b.finish(*outputs)


def _shared_vector(t):
    return all(n == 1 for n in t.shape[:-1])


def _pointwise(node, graph, token):
    """A projection may never make a proposal's prefix depend on rejected future rows."""
    mask = tuple(k in token for k in node.inputs)
    kind = node.kind
    options = node.options
    operands = [graph.types[k] for k in node.inputs]
    if kind == "matmul":
        return (mask[0] and not mask[1] and operands[1].rank == 2 and not options["transpose_a"]
                and (len(mask) == 2 or mask[2] or _shared_vector(operands[2])))
    if kind in ("layer_norm", "rms_norm", "softmax", "log_softmax"):
        return options["axis"] == 2 and mask[0] and not any(mask[1:])
    if kind in ELEMENTWISE or kind in ("geglu", "swiglu", "copy", "relayout"):
        return all(dynamic or _shared_vector(t) for t, dynamic in zip(operands, mask, strict=True))
    if kind in ("reverse", "concat"):
        return all(mask) and (options["axes"] == (2,) if kind == "reverse" else options["axis"] == 2)
    if kind == "slice":
        return options["starts"][:2] == (0, 0) and options["steps"][:2] == (1, 1)
    return False


def validate(router, spec, packing):
    if type(router) is not routing.Plan or type(spec) is not kv.Spec or type(packing) is not Packing:
        raise InvalidIR("expected checked routing, streaming and head layouts")
    graph = router.original
    if len(graph.inputs) != 1:
        raise InvalidIR("freeze every projection argument except the hidden states")
    source, = graph.inputs
    prefix = (spec.batch, spec.chunk)
    if source.type.rank != 3 or source.type.shape[:2] != prefix or not source.type.dtype.floating:
        raise InvalidIR("projection input must be a floating [batch, chunk, features] tensor")
    if not router.controls or router.policy.granularity != "batch":
        raise InvalidIR("use per-batch routing for decoder projections")
    routing.prove(router)
    token = {source.name}
    live = graph.reachable()
    for node in graph.nodes:
        if node.name not in live or not any(k in token for k in node.inputs):
            continue
        if (node.type.rank != 3 or node.type.shape[:2] != prefix
                or not _pointwise(node, graph, token)):
            raise InvalidIR(f"{node.name}: cannot prove independent projection of each token")
        token.add(node.name)
    if len(graph.outputs) not in (1, 3):
        raise InvalidIR("return a packed QKV projection or three projection planes")
    if packing.grouped and len(graph.outputs) != 1:
        raise InvalidIR("grouped channels require one packed result")
    sizes = channels(spec)
    expected = (sum(sizes.values()),) if len(graph.outputs) == 1 else tuple(sizes[k] for k in packing.order)
    for name, width in zip(graph.outputs, expected, strict=True):
        t = graph.types[name]
        if name not in token or not t.dtype.floating or t.shape != (*prefix, width):
            raise InvalidIR(f"{name}: expected a floating token projection with {width} channels")
    return source


def unpack(spec: kv.Spec, packing: Packing, graph: Graph, outputs) -> dict[str, Tensor]:
    """Independently split original-bank results by logical head groups on the host."""
    if len(graph.outputs) == 1:
        groups = spec.kv_heads if packing.grouped else 1
        raw = outputs[graph.outputs[0]].array().reshape(spec.batch, spec.chunk, groups, -1)
        counts = channels(spec)
        splits = np.cumsum([counts[k]//groups for k in packing.order])[:-1]
        planes = np.split(raw, splits, axis=3)
    else:
        planes = [outputs[name].array() for name in graph.outputs]
    components = {}
    for key, plane in zip(packing.order, planes, strict=True):
        t = spec.features[key]
        data = plane.reshape(spec.batch, spec.chunk, t.shape[1], t.shape[3])
        components[key] = Tensor.from_array(data.swapaxes(1, 2), t)
    return components
