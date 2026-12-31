# SPDX-License-Identifier: Apache-2.0
"""Activation-aware two-of-four selection and optional local least-squares refits.

Each candidate is scored on the calibration vectors after rounding the
retained pair to the actual storage format. Error here is local to one
four-feature contribution. Different feature groups can interfere when
summed, so deployed graphs require a separate end-to-end comparison.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math

import numpy as np

from ..ir import ArithmeticFault, DType, InvalidIR, Layout, Tensor, TensorType
from ..ir.types import integer
from .codec import Packed
from .geometry import Geometry, alternatives, positions


# One block of residuals fits in 512 KiB of binary64. The sample cap
# keeps a single least-squares factorization small independently of K.
_RESIDUALS = 65536
_MAX_VECTORS = 8192


@dataclass(frozen=True, slots=True)
class FitPolicy:
    """Bounds apply before any widening, concatenation or candidate evaluation."""

    refit: bool = False
    ridge: float = 0.
    max_vectors: int = 1024
    max_elements: int = 4 << 20
    max_work: int = 256 << 20

    def __post_init__(self):
        if type(self.refit) is not bool:
            raise InvalidIR("refit must be boolean")
        if (type(self.ridge) not in (int, float) or not 0 <= self.ridge <= 1.e8
                or self.ridge and not self.refit):
            raise InvalidIR("relative ridge must be in [0, 1e8] and requires refitting")
        object.__setattr__(self, "ridge", float(self.ridge))
        integer(self.max_vectors, "calibration vector limit", 1, _MAX_VECTORS)
        integer(self.max_elements, "calibration element limit", 1, 1 << 28)
        integer(self.max_work, "calibration work limit", 1, (1 << 63)-1)

    def admit(self, geometry: Geometry, samples: tuple[TensorType, ...]):
        if type(geometry) is not Geometry or geometry.source.rank != 2:
            raise InvalidIR("calibration requires one rank-two weight matrix")
        if (type(samples) is not tuple or not 1 <= len(samples) <= self.max_vectors
                or any(type(t) is not TensorType for t in samples)):
            raise InvalidIR("expected a bounded, nonempty tuple of activation types")
        for t in samples:
            if t.rank < 1 or t.shape[-1] != geometry.length or t.dtype is not geometry.source.dtype:
                raise InvalidIR("activation features must match the weight dtype and final axis")
        elements = sum(t.numel for t in samples)
        vectors = elements // geometry.length
        if vectors > self.max_vectors or elements + geometry.source.numel > self.max_elements:
            raise InvalidIR("sparse calibration exceeds vector or element budget")
        full = geometry.length//4
        candidates = full*6 + (len(alternatives(geometry.final)) if geometry.final != 4 else 0)
        # One candidate error processes up to four products per row
        # and vector. Charge a second evaluation and a small solve if
        # refitting. A final gather checks all chosen masks separately.
        work = vectors*candidates*(4*geometry.rows*(1+self.refit) + 32*self.refit)
        work += geometry.source.numel + elements
        if work > self.max_work:
            raise InvalidIR(f"sparse calibration requires {work} work units, limit {self.max_work}")
        return Admission(vectors, elements, candidates, work)


@dataclass(frozen=True, slots=True)
class Admission:
    vectors: int
    activation_elements: int
    patterns_per_row: int
    work: int


@dataclass(frozen=True, slots=True)
class Fit:
    packed: Packed
    policy: FitPolicy
    budget: Admission
    source_sha256: str
    sample_sha256: tuple[str, ...]
    magnitude_error: float
    selected_error: float
    fitted_error: float
    refitted_groups: int

    @property
    def local_rms(self):
        g = self.packed.geometry
        return math.sqrt(self.fitted_error/(self.budget.vectors*g.rows*g.groups))

    def describe(self):
        return {
            "policy": asdict(self.policy), "bounds": asdict(self.budget),
            "source_sha256": self.source_sha256, "activation_sha256": self.sample_sha256,
            "local_sum_squared": {
                "magnitude": self.magnitude_error, "selected": self.selected_error,
                "final": self.fitted_error,
            },
            "local_rms": self.local_rms, "refitted_groups": self.refitted_groups,
            "packed": self.packed.describe(),
        }


def _rounded(values, kind: DType):
    """Nearest integer ties to even and finite clipping before storage conversion."""
    if kind.integral:
        return np.clip(np.rint(values), *kind.bounds)
    limit = 65504. if kind is DType.FP16 else float.fromhex("0x1.fep127")
    bounded = np.clip(values, -limit, limit)
    return Tensor.from_array(bounded, dtype=kind).array().astype(np.float64)


def _coefficients(samples, kept, ridge):
    """Solve for the minimum-norm correction from discarded to retained features.

    Normalize by the largest activation in the group. Ridge is relative
    to one vector's squared peak and penalizes the correction rather
    than shrinking the original retained weights toward zero.
    """
    dropped = tuple(k for k in range(samples.shape[1]) if k not in kept)
    scale = np.max(np.abs(samples))
    if not scale:
        return dropped, None
    matrix = samples/scale
    design = matrix[:, kept]
    target = matrix[:, dropped]
    if ridge:
        diagonal = math.sqrt(ridge*len(matrix))
        design = np.vstack((design, np.eye(2)*diagonal))
        target = np.vstack((target, np.zeros((2, len(dropped)))))
    try:
        correction = np.linalg.lstsq(design, target, rcond=None)[0]
    except np.linalg.LinAlgError as exc:
        raise ArithmeticFault("local sparse calibration failed to converge") from exc
    if not np.isfinite(correction).all():
        raise ArithmeticFault("local sparse calibration produced nonfinite coefficients")
    return dropped, correction


def _error(weights, samples, kept, represented):
    # Subtract the weights first. Computing two large nearly equal
    # projections separately would erase small contributions.
    delta = weights.copy()
    delta[:, kept] -= represented
    errors = delta @ samples.T
    return np.einsum("ij,ij->i", errors, errors)


def _choose(weights, samples, kind, policy):
    """Find one retained pair per output row for this feature group."""
    rows, width = weights.shape
    count = min(2, width)
    masks = np.zeros(rows, dtype=np.uint8)
    values = np.empty((rows, count), dtype=np.float64)
    if width <= 2:
        masks.fill(3)
        return masks, weights, 0., 0., 0., 0
    best = np.full(rows, np.inf)
    plain = np.full(rows, np.inf)
    magnitude = np.empty(rows)
    changed = np.zeros(rows, dtype=np.bool_)
    baseline = np.argsort(-np.abs(weights), axis=1, kind="stable")[:, :2]
    greedy = (1 << baseline[:, 0]) | (1 << baseline[:, 1])
    chunk = max(1, _RESIDUALS // len(samples))
    for mask in alternatives(width):
        kept = positions(mask, width)
        dropped, transform = _coefficients(samples, kept, policy.ridge) if policy.refit else ((), None)
        for first in range(0, rows, chunk):
            region = slice(first, first+chunk)
            w = weights[region]
            represented = w[:, kept]
            score = _error(w, samples, kept, represented)
            # The magnitude benchmark is one of these very candidates.
            np.copyto(magnitude[region], score, where=greedy[region] == mask)
            np.minimum(plain[region], score, out=plain[region])
            fitted = np.zeros(len(w), dtype=np.bool_)
            if transform is not None:
                tentative = _rounded(represented+w[:, dropped] @ transform.T, kind)
                adjusted = _error(w, samples, kept, tentative)
                fitted = adjusted < score
                represented[fitted] = tentative[fitted]
                score[fitted] = adjusted[fitted]
            # Preserve lexicographic mask order on ties. An unadjusted
            # pair wins against a refit with identical residual.
            improve = score < best[region]
            improve |= (score == best[region]) & changed[region] & ~fitted
            np.copyto(values[region], represented, where=improve[:, None])
            np.copyto(masks[region], mask, where=improve)
            np.copyto(best[region], score, where=improve)
            np.copyto(changed[region], fitted, where=improve)
    if not np.isfinite(best).all() or np.any(best > plain) or np.any(plain > magnitude):
        raise ArithmeticFault("inconsistent two-of-four calibration objective")
    return (masks, values, float(magnitude.sum()), float(plain.sum()), float(best.sum()),
            int(np.count_nonzero(changed)))


def calibrate(source: Tensor, samples: tuple[Tensor, ...], *, policy: FitPolicy = FitPolicy(),
              layout: Layout | str = Layout.ROW):
    """Fit rows to activation vectors. Each input has shape [..., K]."""
    if (type(source) is not Tensor or type(policy) is not FitPolicy
            or type(samples) is not tuple or not 1 <= len(samples) <= policy.max_vectors
            or any(type(t) is not Tensor for t in samples)):
        raise InvalidIR("expected a weight tensor, calibration policy and activation tuple")
    g = Geometry(source.type)
    budget = policy.admit(g, tuple(s.type for s in samples))
    target = g.values.relayout(layout)
    weights = source.array().astype(np.float64)
    vectors = np.concatenate([s.array().reshape(-1, g.length) for s in samples]).astype(np.float64)
    if not np.isfinite(weights).all() or not np.isfinite(vectors).all():
        raise ArithmeticFault("sparse calibration requires finite weights and activations")
    values = np.empty(target.shape, dtype=np.float64)
    masks = np.empty(g.masks.shape, dtype=np.uint8)
    magnitude = selected = fitted = 0.
    changes = 0
    for index in range(g.groups):
        start = index*4
        columns = slice(start, start+4)
        choice = _choose(weights[:, columns], vectors[:, columns], target.dtype, policy)
        mask, pair, greedy, plain, score, updated = choice
        values[:, 2*index:2*index+pair.shape[1]] = pair
        masks[:, index] = mask
        magnitude += greedy
        selected += plain
        fitted += score
        changes += updated
    if target.dtype.integral:
        values = values.astype(np.int32)
    packed = Packed(Tensor.from_array(values, target), Tensor.from_array(masks, g.masks), g.length)
    return Fit(packed, policy, budget, source.digest(), tuple(s.digest() for s in samples),
               magnitude, selected, fitted, changes)
