# SPDX-License-Identifier: Apache-2.0
"""Compile an equation and its optional VJP, and check public results against exact dyadics."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
import hashlib
from types import MappingProxyType

from ... import autodiff as ad, reference, rv64
from ...ir import Builder, Graph, InvalidIR, Tensor, fingerprint
from ...ir.codec import encode_json

from .equation import Equation
from .oracle import Budget, Exact, charge, oracle
from .plan import Plan


@dataclass(frozen=True, slots=True)
class Verification:
    tolerance: rv64.Tolerance
    comparisons: tuple[rv64.Comparison, ...]

    @property
    def exact(self):
        return all(c.exact for c in self.comparisons)

    @property
    def passed(self):
        return all(c.passed for c in self.comparisons)

    @property
    def digest(self):
        return hashlib.sha256(encode_json([c.device_sha256 for c in self.comparisons])).hexdigest()

    def require(self):
        if not self.passed:
            raise rv64.Mismatch(self.comparisons)
        return self

    def describe(self):
        return {
            "passed": self.passed,
            "raw_exact": self.exact,
            "outputs_sha256": self.digest,
            "tolerance": asdict(self.tolerance),
            "against": "unassociated exact sum rounded once to binary32",
            "comparisons": [c.describe() for c in self.comparisons],
        }


def _ports(equation, gradients):
    if type(equation) is not Equation or type(gradients) is not bool:
        raise InvalidIR("expected an equation and a boolean gradient switch")
    builder = Builder("einsum_operands")
    names = [builder.input(f"x{i}", term.type) for i, term in enumerate(equation.terms)]
    if gradients:
        names.append(builder.input("seed", equation.output.type))
    return builder.finish(*names)


@dataclass(frozen=True, slots=True, init=False)
class Case:
    """One immutable test point that can be reused across contraction paths."""

    equation: Equation
    arguments: tuple[Tensor, ...] = field(repr=False)
    seed: Tensor | None = field(repr=False)
    expected: Exact = field(repr=False)

    def __init__(self, equation: Equation, *arguments: Tensor, seed=None, budget=Budget()):
        expected = oracle(equation, *arguments, seed=seed, budget=budget)
        object.__setattr__(self, "equation", equation)
        object.__setattr__(self, "arguments", arguments)
        object.__setattr__(self, "seed", seed)
        object.__setattr__(self, "expected", expected)

    @property
    def inputs(self):
        result = {f"x{i}": value for i, value in enumerate(self.arguments)}
        if self.seed is not None:
            result["seed"] = self.seed
        return result

    @classmethod
    def load(cls, equation, directory, *, gradients=False, budget=Budget(), max_bytes=256 << 20):
        from ...frontend import read_checkpoint
        charge(equation, gradients=gradients).admit(budget)
        graph = _ports(equation, gradients)
        values = read_checkpoint(graph, directory, max_bytes=max_bytes)
        operands = tuple(values[f"x{i}"] for i in range(len(equation.terms)))
        return cls(equation, *operands, seed=values.get("seed"), budget=budget)

    def describe(self):
        return {
            "equation_sha256": self.equation.digest(),
            "inputs_sha256": {key: value.digest() for key, value in self.inputs.items()},
            "oracle": self.expected.describe(),
        }

    def digest(self):
        return hashlib.sha256(encode_json(self.describe())).hexdigest()


@dataclass(frozen=True, slots=True, init=False)
class Program:
    """Specialize the selected tree, optionally including the complete reverse pass."""

    plan: Plan
    choice: int
    pullback: ad.Pullback | None = field(repr=False)
    graph: Graph = field(repr=False)
    ports: tuple[str, ...]

    def __init__(self, plan: Plan, choice=0, *, gradients=False, differentiation=None):
        if type(plan) is not Plan or type(gradients) is not bool:
            raise InvalidIR("expected a contraction plan and a boolean gradient switch")
        if differentiation is not None and (type(differentiation) is not ad.Policy or not gradients):
            raise InvalidIR("a differentiation policy requires a gradient program")
        source = plan.graph(choice=choice)
        pb = None
        if gradients:
            policy = differentiation if differentiation is not None else ad.Policy()
            pb = ad.vjp(source, plan.names, policy=policy)
        ports = source.outputs if pb is None else source.outputs+tuple(pb.gradients[n] for n in plan.names)
        object.__setattr__(self, "plan", plan)
        object.__setattr__(self, "choice", choice)
        object.__setattr__(self, "pullback", pb)
        object.__setattr__(self, "graph", pb.graph if pb else source)
        object.__setattr__(self, "ports", ports)

    def _match(self, case):
        if type(case) is not Case or case.equation != self.plan.equation:
            raise InvalidIR("case was not prepared for this equation")
        if (self.pullback is None) != (case.seed is None):
            raise InvalidIR("seed presence must match gradient compilation")

    def feed(self, case: Case):
        self._match(case)
        if self.pullback is None:
            return case.inputs
        operands = case.inputs
        seed = operands.pop("seed")
        return self.pullback.feed(operands, {self.ports[0]: seed})

    def public(self, outputs):
        """Normalize generated port names so results can be compared across trees."""
        if not isinstance(outputs, Mapping) or set(outputs) != set(self.graph.outputs):
            raise InvalidIR("expected exactly the compiled contraction outputs")
        for name, value in outputs.items():
            if type(value) is not Tensor or value.type != self.graph.types[name]:
                raise InvalidIR(f"{name}: expected a matching output tensor")
        data = {"value": outputs[self.ports[0]]}
        for i, port in enumerate(self.ports[1:]):
            data[f"dx{i}"] = outputs[port]
        return MappingProxyType(data)

    def check(self, case: Case, outputs, tolerance=rv64.Tolerance()):
        self._match(case)
        actual = self.public(outputs)
        values = (case.expected.output, *case.expected.gradients)
        comparisons = tuple(rv64.compare_tensor(name, expected, actual[name], tolerance)
                            for name, expected in zip(actual, values, strict=True))
        return Verification(tolerance, comparisons)

    def interpret(self, case: Case, *, limits=reference.Limits()):
        return reference.evaluate(self.graph, self.feed(case), limits=limits)

    def describe(self):
        description = {
            "plan_sha256": self.plan.digest(self.choice),
            "graph_sha256": fingerprint(self.graph),
            "path": self.plan.select(self.choice).path,
            "value": self.ports[0],
            "inputs": self.plan.names,
            "gradients": None,
        }
        if self.pullback:
            description["gradients"] = self.pullback.describe()
        return description
