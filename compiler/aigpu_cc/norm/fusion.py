# SPDX-License-Identifier: Apache-2.0
"""Fuse residual, normalization, affine and quantizer nodes into a single row kernel."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace

from ..ir import Builder, Graph, InvalidIR, Node, fingerprint, infer
from ..ir.graph import MAX_USES, MAX_VALUES
from ..ir.types import integer
from ..lowp.geometry import Blocks
from ..passes.optimize import Optimized, _compare
from .planner import Policy
from .signature import Bundle, Output


@dataclass(frozen=True, slots=True)
class Match:
    operation: str
    normalization: str
    residual: str | None
    values: str
    scales: str | None
    output: Output
    removed: tuple[str, ...]
    reason: str
    saved_bytes: int
    padding: int

    def describe(self):
        return {**asdict(self), "output": self.output.value}


@dataclass(frozen=True, slots=True)
class Fusion:
    graph: Graph
    matches: tuple[Match, ...]

    def describe(self):
        return {
            "graph_sha256": fingerprint(self.graph),
            "matches": [match.describe() for match in self.matches],
            "eliminated_intermediate_bytes": sum(match.saved_bytes for match in self.matches),
            "added_alignment_bytes": sum(match.padding for match in self.matches),
        }


def _select(graph: Graph, node: Node, returned: set[str], policy: Policy):
    """Require private intermediate values until the final value and scale planes."""
    if not policy.quantization:
        return None, None, "quantization fusion disabled"
    if node.name in returned:
        return None, None, "floating value returned"
    users = graph.uses[node.name]
    if len(users) == 1:
        q = graph.values[users[0]]
        if q.kind not in ("quantize", "block_quantize") or q.inputs[0] != node.name:
            return None, None, "no private quantizer"
        if q.kind == "block_quantize" and q.options["axis"] != node.type.rank-1:
            return None, None, "packing axis is not last"
        return q, None, "constant or externally supplied quantizer"
    if len(users) == 2:
        scale, q = (graph.values[key] for key in users)
        if (scale.kind == "block_scale" and q.kind == "block_quantize"
                and q.inputs == (node.name, scale.name) and q.options == scale.options):
            if q.options["axis"] != node.type.rank-1:
                return None, None, "dynamic packing axis is not last"
            return q, scale, "shared dynamic microscale"
    return None, None, "floating value has other users"


def _result(name, kind, inputs, types, attrs):
    spec, canonical = infer(kind, tuple(types[key] for key in inputs), attrs)
    return Node(name, kind, inputs, spec, canonical)


def _plane(emit, source, offset, spec, name):
    """Flatten the subrange before reshaping, allowing the arena to alias both views."""
    vector = emit("slice", source, starts=(offset,), ends=(offset+spec.nbytes,))
    return emit("reshape", vector, shape=spec.shape, name=name)


def split(builder: Builder, source: str, bundle: Bundle, *,
          value_name: str | None = None, scale_name: str | None = None):
    """Add logical views for the value and scale planes of an authored dynamic result."""
    if type(builder) is not Builder or type(bundle) is not Bundle or builder.type(source) != bundle.type:
        raise InvalidIR("expected a builder and an aligned normalization bundle")
    values = _plane(builder.op, source, 0, bundle.blocks.values, value_name)
    scales = _plane(builder.op, source, bundle.scale_offset, bundle.blocks.scales, scale_name)
    return values, scales


class _Planner:
    def __init__(self, graph, policy, alignment):
        self.graph = graph
        self.policy = policy
        self.alignment = alignment
        self.returned = set(graph.outputs)
        self.types = dict(graph.types)
        self.fresh = 0
        self.replacements = {}
        self.values = len(graph.values)
        self.uses = sum(len(n.inputs) for n in graph.nodes)
        self.matches = []

    def name(self):
        while True:
            key = f"norm_{self.fresh}"
            self.fresh += 1
            if key not in self.types:
                return key

    def residual(self, node):
        operand = self.graph.values[node.inputs[0]]
        if (self.policy.residual and type(operand) is Node and operand.kind == "add"
                and self.graph.uses[operand.name] == (node.name,) and operand.name not in self.returned):
            return operand
        return None

    def views(self, product, bundle, quantizer, scale):
        nodes = [product]
        self.types[product.name] = product.type

        def emit(kind, source, *, name=None, **attrs):
            name = self.name() if name is None else name
            node = _result(name, kind, (source,), self.types, attrs)
            if name in self.types and node.type != self.types[name]:
                raise InvalidIR("packed view changes the original result type")
            self.types[name] = node.type
            nodes.append(node)
            return name

        _plane(emit, product.name, 0, bundle.blocks.values, quantizer.name)
        _plane(emit, product.name, bundle.scale_offset, bundle.blocks.scales, scale.name)
        return tuple(nodes)

    def plan(self, source):
        residual = self.residual(source)
        x = residual.inputs if residual else source.inputs[:1]
        args = (*x, *source.inputs[1:])
        attrs = dict(mode=source.kind, residual=bool(residual), affine=len(source.inputs)-1,
                     algorithm=self.policy.algorithm.value, warps=self.policy.warps, **source.options)
        q, scale, reason = _select(self.graph, source, self.returned, self.policy)
        bundle = None
        if scale:
            # Two aligned views may require a larger intermediate SSA
            # graph, even though the resulting arena needs fewer bytes.
            old = (source, q, scale, residual) if residual else (source, q, scale)
            delta = len(args)+4-sum(len(n.inputs) for n in old)
            if self.values+2-int(bool(residual)) > MAX_VALUES or self.uses+delta > MAX_USES:
                q, scale, reason = None, None, "aligned views exceed TensorIR graph limits"
            else:
                try:
                    bundle = Bundle(Blocks(source.type.shape, q.options["format"]), self.alignment)
                except InvalidIR:
                    q, scale, reason = None, None, "aligned planes exceed vector length limit"
        name = source.name
        anchor = source
        target = source
        output = Output.FLOAT
        if q is not None:
            target = q
            if scale is not None:
                name = self.name()
                output = Output.DYNAMIC
                attrs.update(format=q.options["format"], alignment=self.alignment)
            else:
                anchor = q
                name = q.name
                args += q.inputs[1:]
                if q.kind == "quantize":
                    output = Output.INTEGER
                    attrs["dtype"] = q.type.dtype.value
                else:
                    output = Output.FIXED
                    attrs["format"] = q.options["format"]
        attrs["output"] = output.value
        operation = _result(name, "normalize_apply", args, self.types, attrs)
        if bundle is not None:
            if operation.type != bundle.type:
                raise InvalidIR("normalization bundle shape changed")
            nodes = self.views(operation, bundle, q, scale)
        else:
            if operation.type != target.type:
                raise InvalidIR("normalization fusion changed the result type")
            nodes = (operation,)
        replaced = tuple(n for n in (source, residual, q, scale) if n is not None)
        for old in replaced:
            if old.name in self.replacements:
                raise InvalidIR("normalization rewrites overlap")
            self.replacements[old.name] = ()
        self.replacements[anchor.name] = nodes
        self.values += len(nodes)-len(replaced)
        self.uses += sum(len(n.inputs) for n in nodes)-sum(len(n.inputs) for n in replaced)
        eliminated = tuple(n for n in (residual, source if q else None) if n is not None)
        self.matches.append(Match(name, source.name, residual.name if residual else None,
                                  target.name, scale.name if scale else None, output,
                                  tuple(n.name for n in eliminated), reason,
                                  sum(n.type.nbytes for n in eliminated),
                                  bundle.padding if bundle else 0))

    def finish(self):
        if not self.matches:
            return Fusion(self.graph, ())
        nodes = tuple(value for original in self.graph.nodes
                      for value in self.replacements.get(original.name, (original,)))
        result = replace(self.graph, nodes=nodes)
        return Fusion(result, tuple(self.matches))


def fuse(graph: Graph, policy: Policy = Policy(), *, alignment: int = 64):
    """Retain the exact output names, scale-plane consumers and all visible float values."""
    if type(graph) is not Graph or type(policy) is not Policy:
        raise InvalidIR("expected TensorIR and a row normalization policy")
    integer(alignment, "normalization plane alignment", 4, 1 << 20)
    if alignment & (alignment-1):
        raise InvalidIR("normalization planes require power-of-two alignment")
    plan = _Planner(graph, policy, alignment)
    for node in graph.nodes:
        if node.kind in ("layer_norm", "rms_norm"):
            plan.plan(node)
    return plan.finish()


def optimize(original: Optimized, policy: Policy, alignment: int):
    if type(original) is not Optimized:
        raise InvalidIR("expected a checked optimization result")
    result = fuse(original.graph, policy, alignment=alignment)
    if not result.matches:
        return original
    step = 1+max((c.iteration for c in original.changes), default=0)
    change = _compare(original.graph, result.graph, "fuse_normalization", step)
    return Optimized(result.graph, (*original.changes, change))
