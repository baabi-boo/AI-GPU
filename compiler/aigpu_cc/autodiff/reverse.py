# SPDX-License-Identifier: Apache-2.0
"""Reverse-mode source transformation, typed feeds and results, reproducible manifests."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
import hashlib
from types import MappingProxyType
from typing import Mapping

from ..ir import DType, Graph, InvalidIR, Node, Tensor, fingerprint
from ..ir.codec import decode_json, encode_json, type_record
from ..ir.shape import MOVEMENT
from ..reference import Limits, evaluate
from . import algebra, products, transformer
from .emit import Emitter, Statistics
from .experts import experts
from .maps import adjoint as map_adjoint
from .movement import movement
from .pooling import pooling
from .request import Activity, Policy, Request, analyze, gradient_type
from .structured import sparse


def _rule(kind):
    if kind == "scalar_map":
        return map_adjoint
    if kind in MOVEMENT:
        return movement
    if kind in algebra.UNARY:
        return algebra.unary
    if kind in algebra.BINARY:
        return algebra.binary
    if kind in algebra.REDUCTIONS:
        return algebra.reduction
    if kind == "matmul":
        return products.matmul
    if kind == "dot_sparse":
        return sparse
    if kind == "expert_mlp":
        return experts
    if kind in ("conv2d", "conv2d_dx", "conv2d_dw"):
        return products.convolution
    if kind in ("max_pool2d", "avg_pool2d"):
        return pooling
    if kind in ("layer_norm", "rms_norm"):
        return transformer.normalize
    if kind == "normalize_apply":
        return transformer.fused
    if kind in ("softmax", "log_softmax"):
        return transformer.softmax
    if kind == "rope":
        return transformer.rotary
    if kind == "attention":
        return transformer.attention
    if kind == "dequantize":
        return algebra.dequantize
    raise InvalidIR(f"no adjoint rule for live operation {kind}")


def _propagate(e, node: Node, active, g, pending):
    try:
        local = _rule(node.kind)(e, node, g, active)
        if set(local) != {i for i, edge in enumerate(active) if edge}:
            raise InvalidIR("internal derivative did not cover each active operand exactly once")
        for i, parent in enumerate(node.inputs):
            if active[i]:
                value = local[i]
                if e.type(value).dtype is not DType.FP32:
                    raise InvalidIR("internal gradient lost accumulation precision")
                pending[parent].append(e.reduce_to(value, e.shape(parent)))
    except InvalidIR as exc:
        raise InvalidIR(f"differentiating {node.name} ({node.kind}): {exc}") from exc


def _reverse(e, request, activity):
    """Each operand occurrence, including an alias, contributes exactly once."""
    seeds, results = {}, {}
    pending = defaultdict(list)
    targets = set(activity.targets)
    for key in activity.roots:
        spec = gradient_type(e.type(key))
        if request.seed == "inputs":
            seeds[key] = e.seed(spec)
        if key in activity.uses:
            value = seeds[key] if key in seeds else e.fill(1., spec.shape)
            pending[key].append(value)
    for key in reversed(e.source.values):
        if key not in activity.uses:
            continue
        values = pending.pop(key, ())
        if len(values) != activity.uses[key]:
            raise InvalidIR(f"{key}: incomplete adjoint accumulation")
        g = e.total(values)
        if key in targets:
            results[key] = g
        if key in activity.operands:
            _propagate(e, e.source.values[key], activity.operands[key], g, pending)
    if pending:
        raise InvalidIR("unconsumed gradient contributions")
    # Separate public SSA names even if the same incoming cotangent is
    # returned by several identity paths or is itself a public primal.
    gradients = {}
    for target in activity.targets:
        value = results[target] if target in results else e.fill(0., e.shape(target))
        value = e.relayout(value, e.type(target).layout)
        gradients[target] = e.op("copy", value, distinct=True)
    return MappingProxyType(seeds), MappingProxyType(gradients)


def _checked(mapping, specs, label):
    if not isinstance(mapping, Mapping):
        raise InvalidIR(f"expected {label} mapping")
    values = dict(mapping)
    if set(values) != set(specs):
        raise InvalidIR(f"{label} keys must match {tuple(specs)}")
    for key, spec in specs.items():
        value = values[key]
        if type(value) is not Tensor or value.type != spec:
            raise InvalidIR(f"expected {label} {key} with type {spec}")
    return values


@dataclass(frozen=True, slots=True)
class Result:
    """Results keyed by the source value names, independent of generated names."""

    forward: Mapping[str, Tensor]
    gradients: Mapping[str, Tensor]


@dataclass(frozen=True, slots=True, init=False)
class Pullback:
    """An executable SSA graph plus the mapping between public names and its ports."""

    source: Graph
    request: Request
    graph: Graph
    activity: Activity
    stats: Statistics
    seeds: Mapping[str, str]
    gradients: Mapping[str, str]

    def __init__(self, source: Graph, request: Request):
        activity = analyze(source, request)
        emitter = Emitter(source, request.policy)
        seeds, gradients = _reverse(emitter, request, activity)
        retained = source.outputs if request.retain else ()
        graph, stats = emitter.finish((*retained, *gradients.values()))
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "request", request)
        object.__setattr__(self, "graph", graph)
        object.__setattr__(self, "activity", activity)
        object.__setattr__(self, "stats", stats)
        object.__setattr__(self, "seeds", seeds)
        object.__setattr__(self, "gradients", gradients)

    @property
    def retained(self):
        return self.source.outputs if self.request.retain else ()

    @property
    def seed_types(self):
        return {root: self.graph.types[name] for root, name in self.seeds.items()}

    @property
    def gradient_types(self):
        return {target: self.graph.types[name] for target, name in self.gradients.items()}

    def feed(self, inputs, cotangents=None):
        """Bind cotangents under source root names, preserving layouts exactly."""
        result = _checked(inputs, {key.name: key.type for key in self.source.inputs}, "forward input")
        provided = {} if cotangents is None else cotangents
        seeds = _checked(provided, self.seed_types, "cotangent")
        result.update({name: seeds[key] for key, name in self.seeds.items()})
        return result

    def split(self, outputs):
        """Validate and decode a reference or device result, rejecting missing outputs."""
        values = _checked(outputs, {k: self.graph.types[k] for k in self.graph.outputs}, "output")
        return Result(MappingProxyType({k: values[k] for k in self.retained}),
                      MappingProxyType({k: values[v] for k, v in self.gradients.items()}))

    def run(self, inputs, cotangents=None, *, limits: Limits = Limits()):
        """Execute explicitly with the bounded TensorIR reference interpreter."""
        return self.split(evaluate(self.graph, self.feed(inputs, cotangents), limits=limits))

    def describe(self):
        def ports(items):
            return [{"source": key, "port": name, "type": type_record(self.graph.types[name])}
                    for key, name in items.items()]

        return {
            "schema": "aigpu.autodiff.v1",
            "source_sha256": fingerprint(self.source),
            "graph_sha256": fingerprint(self.graph),
            "request": self.request.describe(),
            "activity": self.activity.describe(),
            "expansion": asdict(self.stats),
            "live_nodes": len(self.graph.nodes),
            "retained": self.retained,
            "seeds": ports(self.seeds),
            "gradients": ports(self.gradients),
        }

    @property
    def digest(self):
        return hashlib.sha256(encode_json(self.describe())).hexdigest()

    def verify(self, record):
        """Check every field, including ordered ports and exact integer policy fields."""
        if isinstance(record, (str, bytes)):
            record = decode_json(record)
        try:
            match = encode_json(record) == encode_json(self.describe())
        except (TypeError, ValueError, RecursionError) as exc:
            raise InvalidIR("invalid differentiation manifest") from exc
        if not match:
            raise InvalidIR("differentiation manifest mismatch")

    @classmethod
    def restore(cls, source: Graph, record, *, policy: Policy = Policy()):
        """Reconstruct the graph from a request, admitting only a caller-approved policy."""
        if isinstance(record, (str, bytes)):
            record = decode_json(record)
        if (type(record) is not dict or record.get("schema") != "aigpu.autodiff.v1"
                or "request" not in record):
            raise InvalidIR("invalid differentiation manifest")
        request = Request.parse(record["request"])
        if type(policy) is not Policy or request.policy != policy:
            raise InvalidIR("differentiation manifest requires a different policy")
        if type(source) is not Graph or record.get("source_sha256") != fingerprint(source):
            raise InvalidIR("differentiation source mismatch")
        result = cls(source, request)
        result.verify(record)
        return result


def differentiate(source: Graph, request: Request):
    return Pullback(source, request)


def vjp(source: Graph, wrt, outputs=None, *, stop=(), retain=True, allow_unused=False,
        policy: Policy = Policy()):
    """Vector-Jacobian product with one FP32 input cotangent per selected output."""
    return differentiate(source, Request(wrt, () if outputs is None else outputs, stop, "inputs",
                                         retain, allow_unused, policy))


def grad(source: Graph, wrt, loss=None, *, stop=(), retain=True, allow_unused=False,
         policy: Policy = Policy()):
    """Gradient of one scalar, optionally chosen from a multi-output graph."""
    return differentiate(source, Request(wrt, () if loss is None else (loss,), stop, "scalar",
                                         retain, allow_unused, policy))
