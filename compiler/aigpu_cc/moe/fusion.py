# SPDX-License-Identifier: Apache-2.0
"""Recognize complete private expert contractions and retain shared routing data."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace

from ..ir import DType, Graph, InvalidIR, Node, TensorType, fingerprint, infer
from ..passes.optimize import Optimized, _compare
from .schedule import Policy
from .signature import Problem, Router


@dataclass(frozen=True, slots=True)
class Match:
    operation: str
    router: Router
    indices: str
    weights: str
    residual: str | None
    removed: tuple[str, ...]
    removed_bytes: int
    gathered_bytes: int

    def describe(self):
        return {**asdict(self), "router": self.router.value}


@dataclass(frozen=True, slots=True)
class Fusion:
    graph: Graph
    matches: tuple[Match, ...]

    def describe(self):
        return {
            "graph_sha256": fingerprint(self.graph),
            "matches": [m.describe() for m in self.matches],
            "removed_bytes": sum(m.removed_bytes for m in self.matches),
            "gathered_bytes": sum(m.gathered_bytes for m in self.matches),
        }


class _Mismatch(Exception):
    pass


def _require(condition):
    if not condition:
        raise _Mismatch


@dataclass(frozen=True, slots=True)
class _Projection:
    source: str
    matrix: str
    indices: str
    activation: str


class _Matcher:
    """Every accepted internal edge belongs to exactly one matched contraction."""

    def __init__(self, graph, returned, policy):
        self.graph = graph
        self.returned = returned
        self.policy = policy
        self.internal = {}

    def kind(self, key):
        value = self.graph.values[key]
        return value.kind if type(value) is Node else None

    def take(self, key, *kinds):
        _require(self.kind(key) in kinds)
        node = self.graph.values[key]
        self.internal[key] = node
        return node

    def check(self, key, shape, dtype=None):
        spec = self.graph.types[key]
        _require(spec.shape == shape and (dtype is None or spec.dtype == dtype))

    def projection(self, key):
        activation = "none"
        if self.kind(key) in ("silu", "gelu", "relu"):
            unary = self.take(key, "silu", "gelu", "relu")
            activation = unary.kind
            key, = unary.inputs
        product = self.take(key, "matmul")
        _require(len(product.inputs) == 2 and product.type.dtype == DType.FP32)
        attrs = product.options
        _require(not attrs["transpose_a"] and not attrs["transpose_b"])
        if attrs["activation"] != "none":
            _require(activation == "none")
            activation = attrs["activation"]
        left, right = product.inputs
        gather = self.take(right, "gather")
        _require(gather.options["axis"] == 0)
        matrix, indices = gather.inputs
        return _Projection(left, matrix, indices, activation)

    def hidden(self, key, down):
        if self.kind(key) == "cast":
            x = self.take(key, "cast")
            _require(x.type.dtype == self.graph.types[down.matrix].dtype)
            key, = x.inputs
        else:
            _require(self.graph.types[down.matrix].dtype == DType.FP32)
        if self.kind(key) in ("mul", "swiglu", "geglu"):
            combine = self.take(key, "mul", "swiglu", "geglu")
            gate, up = map(self.projection, combine.inputs)
            _require(up.source == gate.source and up.indices == gate.indices == down.indices)
            _require(up.activation == "none")
            if combine.kind == "mul":
                activation = gate.activation
            else:
                _require(gate.activation == "none")
                activation = "silu" if combine.kind == "swiglu" else "gelu"
            return up, (gate.matrix,), activation
        up = self.projection(key)
        _require(up.indices == down.indices)
        return up, (), up.activation

    def private(self, name, allowed):
        return name not in self.returned and all(user in allowed for user in self.graph.uses[name])

    def router(self, indices, weights):
        top = self.take(indices, "topk_indices")
        _require(top.options["largest"] and top.options["axis"] == 1)
        logits, = top.inputs
        if self.kind(weights) == "softmax":
            softmax = self.take(weights, "softmax")
            _require(softmax.options["axis"] == 1)
            take = self.take(softmax.inputs[0], "take_along_axis")
            _require(take.inputs == (logits, indices))
            kind = Router.SELECTED
        else:
            take = self.take(weights, "take_along_axis")
            _require(take.inputs[1] == indices)
            softmax = self.take(take.inputs[0], "softmax")
            _require(softmax.inputs == (logits,) and softmax.options["axis"] == 1)
            kind = Router.FULL
        _require(take.options["axis"] == 1)
        for node in (top, softmax, take):
            _require(self.private(node.name, self.internal))
        return kind, (logits,)

    def make(self, end, args, opts):
        types = tuple(self.graph.types[n] for n in args)
        try:
            spec, attrs = infer("expert_mlp", types, opts)
        except InvalidIR as exc:
            raise _Mismatch from exc
        _require(end.type == spec)
        return Node(end.name, "expert_mlp", args, spec, attrs)

    def match(self, output):
        t, o = output.type.shape
        reduced = self.take(output.inputs[0], "sum")
        _require(reduced.options == {"axes": (1,), "keepdims": False})
        self.check(reduced.name, (t, 1, o))
        mix = self.take(reduced.inputs[0], "mul")
        value, weight = mix.inputs
        down = self.projection(value)
        _require(down.activation == "none")
        ids = down.indices
        shape = self.graph.types[ids].shape
        _require(len(shape) == 2 and shape[0] == t)
        k = shape[1]
        self.check(value, (t, k, 1, o))
        self.check(weight, (t, k, 1, 1))
        weights, = self.take(weight, "reshape").inputs
        self.check(weights, (t, k), DType.FP32)
        up, gate, activation = self.hidden(down.source, down)
        x, = self.take(up.source, "reshape").inputs
        _require(self.graph.types[x].rank == 2)
        self.check(up.source, (t, 1, 1, self.graph.types[x].shape[-1]))
        experts = (x, up.matrix, down.matrix, *gate)
        options = dict(k=k, gated=bool(gate), activation=activation, router="external")
        args = (*experts, ids, weights)
        operation = self.make(output, args, options)
        if self.policy.fuse_router:
            base = self.internal.copy()
            try:
                kind, operands = self.router(ids, weights)
                candidate = dict(options, router=kind.value)
                inputs = (*experts, *operands)
                operation = self.make(output, inputs, candidate)
                args, options = inputs, candidate
            except _Mismatch:
                self.internal = base
        _require(not self.internal.keys() & set(args))
        # Reject shared contractions. Preserving public logits and route
        # IDs is possible because the external variant consumes both.
        allowed = {*self.internal, output.name}
        _require(all(self.private(name, allowed) for name in self.internal))
        residual = None
        uses = self.graph.uses[output.name]
        if self.policy.fuse_residual and output.name not in self.returned and len(uses) == 1:
            extra = self.graph.values[uses[0]]
            if extra.kind == "add" and extra.inputs[0] == output.name and extra.type == output.type:
                residual = extra.inputs[1]
                self.internal[output.name] = output
                operation = self.make(extra, (*args, residual), dict(options, residual=True))
        p = Problem(operation, tuple(self.graph.types[n] for n in operation.inputs))
        removed = tuple(self.internal)
        eliminated = sum(n.type.nbytes for n in self.internal.values())
        gathered = sum(n.type.nbytes for n in self.internal.values() if n.kind == "gather")
        return operation, Match(operation.name, p.router, ids, weights, residual,
                                removed, eliminated, gathered)


def fuse(graph: Graph, policy: Policy = Policy()):
    if type(graph) is not Graph or type(policy) is not Policy:
        raise InvalidIR("expected TensorIR and an expert policy")
    returned = set(graph.outputs)
    removed = set()
    replacements = {}
    matches = []
    for node in graph.nodes:
        if node.kind != "reshape" or node.type.rank != 2 or node.type.dtype != DType.FP32:
            continue
        try:
            operation, match = _Matcher(graph, returned, policy).match(node)
        except _Mismatch:
            continue
        names = set(match.removed)
        if names.intersection(removed) or names.intersection(replacements):
            continue
        removed.update(names)
        replacements[operation.name] = operation
        matches.append(match)
    if not matches:
        return Fusion(graph, ())
    nodes = tuple(replacements.get(n.name, n) for n in graph.nodes if n.name not in removed)
    return Fusion(replace(graph, nodes=nodes), tuple(matches))


def optimize(original: Optimized, policy: Policy):
    if type(original) is not Optimized:
        raise InvalidIR("expected checked optimization results")
    result = fuse(original.graph, policy)
    if not result.matches:
        return original
    iteration = 1+max((c.iteration for c in original.changes), default=0)
    change = _compare(original.graph, result.graph, "fuse_routed_experts", iteration)
    return Optimized(result.graph, (*original.changes, change))
