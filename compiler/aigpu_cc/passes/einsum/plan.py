# SPDX-License-Identifier: Apache-2.0
"""Stable user-facing contraction program and TensorIR import boundary."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
from types import MappingProxyType
from typing import Mapping

from ...ir import Builder, Graph, InvalidIR
from ...ir.codec import encode_json
from ...ir.neural import matrix_dimensions
from ...ir.types import check_name, integer
from ..liveness import StoragePolicy, lifetimes

from .equation import Equation
from .planning import Planner, Policy, Step
from .recipe import Cost


def accounting(graph: Graph) -> Cost:
    """Recount an emitted contraction independently of the selected tree.

    Count each intermediate's entire tensor even for a potential view.
    Inputs are externally supplied. Include both an operator's output
    and its dying intermediate operands on the same step.
    """
    if type(graph) is not Graph or len(graph.outputs) != 1 or graph.constants:
        raise InvalidIR("expected a single-output contraction without constants")
    difference = [0]*(len(graph.nodes)+3)
    for value in lifetimes(graph, StoragePolicy(alias_views=False)):
        if value.start:
            difference[value.start] += value.size
            difference[value.end+1] -= value.size
    peak = live = 0
    for delta in difference:
        live += delta
        peak = max(live, peak)
    flops = traffic = largest = 0
    for node in graph.nodes:
        inputs = tuple(graph.types[k] for k in node.inputs)
        traffic += node.type.nbytes+sum(spec.nbytes for spec in inputs)
        largest = max(largest, node.type.nbytes)
        if node.kind == "matmul":
            _, _, k, _ = matrix_dimensions(*inputs, node.options["transpose_a"], node.options["transpose_b"])
            flops += 2*k*node.type.numel
        elif node.kind == "sum":
            flops += inputs[0].numel
        elif node.kind == "mul":
            flops += node.type.numel
        elif node.kind not in ("arange", "gather", "broadcast", "cast", "reshape", "relayout", "transpose"):
            raise InvalidIR(f"cannot charge {node.kind!r} as a contraction")
    retained = 0 if graph.outputs[0] in {v.name for v in graph.inputs} else graph.types[graph.outputs[0]].nbytes
    return Cost(flops, traffic, peak, largest, retained, len(graph.nodes))


@dataclass(frozen=True, slots=True, init=False)
class Plan:
    """Build a checked optimization frontier or reprice one explicit binary path."""

    equation: Equation
    policy: Policy
    specified: bool
    frontier: tuple[Step, ...] = field(repr=False)
    stats: Mapping[str, int] = field(repr=False, compare=False)

    def __init__(self, equation: Equation, policy: Policy = Policy(), *, path=None):
        solver = Planner(equation, policy)
        roots = solver.run(path)
        for tree in roots:
            if tree.recipe.output != equation.output or tree.mask != equation.full:
                raise InvalidIR("internal error: contraction did not produce the declared output")
        object.__setattr__(self, "equation", equation)
        object.__setattr__(self, "policy", policy)
        object.__setattr__(self, "specified", path is not None)
        object.__setattr__(self, "frontier", roots)
        object.__setattr__(self, "stats", MappingProxyType(asdict(solver.stats)))

    @property
    def names(self):
        return tuple(f"x{i}" for i in range(len(self.equation.terms)))

    @property
    def winner(self):
        return self.frontier[0]

    def select(self, choice=0):
        integer(choice, "frontier index", 0, len(self.frontier)-1)
        return self.frontier[choice]

    def append(self, builder: Builder, *inputs: str, choice=0):
        """Append to an existing graph. The same SSA operand may serve multiple slots."""
        if type(builder) is not Builder:
            raise InvalidIR("expected a TensorIR builder")
        root = self.select(choice)
        if len(inputs) != len(self.equation.terms):
            raise InvalidIR("wrong number of operands for this plan")
        for name, term in zip(inputs, self.equation.terms):
            if builder.type(name) != term.type:
                raise InvalidIR(f"operand {name!r} requires {term.type}")
        result = {}
        for step in root.ordered():
            if step.leaf:
                args = (inputs[step.path],)
            else:
                args = result.pop(step.left.mask), result.pop(step.right.mask)
            result[step.mask] = step.recipe.emit(builder, args)
        return result[root.mask]

    def graph(self, *, names=None, choice=0):
        """Create a standalone, versioned TensorIR graph with an audited allocation model."""
        if names is None:
            names = self.names
        if type(names) not in (tuple, list) or len(names) != len(self.equation.terms):
            raise InvalidIR("expected one input name per term")
        builder = Builder("einsum")
        for key, term in zip(names, self.equation.terms):
            builder.input(check_name(key, "operand"), term.type)
        output = self.append(builder, *names, choice=choice)
        graph = builder.finish(output)
        if accounting(graph) != self.select(choice).cost:
            raise InvalidIR("internal error: emitted costs disagree with the selected tree")
        return graph

    def describe(self, *, choice=0, details=False):
        root = self.select(choice)
        return {
            "format": "aigpu.einsum.report.v1",
            "equation": self.equation.describe(),
            "equation_sha256": self.equation.digest(),
            "input_bytes": sum(term.type.nbytes for term in self.equation.terms),
            "policy": self.policy.describe(),
            "specified": self.specified,
            "stats": dict(self.stats),
            "frontier": [{"path": step.path, "cost": step.cost.describe()} for step in self.frontier],
            "choice": choice,
            "steps": [step.describe(details=details) for step in root.ordered()],
        }

    def digest(self, choice=0):
        """Identify exact actions and types, independent of the search trace."""
        tree = self.select(choice)
        record = {
            "equation_sha256": self.equation.digest(),
            "steps": [step.describe(details=True) for step in tree.ordered()],
        }
        return hashlib.sha256(encode_json(record)).hexdigest()


def einsum(builder: Builder, expression: str, *inputs: str, policy=Policy(), path=None):
    """Infer operand types, plan the contraction and append to a TensorIR builder."""
    if type(builder) is not Builder:
        raise InvalidIR("expected a TensorIR builder")
    equation = Equation(expression, tuple(builder.type(name) for name in inputs))
    return Plan(equation, policy, path=path).append(builder, *inputs)
