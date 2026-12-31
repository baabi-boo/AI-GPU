# SPDX-License-Identifier: Apache-2.0
"""Recognize scaled dot-product attention without crossing a user-visible rounding boundary."""

from __future__ import annotations

from collections import ChainMap
from dataclasses import asdict, dataclass, replace
import math
import struct

from ..ir import Constant, DType, Graph, InvalidIR, Node, TensorType, fingerprint
from ..ir.graph import MAX_USES, MAX_VALUES
from ..passes.optimize import Optimized, _compare
from .compact import compact


@dataclass(frozen=True, slots=True)
class Match:
    output: str
    attention: str
    removed: tuple[str, ...]
    score: str
    probabilities: str
    mask: str | None
    scale: float
    score_bytes: int


@dataclass(frozen=True, slots=True)
class Rejection:
    output: str
    reason: str


@dataclass(frozen=True, slots=True)
class Fusion:
    graph: Graph
    matches: tuple[Match, ...]
    rejected: tuple[Rejection, ...]

    def describe(self):
        return {
            "graph_sha256": fingerprint(self.graph),
            "matched": [asdict(match) for match in self.matches],
            "rejected": [asdict(reason) for reason in self.rejected],
            "eliminated_score_bytes": sum(m.score_bytes for m in self.matches),
        }


class _Blocked(Exception):
    """The expression is legal, but the reduction order or operand contract is unsuitable."""


def _require(eligible, message):
    if not eligible:
        raise _Blocked(message)


def _number(value):
    if type(value) is Constant and value.type.dtype is DType.FP32 and value.type.numel == 1:
        return struct.unpack("<f", value.value.data)[0]
    if type(value) is Node and value.kind == "fill" and value.type.dtype is DType.FP32 and value.type.numel == 1:
        return struct.unpack("<f", struct.pack("<f", value.options["value"]))[0]
    return None


def _promote(spec: TensorType):
    """Align matrix batch axes from the right, just like normal matmul."""
    _require(2 <= spec.rank <= 4, "expected a matrix with at most two batch axes")
    return TensorType((1,)*(4-spec.rank)+spec.shape, spec.dtype)


class _Rewrite:
    """Plan each rewrite without exposing incomplete promotions to the next match."""

    def __init__(self, graph):
        self.graph = graph
        self.names = 0
        self.promoted = {}
        self.types = ChainMap({}, graph.types)
        self.removed = set()
        self.replacements = {}
        self.values = len(graph.values)
        self.uses = sum(len(n.inputs) for n in graph.nodes)

    def fresh(self):
        while True:
            name = f"flash_{self.names}"
            self.names += 1
            if name not in self.graph.values:
                return name

    def emit(self, root: Node, removed: tuple[str, ...], args: tuple[str, ...], scale: float):
        if self.removed.intersection(removed) or any(k in self.replacements for k in removed):
            raise _Blocked("nested match overlaps an earlier rewrite")
        views = {}
        types = self.types.new_child()
        inputs = []
        for key in args[:3]:
            source = self.types[key]
            if source.rank == 4:
                inputs.append(key)
                continue
            if key in self.promoted:
                inputs.append(self.promoted[key])
                continue
            if key not in views:
                target = _promote(source)
                view = Node(self.fresh(), "reshape", (key,), target, (("shape", target.shape),))
                views[key] = view.checked(types)
                types[view.name] = target
            inputs.append(views[key].name)
        inputs.extend(args[3:])
        # An ordinary softmax of all negative infinities produces NaNs.
        # The fused operation must retain that behavior for masked rows.
        name = root.name if root.type.rank == 4 else self.fresh()
        core = Node(name, "attention", tuple(inputs), _promote(root.type),
                    (("scale", scale), ("empty", "nan")))
        nodes = [*views.values(), core.checked(types)]
        if name != root.name:
            types[name] = core.type
            output = Node(root.name, "reshape", (name,), root.type, (("shape", root.type.shape),))
            nodes.append(output.checked(types))
        values = self.values + len(nodes)-len(removed)-1
        uses = self.uses + sum(len(n.inputs) for n in nodes)-len(root.inputs)
        uses -= sum(len(self.graph.values[k].inputs) for k in removed)
        _require(values <= MAX_VALUES and uses <= MAX_USES,
                 "attention promotion would exceed TensorIR value or operand limits")
        self.values, self.uses = values, uses
        self.removed.update(removed)
        self.replacements[root.name] = tuple(nodes)
        for source, view in views.items():
            self.promoted[source] = view.name
            self.types[view.name] = view.type
        return name

    def finish(self):
        if not self.replacements:
            return self.graph
        nodes = tuple(replacement for node in self.graph.nodes if node.name not in self.removed
                      for replacement in self.replacements.get(node.name, (node,)))
        return replace(self.graph, nodes=nodes).slice(self.graph.outputs, keep_inputs=True)


