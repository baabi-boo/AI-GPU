# SPDX-License-Identifier: Apache-2.0
"""Jacobian and Hessian products as ordinary TensorIR graphs, without materializing matrices."""

from __future__ import annotations

from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Mapping

from ..ir import Graph, InvalidIR, Tensor, fingerprint
from ..reference import Limits, evaluate
from .request import Policy
from .reverse import Pullback, _checked, grad, vjp


@dataclass(frozen=True, slots=True)
class Derivatives:
    forward: Mapping[str, Tensor]
    first: Mapping[str, Tensor]
    products: Mapping[str, Tensor]


@dataclass(frozen=True, slots=True, init=False)
class LinearMap:
    """A pushforward of a primal or a pullback of a scalar gradient.

    Every operation is transformed ahead of execution. Products with
    different directions reuse the same compiled SSA and change only
    the direction input bindings.
    """

    operation: str
    source: Graph
    graph: Graph
    directions: Mapping[str, str]
    products: Mapping[str, str]
    gradients: Mapping[str, str]
    retained: tuple[str, ...]
    pullback: Pullback

    def __init__(self, primal: Pullback):
        if type(primal) is not Pullback or primal.request.seed == "ones":
            raise InvalidIR("expected a scalar gradient or vector pullback")
        request = primal.request
        roots = tuple(primal.gradients.values())
        if request.seed == "inputs":
            operation = "jvp"
            # For fixed primal x the map c -> J(x)^T c is linear.
            # Transpose this map with respect to c only. A generated
            # graph that still needs c is not a legal pushforward.
            transposed = vjp(primal.graph, tuple(primal.seeds.values()), roots, retain=True,
                             policy=request.policy, allow_unused=True)
            products = {k: transposed.gradients[v] for k, v in primal.seeds.items()}
            first = {}
            hidden = set(primal.seeds.values())
        else:
            operation = "hvp"
            if not set(request.wrt).issubset(i.name for i in primal.source.inputs):
                raise InvalidIR("Hessian products require graph input variables")
            # A stopped value may occur in the derivative formula even
            # when its own adjoint was suppressed in the first pass.
            stop = tuple(key for key in request.stop if key in primal.graph.values)
            transposed = vjp(primal.graph, request.wrt, roots, stop=stop, retain=True,
                             policy=request.policy, allow_unused=True)
            products = dict(transposed.gradients)
            first = dict(primal.gradients)
            hidden = set()
        directions = {k: transposed.seeds[v] for k, v in primal.gradients.items()}
        outputs = (*primal.retained, *first.values(), *products.values())
        graph = transposed.graph.slice(outputs, keep_inputs=True)
        if hidden:
            if graph.reachable() & hidden:
                raise InvalidIR("transposing the gradient left a live auxiliary seed")
            graph = replace(graph, inputs=tuple(i for i in graph.inputs if i.name not in hidden))
        object.__setattr__(self, "operation", operation)
        object.__setattr__(self, "pullback", primal)
        object.__setattr__(self, "source", primal.source)
        object.__setattr__(self, "graph", graph)
        object.__setattr__(self, "directions", MappingProxyType(directions))
        object.__setattr__(self, "products", MappingProxyType(products))
        object.__setattr__(self, "gradients", MappingProxyType(first))
        object.__setattr__(self, "retained", primal.retained)

    @property
    def direction_types(self):
        return {k: self.graph.types[v] for k, v in self.directions.items()}

    @property
    def product_types(self):
        return {k: self.graph.types[v] for k, v in self.products.items()}

    def feed(self, inputs, directions):
        data = _checked(inputs, {i.name: i.type for i in self.source.inputs}, "forward input")
        values = _checked(directions, self.direction_types, "direction")
        data.update({self.directions[k]: v for k, v in values.items()})
        return data

    def split(self, outputs):
        values = _checked(outputs, {k: self.graph.types[k] for k in self.graph.outputs}, "output")

        def select(names):
            return MappingProxyType({k: values[v] for k, v in names.items()})

        return Derivatives(MappingProxyType({k: values[k] for k in self.retained}),
                           select(self.gradients), select(self.products))

    def run(self, inputs, directions, *, limits: Limits = Limits()):
        return self.split(evaluate(self.graph, self.feed(inputs, directions), limits=limits))

    def describe(self):
        return {
            "schema": "aigpu.autodiff.linear.v1", "operation": self.operation,
            "gradient_manifest_sha256": self.pullback.digest,
            "graph_sha256": fingerprint(self.graph), "live_nodes": len(self.graph.nodes),
            "retained": self.retained, "directions": dict(self.directions),
            "first": dict(self.gradients), "products": dict(self.products),
        }


def jvp(source: Graph, wrt, outputs=None, *, stop=(), retain=True, allow_unused=False,
        policy: Policy = Policy()):
    """Compute J times a tuple of FP32 input tangents, by transposing an adjoint."""
    return LinearMap(vjp(source, wrt, outputs, stop=stop, retain=retain,
                         allow_unused=allow_unused, policy=policy))


def hvp(source: Graph, wrt, loss=None, *, stop=(), retain=True, allow_unused=False,
        policy: Policy = Policy()):
    """Differentiate the scalar gradient against a direction.

    This gives H^T v, equal to H v on twice continuously differentiable
    programs. Discrete choices and ties use the same local conventions
    as the first-order transform.
    """
    return LinearMap(grad(source, wrt, loss, stop=stop, retain=retain,
                          allow_unused=allow_unused, policy=policy))
