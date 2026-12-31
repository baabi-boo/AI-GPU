# SPDX-License-Identifier: Apache-2.0
"""Differentiable TensorIR transformations, producing directly compilable graphs."""

from .checkpoint import Checkpoint, Cost, Tape
from .diagnostics import Budget, Check, directions, finite_difference, inner, pairing
from .emit import Statistics
from .iteration import Estimate, Residual, Solution, Spectrum, solve, spectrum
from .jacobian import Frame, Matrix, hessian, jacobian
from .linear import Derivatives, LinearMap, hvp, jvp
from .normal import NormalMap, Response
from .request import Activity, Policy, Request, analyze, gradient_type
from .reverse import Pullback, Result, differentiate, grad, vjp

__all__ = (
    "Activity", "Budget", "Check", "Checkpoint", "Cost", "Derivatives", "Frame", "LinearMap",
    "Estimate", "Matrix", "NormalMap", "Policy", "Pullback", "Request", "Residual", "Response",
    "Result", "Solution", "Spectrum", "Statistics", "Tape", "analyze", "differentiate", "directions",
    "finite_difference", "grad", "gradient_type", "hessian", "hvp", "inner", "jacobian", "jvp",
    "pairing", "solve", "spectrum", "vjp",
)