class _Chain:
    """Walk a private, single-use score chain from a softmax back to Q times K."""

    def __init__(self, graph: Graph, root: Node, returned: set[str]):
        self.graph = graph
        self.returned = returned
        self.root = root
        self.private = []
        self.user = root.name

    def take(self, value: Node, kind: str):
        _require(type(value) is Node and value.kind == kind, f"expected a {kind} producer")
        _require(value.name not in self.returned and self.graph.uses[value.name] == (self.user,),
                 f"{kind} result is shared or returned")
        self.private.append(value.name)
        self.user = value.name

    def match(self, probabilities: Node, rewrite: _Rewrite):
        root = self.root
        _require(len(root.inputs) == 2 and root.options["activation"] == "none",
                 "value product carries bias or nonlinear activation")
        _require(not root.options["transpose_a"] and not root.options["transpose_b"],
                 "unexpected transpose in the value product")
        self.take(probabilities, "softmax")
        _require(probabilities.type.dtype is DType.FP32
                 and probabilities.options["axis"] == probabilities.type.rank-1, "expected FP32 row softmax")
        _require(root.type.dtype is DType.FP32, "expected an FP32 result")
        values = self.graph.values
        current = values[probabilities.inputs[0]]
        mask = None
        scale = 1.0
        if type(current) is Node and current.kind == "where":
            self.take(current, "where")
            condition, live, inactive = current.inputs
            _require(_number(values[inactive]) == -math.inf, "masked scores must use negative infinity")
            mask = condition
            current = values[live]
        elif type(current) is Node and current.kind == "add":
            self.take(current, "add")
            current, mask = values[current.inputs[0]], current.inputs[1]
        if type(current) is Node and current.kind == "mul":
            self.take(current, "mul")
            x, y = (values[key] for key in current.inputs)
            left, right = _number(x), _number(y)
            if left is not None:
                scale, current = left, y
            else:
                scale, current = right, x
            _require(scale is not None and math.isfinite(scale) and scale > 0,
                     "attention scale must be a positive finite FP32 constant")
        self.take(current, "matmul")
        _require(current.options["activation"] == "none", "nonlinear score transform")
        _require(not current.options["transpose_a"] and current.options["transpose_b"],
                 "expected query times transposed key")
        _require(current.type == probabilities.type, "score path changed shape or layout")
        if len(current.inputs) == 3:
            _require(scale == 1.0 and mask is None, "score bias would be moved across scaling or masking")
            mask = current.inputs[2]
        q, k = current.inputs[:2]
        v = root.inputs[1]
        _require(all(values[key].type.dtype == DType.FP32 for key in (q, k, v)),
                 "an input conversion would change accumulation semantics")
        args = (q, k, v) if mask is None else (q, k, v, mask)
        removed = tuple(reversed(self.private))
        try:
            name = rewrite.emit(root, removed, args, scale)
        except InvalidIR as exc:
            raise _Blocked(f"incompatible attention domain: {exc}") from exc
        return Match(root.name, name, removed, current.name, probabilities.name, mask, scale, current.type.nbytes)


def fuse(graph: Graph):
    """Fold independent QK/softmax/V chains while retaining graph input order.

    The source expression must already have transposes folded into the
    matmuls. A shared intermediate is never cloned or removed. Chained
    output projections can themselves be the input to another match.
    """
    if type(graph) is not Graph:
        raise InvalidIR("expected a TensorIR graph")
    returned = set(graph.outputs)
    rewrite = _Rewrite(graph)
    matched = []
    failures = []
    for node in graph.nodes:
        if node.kind != "matmul":
            continue
        first = graph.values[node.inputs[0]]
        if type(first) is not Node or first.kind != "softmax":
            continue
        try:
            proof = _Chain(graph, node, returned).match(first, rewrite)
        except _Blocked as exc:
            failures.append(Rejection(node.name, str(exc)))
            continue
        matched.append(proof)
    return Fusion(rewrite.finish(), tuple(matched), tuple(failures))


def optimize(optimized: Optimized):
    """Run after ordinary graph canonicalization and before arena scheduling."""
    if type(optimized) is not Optimized:
        raise InvalidIR("expected a checked optimization result")
    seen = fuse(optimized.graph)
    step = 1 + max((change.iteration for change in optimized.changes), default=0)
    changes = list(optimized.changes)
    if seen.matches:
        changes.append(_compare(optimized.graph, seen.graph, "fuse_attention", step))
        step += 1
    reduced = compact(seen.graph)
    if reduced.changed:
        changes.append(_compare(seen.graph, reduced.graph, "compact_attention", step))
    return Optimized(reduced.graph, tuple(changes))
