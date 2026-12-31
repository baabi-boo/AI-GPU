# SPDX-License-Identifier: Apache-2.0
"""Typed sparse feed-forward layer with explicit or logit-driven routing."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from ..ir import Builder, DType, Graph, InvalidIR, Node, Tensor, TensorType
from ..ir.attributes import AttrReader
from ..ir.neural import require_fp
from ..ir.shape import broadcast_into, check_arity

MAX_ROUTES = 16


class Router(str, Enum):
    EXTERNAL = "external"
    SELECTED = "selected"
    FULL = "full"


def infer(inputs: tuple[TensorType, ...], attrs: AttrReader) -> TensorType:
    router = Router(attrs.option("router", tuple(r.value for r in Router), "external"))
    gated = attrs.flag("gated")
    residual = attrs.flag("residual")
    mapped = attrs.flag("mapped")
    attrs.option("activation", ("none", "relu", "silu", "gelu"), "silu")
    check_arity(inputs, 4 + gated + residual + mapped + (router == Router.EXTERNAL))
    x, up, down = inputs[:3]
    require_fp(x)
    require_fp(down)
    if x.rank != 2 or up.rank != 3 or down.rank != 3:
        raise InvalidIR("expected tokens [T,H], up [E,H,I] and down [E,I,O]")
    t, h = x.shape
    e, m, width = up.shape
    if m != h or up.dtype != x.dtype:
        raise InvalidIR("up projection must match token width and dtype")
    if down.shape[:2] != (e, width):
        raise InvalidIR("down projection must match expert and hidden dimensions")
    if gated:
        gate = inputs[3]
        if gate.shape != up.shape or gate.dtype != up.dtype:
            raise InvalidIR("gate projection must match up shape and dtype")
    if mapped:
        table = inputs[-1-residual]
        if table.dtype != DType.I32 or table.rank != 1 or table.shape[0] < e:
            raise InvalidIR("expected i32 [E] mapping onto at most E local experts")
        e = table.shape[0]
    route = inputs[3 + gated]
    if router == Router.EXTERNAL:
        if route.rank != 2 or route.dtype != DType.I32 or route.shape[0] != t:
            raise InvalidIR("expected i32 expert indices [T,K]")
        k = attrs.int("k", 1, MAX_ROUTES, default=route.shape[1])
        weights = inputs[4 + gated]
        if route.shape[1] != k or weights.shape != route.shape or weights.dtype != DType.FP32:
            raise InvalidIR("route weights must be fp32 [T,K] with the same K as indices")
    else:
        attrs.int("k", 1, min(e, MAX_ROUTES))
        if route.dtype != DType.FP32 or route.shape != (t, e):
            raise InvalidIR("router logits must be fp32 [T,E]")
    result = TensorType((t, down.shape[2]), DType.FP32)
    if residual:
        if inputs[-1].dtype != result.dtype:
            raise InvalidIR("expert residual must be fp32")
        broadcast_into(inputs[-1], result.shape)
    return result


@dataclass(frozen=True, slots=True)
class Problem:
    operation: Node
    inputs: tuple[TensorType, ...]

    def __post_init__(self):
        if (type(self.operation) is not Node or self.operation.kind != "expert_mlp"
                or type(self.inputs) is not tuple or len(self.inputs) != len(self.operation.inputs)
                or any(type(s) is not TensorType for s in self.inputs)):
            raise InvalidIR("expected a typed expert_mlp operation")
        attrs = AttrReader(self.operation.attrs)
        if self.operation.type != infer(self.inputs, attrs) or self.operation.attrs != attrs.finish():
            raise InvalidIR("expert operation must have inferred shape and canonical attributes")
        aliases = dict(zip(self.operation.inputs, self.inputs))
        if any(aliases[key] != spec for key, spec in zip(self.operation.inputs, self.inputs)):
            raise InvalidIR("aliased expert operands must have identical types")

    @classmethod
    def from_graph(cls, graph: Graph, name: str):
        if type(graph) is not Graph or type(name) is not str or type(graph.values.get(name)) is not Node:
            raise InvalidIR("unknown expert operation")
        node = graph.values[name]
        return cls(node, tuple(graph.types[key] for key in node.inputs))

    @property
    def tokens(self) -> int:
        return self.inputs[0].shape[0]

    @property
    def width(self) -> int:
        return self.inputs[0].shape[1]

    @property
    def experts(self) -> int:
        return self.inputs[self.mapping].shape[0] if self.mapped else self.resident

    @property
    def resident(self) -> int:
        return self.inputs[1].shape[0]

    @property
    def mapped(self) -> bool:
        return self.operation.options["mapped"]

    @property
    def mapping(self) -> int:
        if not self.mapped:
            raise InvalidIR("expert bank is not remapped")
        return len(self.inputs)-1-self.residual

    @property
    def hidden(self) -> int:
        return self.inputs[1].shape[2]

    @property
    def outputs(self) -> int:
        return self.operation.type.shape[1]

    @property
    def gated(self) -> bool:
        return self.operation.options["gated"]

    @property
    def residual(self) -> bool:
        return self.operation.options["residual"]

    @property
    def k(self) -> int:
        return self.operation.options["k"]

    @property
    def router(self) -> Router:
        return Router(self.operation.options["router"])

    @property
    def activation(self) -> str:
        return self.operation.options["activation"]

    @property
    def first_route(self) -> int:
        return 3 + self.gated

    @property
    def roles(self) -> tuple[str, ...]:
        names = ["x", "up", "down"]
        if self.gated:
            names.append("gate")
        names.extend(("indices", "weights") if self.router == Router.EXTERNAL else ("logits",))
        if self.mapped:
            names.append("mapping")
        if self.residual:
            names.append("residual")
        return tuple(names)

    @property
    def products(self):
        return self.tokens * self.k * self.hidden * ((1+self.gated)*self.width + self.outputs)

    @property
    def work(self):
        ranking = (self.k+2)*self.experts if self.router != Router.EXTERNAL else 0
        activation = (6+self.gated)*self.hidden
        return 2*self.products + self.tokens*(ranking+self.k*(activation+2*self.outputs+8+self.mapped)
                                              + self.outputs*self.residual)

    def describe(self):
        return {
            "operation": self.operation.name, **self.operation.options, "tokens": self.tokens,
            "experts": self.experts, "resident": self.resident, "width": self.width, "hidden": self.hidden,
            "outputs": self.outputs, "products": self.products,
            "operands": {role: {"source": name, "type": str(spec)}
                         for role, name, spec in zip(self.roles, self.operation.inputs, self.inputs)},
        }

    def validate(self, args: tuple[Tensor, ...]):
        if (type(args) is not tuple or any(type(t) is not Tensor for t in args)
                or tuple(t.type for t in args) != self.inputs):
            raise InvalidIR("wrong expert operand types or arity")
        by_name = dict(zip(self.operation.inputs, args))
        if any(by_name[name] != t for name, t in zip(self.operation.inputs, args)):
            raise InvalidIR("aliased expert operands have different payloads")


def expand(builder: Builder, x: str, up: str, down: str, route: str, *,
           weights: str | None = None, router: str = "external", k: int | None = None,
           gate: str | None = None, activation: str = "silu",
           residual: str | None = None, name: str | None = None):
    """Create ordinary SSA contractions, gathers and reductions for comparison."""
    if type(builder) is not Builder:
        raise InvalidIR("expected a TensorIR builder")
    params = (x, up, down, *((gate,) if gate is not None else ()), route,
              *((weights,) if weights is not None else ()),
              *((residual,) if residual is not None else ()))
    attrs = dict(router=router, gated=gate is not None, activation=activation,
                 residual=residual is not None)
    if k is not None:
        attrs["k"] = k
    from ..ir import infer as infer_operation
    spec, canonical = infer_operation("expert_mlp", tuple(builder.type(n) for n in params), attrs)
    t, o = spec.shape
    k = dict(canonical)["k"]
    op = builder.op
    if router == "external":
        indices = route
    else:
        indices = op("topk_indices", route, k=k, axis=1)
        scores = op("softmax", route, axis=1) if router == "full" else route
        weights = op("take_along_axis", scores, indices, axis=1)
        if router == "selected":
            weights = op("softmax", weights, axis=1)

    def project(value, matrix):
        return op("matmul", value, op("gather", matrix, indices, axis=0))

    def nonlinear(value):
        return op(activation, value) if activation != "none" else value

    row = op("reshape", x, shape=(t, 1, 1, builder.type(x).shape[1]))
    a = project(row, up)
    if gate is None:
        hidden = nonlinear(a)
    else:
        hidden = op("mul", nonlinear(project(row, gate)), a)
    if builder.type(down).dtype != DType.FP32:
        hidden = op("cast", hidden, dtype=builder.type(down).dtype.value)
    v = project(hidden, down)
    w = op("reshape", weights, shape=(t, k, 1, 1))
    summed = op("sum", op("mul", v, w), axes=(1,))
    y = op("reshape", summed, shape=(t, o), name=name if residual is None else None)
    return op("add", y, residual, name=name) if residual is not None else y
