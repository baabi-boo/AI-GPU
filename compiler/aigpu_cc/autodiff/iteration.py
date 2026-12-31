# SPDX-License-Identifier: Apache-2.0
"""Bounded, explicit host diagnostics for matrix-free normal products."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from types import MappingProxyType
from typing import Mapping

import numpy as np

from ..ir import InvalidIR, Tensor
from ..ir.types import integer
from .diagnostics import Budget, _finite, _real
from .jacobian import Frame
from .normal import NormalMap
from .reverse import _checked


def _norm(x):
    return math.sqrt(math.fsum(v*v for v in x))


def _tolerance(value):
    value = _finite(value, "relative residual tolerance")
    if not 0 <= value < 1:
        raise InvalidIR("relative residual tolerance must lie in [0, 1)")
    return value


class _Iteration:
    def __init__(self, program, inputs, weights, calls, budget):
        if type(program) is not NormalMap or type(budget) is not Budget:
            raise InvalidIR("iteration requires a normal product and diagnostic budget")
        self.frame = Frame(program.direction_types)
        self.program = program
        self.limits = budget.limits
        size = self.frame.length+sum(t.numel for t in program.weight_types.values())
        budget.admit(size, (calls, program.graph))
        self.weights = _checked({} if weights is None else weights, program.weight_types, "normal weight")
        for name, value in self.weights.items():
            if np.any(_real(value, name) < 0):
                raise InvalidIR("iteration requires nonnegative normal weights")
        specs = {arg.name: arg.type for arg in program.source.inputs}
        self.inputs = _checked(inputs, specs, "forward input")
        self.evaluations = 0

    def flat(self, data):
        return self.frame.flatten(data).astype(np.float64)

    def vector(self, array):
        return MappingProxyType(self.frame.inflate(array))

    def evaluate(self, x):
        """Return the actual rounded direction and the graph response."""
        direction = self.vector(x)
        actual = self.flat(direction)
        value = self.program.run(self.inputs, direction, self.weights, limits=self.limits)
        self.evaluations += 1
        return actual, self.flat(value.products)


@dataclass(frozen=True, slots=True)
class Estimate:
    iteration: int
    quotient: float
    residual_norm: float
    relative_residual: float


@dataclass(frozen=True, slots=True)
class Spectrum:
    direction: Mapping[str, Tensor]
    estimates: tuple[Estimate, ...]
    status: str

    @property
    def quotient(self):
        return self.estimates[-1].quotient

    def describe(self):
        return {
            "method": "power_iteration", "status": self.status, "quotient": self.quotient,
            "history": [asdict(x) for x in self.estimates],
            "direction_sha256": {key: tensor.digest() for key, tensor in self.direction.items()},
        }


def spectrum(program: NormalMap, inputs, *, weights=None, start=None, seed=0, steps=16,
             rtol=1.e-5, budget=Budget()) -> Spectrum:
    """Estimate a Rayleigh quotient using repeated applications of a compiled transform.

    The stopping residual tests an eigenpair. A stationary direction
    need not be the dominant one. For an unweighted, unshifted map
    the square root of the quotient estimates a singular gain.
    """
    integer(steps, "power steps", 1, 65536)
    integer(seed, "random seed", 0, (1 << 64)-1)
    rtol = _tolerance(rtol)
    op = _Iteration(program, inputs, weights, steps, budget)
    if start is not None and seed:
        raise InvalidIR("choose either a starting vector or a random seed")
    x = op.flat(start) if start is not None else np.random.default_rng(seed).standard_normal(op.frame.length)
    size = _norm(x)
    if not size:
        raise InvalidIR("power iteration needs a nonzero starting vector")
    status = "iteration_limit"
    history = []
    for step in range(steps):
        actual, product = op.evaluate(x/size)
        square = math.fsum(actual*actual)
        if not square:
            raise InvalidIR("power direction vanished at input precision")
        quotient = math.fsum(actual*product)/square
        norm = _norm(product)
        residual = _norm(product-quotient*actual)
        relative = residual/norm if norm else 0.
        history.append(Estimate(step+1, quotient, residual, relative))
        if not norm:
            status = "null_direction"
            break
        if relative <= rtol:
            status = "stationary"
            break
        x, size = product, norm
    return Spectrum(op.vector(actual), tuple(history), status)


@dataclass(frozen=True, slots=True)
class Residual:
    iteration: int
    norm: float
    relative: float
    quadratic: float
    step: float


@dataclass(frozen=True, slots=True)
class Solution:
    values: Mapping[str, Tensor]
    status: str
    history: tuple[Residual, ...]
    evaluations: int

    @property
    def converged(self):
        return self.status == "converged"

    def describe(self):
        return {
            "method": "conjugate_gradient", "status": self.status, "converged": self.converged,
            "evaluations": self.evaluations, "history": [asdict(x) for x in self.history],
            "result_sha256": {key: tensor.digest() for key, tensor in self.values.items()},
        }


def solve(program: NormalMap, inputs, rhs, *, weights=None, steps=16, rtol=1.e-5,
          budget=Budget()) -> Solution:
    """Solve a damped normal system with measured, rather than recursively estimated, residuals.

    Iteration scalars and search vectors use host FP64. Matrix actions
    evaluate the same FP32 TensorIR that can separately be compiled
    for a device. The reported residual always corresponds to the
    rounded output, including on a stalled iteration.
    """
    integer(steps, "solver steps", 1, 65536)
    tol = _tolerance(rtol)
    op = _Iteration(program, inputs, weights, 2*steps+1, budget)
    if not program.shift:
        raise InvalidIR("the normal solver requires positive diagonal damping")
    b = op.flat(rhs)
    x, product = op.evaluate(np.zeros_like(b))
    residual = b-product
    size = _norm(b)
    norm = _norm(residual)
    history = [Residual(0, norm, norm/size if size else float(bool(norm)), 0., 0.)]
    direction = residual
    status = "iteration_limit"
    for step in range(steps):
        if norm <= tol*size:
            status = "converged"
            break
        previous = norm
        d, product = op.evaluate(direction)
        curvature = math.fsum(d*product)
        if curvature <= 0:
            status = "nonpositive_curvature"
            break
        alpha = (previous*previous)/curvature
        if not math.isfinite(alpha):
            raise InvalidIR("nonfinite conjugate gradient step")
        candidate, response = op.evaluate(x+alpha*d)
        residual = b-response
        norm = _norm(residual)
        objective = math.fsum(candidate*(.5*response-b))
        history.append(Residual(step+1, norm, norm/size if size else float(bool(norm)), objective, alpha))
        unchanged = np.array_equal(x, candidate)
        x = candidate
        if norm <= tol*size:
            status = "converged"
            break
        if unchanged:
            status = "rounded_stall"
            break
        direction = residual+((norm/previous)**2)*d
    return Solution(op.vector(x), status, tuple(history), op.evaluations)
