# SPDX-License-Identifier: Apache-2.0
"""Directional checks on logical tensor coordinates, with explicit storage rounding."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Mapping

import numpy as np

from ..ir import Constant, Graph, InvalidIR, Node, Tensor
from ..ir.types import integer
from ..reference import Limits, element_work, evaluate
from .linear import LinearMap
from .reverse import Pullback, _checked


def _finite(x, role):
    if type(x) not in (int, float) or not -1.e300 <= x <= 1.e300:
        raise InvalidIR(f"{role} must be a bounded finite number")
    return float(x)


@dataclass(frozen=True, slots=True)
class Budget:
    """Bounds for a diagnostic, in addition to the per-evaluation reference limits."""

    max_elements: int = 4_194_304
    max_evaluations: int = 256
    max_work: int = 500_000_000
    limits: Limits = Limits()

    def __post_init__(self):
        integer(self.max_elements, "diagnostic element limit", 1, (1 << 48)-1)
        integer(self.max_evaluations, "diagnostic evaluation limit", 1, (1 << 31)-1)
        integer(self.max_work, "diagnostic work limit", 1, (1 << 63)-1)
        if type(self.limits) is not Limits:
            raise InvalidIR("expected interpreter limits")

    def admit(self, size, *executions):
        if size > self.max_elements:
            raise InvalidIR("diagnostic exceeds element limit")
        count = sum(n for n, _ in executions)
        if count > self.max_evaluations:
            raise InvalidIR("diagnostic exceeds evaluation limit")
        bill = 0
        for n, graph in executions:
            self.limits.check(graph)
            work = sum(element_work(op, tuple(graph.types[k] for k in op.inputs))
                       for op in graph.nodes)
            # Direct output graphs and explicit basis construction are
            # still work, even if the graph contains no instructions.
            work += sum(graph.types[k].numel for k in graph.outputs)
            bill += n*work
        if bill > self.max_work:
            raise InvalidIR("diagnostic exceeds aggregate work limit")
        return bill


def _real(tensor, name):
    values = tensor.array().astype(np.float64, copy=False)
    if not np.isfinite(values).all():
        raise InvalidIR(f"{name}: nonfinite diagnostic tensor")
    return values


def inner(left: Mapping[str, Tensor], right: Mapping[str, Tensor]):
    """Real inner product across named coordinates, independent of storage order."""
    if not isinstance(left, Mapping) or not isinstance(right, Mapping) or not left or left.keys() != right.keys():
        raise InvalidIR("inner product needs two matching sets of tensors")

    def values():
        for name, x in left.items():
            y = right[name]
            if (type(x) is not Tensor or type(y) is not Tensor or x.type.shape != y.type.shape
                    or not x.type.dtype.floating or not y.type.dtype.floating):
                raise InvalidIR(f"{name}: inner product expects matching real-valued shapes")
            a, b = _real(x, name), _real(y, name)
            yield from (a*b).flat

    return math.fsum(values())


def directions(specs, *, seed=0):
    """A reproducible Rademacher direction for a set of public derivative ports."""
    integer(seed, "direction seed", 0, (1 << 64)-1)
    generator = np.random.default_rng(seed)
    data = {}
    for key, spec in specs.items():
        if not spec.dtype.floating:
            raise InvalidIR("diagnostic direction must be floating")
        bits = generator.integers(2, size=spec.shape, dtype=np.int8)
        data[key] = Tensor.from_array(bits*2-1, spec)
    return data


@dataclass(frozen=True, slots=True)
class Check:
    method: str
    predicted: float
    measured: float
    absolute_error: float
    threshold: float
    evaluations: int
    work: int
    changed_elements: int | None

    @property
    def passed(self):
        return self.absolute_error <= self.threshold

    def describe(self):
        return {**asdict(self), "passed": self.passed}

    def require(self):
        if not self.passed:
            raise ArithmeticError(
                f"{self.method}: error {self.absolute_error:.9g} exceeds {self.threshold:.9g}")
        return self


def _tolerances(atol, rtol):
    a, r = _finite(atol, "absolute tolerance"), _finite(rtol, "relative tolerance")
    if min(a, r) < 0 or max(a, r) > 1.e30:
        raise InvalidIR("diagnostic tolerances must lie in [0, 1e30]")
    return a, r


def _compare(name, predicted, measured, tol, count, work, changed=None):
    atol, rtol = tol
    threshold = atol + rtol*max(abs(predicted), abs(measured))
    if not all(map(math.isfinite, (predicted, measured, threshold))):
        raise InvalidIR("nonfinite diagnostic comparison")
    return Check(name, predicted, measured, abs(predicted-measured), threshold, count, work, changed)


def _budget(program, budget):
    if type(program) is not Pullback or type(budget) is not Budget:
        raise InvalidIR("expected a checked pullback and diagnostic budget")
    return sum(spec.numel for spec in program.gradient_types.values()) + sum(
        program.source.types[k].numel for k in program.activity.roots)


def pairing(program: Pullback, inputs, tangents, cotangents, *, atol=2.e-6, rtol=2.e-5,
            budget=Budget()) -> Check:
    """Check <J d,c> = <d,J^T c> independently of finite differences."""
    size = _budget(program, budget)
    tol = _tolerances(atol, rtol)
    if program.request.seed != "inputs":
        raise InvalidIR("the pairing check requires a dynamic vector pullback")
    forward = LinearMap(program)
    work = budget.admit(size, (1, program.graph), (1, forward.graph))
    reverse_args = program.feed(inputs, cotangents)
    direct_args = forward.feed(inputs, tangents)
    a = program.split(evaluate(program.graph, reverse_args, limits=budget.limits))
    b = forward.split(evaluate(forward.graph, direct_args, limits=budget.limits))
    return _compare("pairing", inner(a.gradients, tangents), inner(b.products, cotangents),
                    tol, 2, work)


def _freeze(graph, stops, inputs, limits):
    """Hold detached intermediates at their base values on both sides of a probe."""
    observed = {}

    def capture(node, value):
        if node.name in stops:
            observed[node.name] = value

    evaluate(graph, inputs, limits=limits, observe=capture)
    if observed.keys() != stops:
        raise InvalidIR("a detached value was not evaluated")
    constants = graph.constants+tuple(Constant(k, v) for k, v in observed.items())
    nodes = tuple(op for op in graph.nodes if op.name not in stops)
    return Graph(graph.name, graph.inputs, constants, nodes, graph.outputs).slice(
        graph.outputs, keep_inputs=True)


def _perturb(inputs, tangents, step):
    low, high = dict(inputs), dict(inputs)
    effective = {}
    changed = 0
    for name, dx in tangents.items():
        spec = inputs[name].type
        x = _real(inputs[name], name)
        displacement = step*_real(dx, name)
        low[name] = Tensor.from_array(x-displacement, spec)
        high[name] = Tensor.from_array(x+displacement, spec)
        # Subtract *after* rounding the displacement on each side to
        # FP16/BF16/FP32. These displacements can be asymmetric.
        diff = _real(high[name], name)-_real(low[name], name)
        changed += int(np.count_nonzero(diff))
        effective[name] = diff
    if not changed:
        raise InvalidIR("perturbation vanished in storage precision")
    return low, high, effective, changed


def finite_difference(program: Pullback, inputs, tangents, cotangents=None, *, step=1./512,
                      atol=2.e-4, rtol=2.e-3, budget=Budget()) -> Check:
    """Compare a VJP with a centered directional probe at the original input dtype.

    Perturbations are only defined at graph inputs. Quantized storage
    inside the graph, nonsmooth choices and a step crossing a gate can
    legitimately yield a diagnostic mismatch.
    """
    size = _budget(program, budget)
    tol = _tolerances(atol, rtol)
    step = _finite(step, "difference step")
    if not 2.**-149 <= step <= 2.**127:
        raise InvalidIR("difference step outside positive floating range")
    source = program.source
    if not set(program.gradients).issubset(item.name for item in source.inputs):
        raise InvalidIR("finite differences require graph input variables")
    primal = source.slice(program.activity.roots, keep_inputs=True)
    stops = {k for k in program.request.stop if type(primal.values.get(k)) is Node}
    count = 3+int(bool(stops))
    work = budget.admit(size+sum(source.types[k].numel for k in stops),
                         (count-1, primal), (1, program.graph))
    values = program.feed(inputs, cotangents)
    tangent = _checked(tangents, program.gradient_types, "direction")
    if stops:
        primal = _freeze(primal, stops, inputs, budget.limits)
    low, high, effective, changed = _perturb(inputs, tangent, step)
    result = program.split(evaluate(program.graph, values, limits=budget.limits))
    a = evaluate(primal, low, limits=budget.limits)
    b = evaluate(primal, high, limits=budget.limits)

    def analytical():
        for k, dx in effective.items():
            yield from (_real(result.gradients[k], k)*dx).flat

    def measured():
        for k in primal.outputs:
            diff = _real(b[k], k)-_real(a[k], k)
            if program.request.seed == "inputs":
                diff *= _real(values[program.seeds[k]], k)
            yield from diff.flat

    prediction = math.fsum(analytical())/(2.*step)
    probe = math.fsum(measured())/(2.*step)
    return _compare("finite_difference", prediction, probe, tol, count, work, changed)
