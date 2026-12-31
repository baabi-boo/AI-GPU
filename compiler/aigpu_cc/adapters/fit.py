# SPDX-License-Identifier: Apache-2.0
"""Bounded offline SVD extraction of low-rank banks from fully tuned weights."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
import math

import numpy as np

from ..ir import InvalidIR, Tensor, fingerprint
from ..ir.types import MAX_ADDRESS, integer
from .bank import Bank
from .calibration import Calibration
from .config import Recipe
from .plan import Plan
from .rank import Curve, Search, Selection, select
from .verify import digest


@dataclass(frozen=True, slots=True)
class FitBudget:
    """Bound offline matrix inventory, reduced SVD storage and cubic work proxy.

    Native BLAS/LAPACK workspace is implementation dependent. These
    bounds include the numeric matrices retained by the fitter, not
    internal workspace used inside NumPy.
    """

    max_work: int = 2_000_000_000
    max_elements: int = 8_388_608
    max_order: int = 2048
    max_groups: int = 16384
    max_factor_bytes: int = 256 << 20

    def __post_init__(self):
        integer(self.max_work, "fitting work", 1, (1 << 63)-1)
        integer(self.max_elements, "fitting elements", 1, MAX_ADDRESS)
        integer(self.max_order, "smaller SVD dimension", 1, 1 << 20)
        integer(self.max_groups, "matrix inventory", 1, 1 << 24)
        integer(self.max_factor_bytes, "retained SVD factors", 1, MAX_ADDRESS)

    def admit(self, plan):
        work = elements = storage = groups = 0
        for layer in plan.layers:
            g = layer.geometry
            if g.rank_limit > self.max_order:
                raise InvalidIR(f"{g.weight}: SVD exceeds dimension limit")
            groups += g.groups
            elements += g.base.numel
            work += g.base.numel*g.rank_limit
            storage += 8*g.groups*g.rank_limit*(g.features+g.outputs+1)
        if work > self.max_work or elements > self.max_elements:
            raise InvalidIR("adapter fitting exceeds work or tensor capacity")
        if groups > self.max_groups or storage > self.max_factor_bytes:
            raise InvalidIR("adapter fitting exceeds matrix or factor inventory")
        return work


@dataclass(frozen=True, slots=True)
class Reconstruction:
    """Compare post-merge physical tensors with supplied targets in logical index order."""

    name: str
    elements: int
    squared_norm: float
    error_squared: float
    weighted_error_squared: float
    maximum_absolute: float
    coordinate: tuple[int, ...]
    reference: float
    reconstructed: float

    @property
    def rmse(self):
        return math.sqrt(self.error_squared/self.elements)

    @property
    def relative_error(self):
        if not self.squared_norm:
            return 0. if not self.error_squared else None
        return math.sqrt(self.error_squared/self.squared_norm)

    def describe(self):
        return {**asdict(self), "rmse": self.rmse, "relative_error": self.relative_error}


@dataclass(frozen=True, slots=True)
class Fit:
    bank: Bank
    source_plan_sha256: str
    target_sha256: str
    calibration_sha256: str | None
    merged_graph_sha256: str
    selection: Selection
    work: int
    reconstructions: tuple[Reconstruction, ...]

    @property
    def maximum_absolute(self):
        return max(r.maximum_absolute for r in self.reconstructions)

    @property
    def rmse(self):
        errors = math.fsum(r.error_squared for r in self.reconstructions)
        return math.sqrt(errors/sum(r.elements for r in self.reconstructions))

    @property
    def weighted_residual_squared(self):
        return math.fsum(r.weighted_error_squared for r in self.reconstructions)

    def describe(self):
        return {
            "method": "reduced-svd-fp64", "source_plan_sha256": self.source_plan_sha256,
            "target_sha256": self.target_sha256, "calibration_sha256": self.calibration_sha256,
            "merged_graph_sha256": self.merged_graph_sha256, "bank": self.bank.describe(),
            "selection": self.selection.describe(), "work": self.work,
            "weighted_residual_squared": self.weighted_residual_squared,
            "maximum_absolute": self.maximum_absolute, "rmse": self.rmse,
            "reconstructions": [r.describe() for r in self.reconstructions],
        }


def _targets(plan, weights):
    if not isinstance(weights, Mapping) or set(weights) != plan.base.keys():
        raise InvalidIR("provide one tuned tensor per selected projection weight")
    result = {}
    for name, source in plan.base.items():
        t = weights[name]
        if (type(t) is not Tensor or not t.type.dtype.floating
                or t.type.shape != source.type.shape):
            raise InvalidIR(f"{name}: expected floating target in original projection shape")
        if not np.isfinite(t.array()).all():
            raise InvalidIR(f"{name}: nonfinite tuned weight")
        result[name] = t
    return result


def _logical(g, tensor):
    x = tensor.array().astype(np.float64)
    return (x.T if g.transpose else x).reshape(g.matrix_shape)


def _feature_weights(g, weights):
    if weights is None:
        return 1.
    return weights[g.weight].array().astype(np.float64)[..., None, :]


def _decompose(g, target, base, weights):
    delta = _logical(g, target)
    delta -= _logical(g, base)
    delta *= _feature_weights(g, weights)
    try:
        u, sigma, vh = np.linalg.svd(delta, full_matrices=False)
    except np.linalg.LinAlgError as exc:
        raise ArithmeticError(f"{g.weight}: singular value decomposition did not converge") from exc
    if not np.isfinite(sigma).all():
        raise ArithmeticError(f"{g.weight}: nonfinite singular value")
    # Singular vectors have arbitrary signs. Anchor each retained pair
    # by the largest absolute entry of its left vector. Degenerate
    # subspaces can still differ across linear algebra implementations.
    pivots = np.argmax(np.abs(u), axis=-2, keepdims=True)
    signs = np.sign(np.take_along_axis(u, pivots, axis=-2))
    u *= signs
    vh *= signs.swapaxes(-2, -1)
    return u, sigma, vh


def _curve(layer, sigma, minimum):
    g = layer.geometry
    # Form suffixes from smallest to largest singular values so tiny
    # residuals do not disappear by subtracting from the initial norm.
    energy = np.square(sigma).reshape(g.groups, g.rank_limit).sum(axis=0)
    tails = np.cumsum(energy[::-1])[::-1]
    residuals = tuple(float(x) for x in tails[:layer.target.rank+1])
    if layer.target.rank == g.rank_limit:
        residuals += (0.,)
    fixed = 0 if layer.magnitude is None else layer.types[layer.magnitude].nbytes
    return Curve(g.weight, g.per_rank*layer.dtype.bytes, residuals, fixed, minimum)


def _factors(layer, decomposition, target, weights):
    g = layer.geometry
    rank = layer.target.rank
    u, sigma, vh = decomposition
    # Invert the diagonal scaling on the right factor only. Rebalance
    # each rank-one pair by equalizing its two Euclidean norms.
    right = vh[..., :rank, :]/_feature_weights(g, weights)
    lengths = np.linalg.norm(right, axis=-1)
    amplitude = np.sqrt(lengths*(sigma[..., :rank]/layer.target.scale))
    left = u[..., :, :rank]*amplitude[..., None, :]
    right *= (amplitude/lengths)[..., :, None]
    types = layer.types
    values = {
        layer.a: Tensor.from_array(right, types[layer.a]),
        layer.b: Tensor.from_array(left, types[layer.b]),
    }
    if layer.magnitude is not None:
        norm = np.linalg.norm(_logical(g, target), axis=-1)
        magnitude = np.maximum(norm, layer.target.floor)
        values[layer.magnitude] = Tensor.from_array(magnitude, types[layer.magnitude])
    return values


def _check(g, target, reconstructed, weights):
    actual = _logical(g, reconstructed)
    expected = _logical(g, target)
    error = actual-expected
    absolute = g.physical(np.abs(error))
    coordinate = tuple(int(n) for n in np.unravel_index(absolute.argmax(), absolute.shape))
    return Reconstruction(
        g.weight, expected.size, float(np.square(expected).sum()), float(np.square(error).sum()),
        float(np.square(error*_feature_weights(g, weights)).sum()), float(absolute[coordinate]),
        coordinate, float(g.physical(expected)[coordinate]), float(g.physical(actual)[coordinate]),
    )


def replan(plan, targets):
    recipe = Recipe(targets, plan.recipe.policy)
    if recipe == plan.recipe:
        return plan
    dynamic = {p.geometry.weight: plan.base[p.geometry.weight] for p in plan.layers
               if not p.geometry.constant}
    return Plan(plan.source, recipe, dynamic)


def fit(plan, tuned, *, byte_limit=None, calibration=None, budget=FitBudget(), search=Search()):
    """Fit additive matrix updates and measure their actual merged accuracy.

    A byte limit enables a global rank search, with the recipe ranks
    as ceilings. Without a limit every requested rank is preserved.
    Optional activation weighting approximates squared projection
    error under a diagonal input second moment. Search scores are
    computed before rounding, and before DoRA row normalization.
    """
    if type(plan) is not Plan or type(budget) is not FitBudget or type(search) is not Search:
        raise InvalidIR("expected checked adapter plan, fit and rank budgets")
    if calibration is not None and type(calibration) is not Calibration:
        raise InvalidIR("expected feature calibration or none")
    limit = plan.parameter_bytes if byte_limit is None else byte_limit
    integer(limit, "adapter byte limit", 1, MAX_ADDRESS)
    minimum = sum(p.parameter_bytes-(p.target.rank-1)*p.geometry.per_rank*p.dtype.bytes
                  for p in plan.layers)
    if limit < minimum:
        raise InvalidIR("minimum ranks exceed the parameter byte limit")
    work = budget.admit(plan)
    weights = None if calibration is None else calibration.validate(plan)
    targets = _targets(plan, tuned)
    matrices = {}
    curves = []
    for layer in plan.layers:
        g = layer.geometry
        factors = _decompose(g, targets[g.weight], plan.base[g.weight], weights)
        matrices[g.weight] = factors
        curves.append(_curve(layer, factors[1], layer.target.rank if byte_limit is None else 1))
    selection = select(curves, limit, search=search)
    ranks = selection.ranks
    selected = replan(plan, [replace(t, rank=ranks[t.weight]) for t in plan.recipe.targets])
    values = {}
    for layer in selected.layers:
        name = layer.geometry.weight
        values.update(_factors(layer, matrices.pop(name), targets[name], weights))
    bank = selected.bind(values)
    merged = bank.merge_reference()
    diagnostics = tuple(
        _check(p.geometry, targets[name], merged.values[name].value, weights)
        for p in selected.layers for name in (p.geometry.weight,)
    )
    return Fit(bank, plan.digest, digest(targets), None if weights is None else digest(weights),
               fingerprint(merged), selection, work, diagnostics)
