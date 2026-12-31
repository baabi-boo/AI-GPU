# SPDX-License-Identifier: Apache-2.0
"""Deterministic per-row calibration with an explicit stored-scale objective."""

from __future__ import annotations

import numpy as np

from ..errors import InvalidRequest, NumericalError, check


def channel_energy(energy, width):
    """Validate the original diagonal before any floating-point rescaling."""
    if energy is None:
        return np.ones(width, dtype=np.float64)
    check(isinstance(energy, np.ndarray) and energy.shape == (width,) and
          energy.dtype.kind == "f" and energy.dtype.itemsize <= 8,
          "expected one floating-point importance value per input")
    check(np.isfinite(energy).all() and np.all(energy >= 0), "invalid input energy")
    maximum = float(np.max(energy))
    if maximum == 0:
        raise InvalidRequest("all input channels have zero energy")
    return energy.astype(np.float64)


def group_order(energy, plan):
    """Return the order used for fitting and the inverse per-input group labels."""
    index = np.arange(plan.inputs, dtype=np.int32)
    if not plan.indexed:
        return index, None
    permutation = np.argsort(-energy, kind="stable").astype(np.int32)
    inverse = np.empty_like(index)
    inverse[permutation] = index // plan.group
    return permutation, inverse


class Fit:
    """Search clipping ranges, zero points and least-squares scale updates.

    Candidates are evaluated with the requested storage precision. Updates
    improve each row independently. A tie keeps the earlier candidate.
    """

    def __init__(self, recipe, matrix, energy):
        self.recipe = recipe
        self.weight = matrix.astype(np.float64)
        # Normalize only this group. Extremely different energies across
        # groups must not turn an observed group into an unobserved one.
        maximum = float(np.max(energy))
        self.energy = energy / maximum if maximum else np.ones_like(energy)
        self.scale_dtype = np.dtype("<f2" if recipe.scale_type == "F16" else "<f4")
        limits = np.finfo(self.scale_dtype)
        self.minimum = float(limits.smallest_subnormal)
        # Every possible decoded weight must be finite in FP32. Round
        # down once to keep the upper bound stable after conversion.
        largest = np.float32(float(np.finfo(np.float32).max) / recipe.maximum)
        self.maximum = min(float(limits.max), float(np.nextafter(largest, np.float32(0))))
        count = len(matrix)
        self.loss = np.full(count, np.inf)
        self.scales = np.empty(count, dtype=self.scale_dtype)
        self.zeros = np.empty(count, dtype=np.uint8)
        self.codes = np.empty(matrix.shape, dtype=np.uint8)

    def _representable(self, scale):
        scale = np.clip(scale, self.minimum, self.maximum)
        return scale.astype(self.scale_dtype).astype(np.float64)

    def _assign(self, scale, zero):
        # Round signed code values before adding the zero point. This
        # preserves ties-to-even around zero with odd zero points.
        codes = np.rint(self.weight / scale[:, None])
        codes += zero[:, None]
        np.clip(codes, 0, self.recipe.maximum, out=codes)
        centered = codes - zero[:, None]
        decoded = centered.astype(np.float32) * scale[:, None].astype(np.float32)
        residual = self.weight - decoded
        loss = np.sum(residual * residual * self.energy, axis=1, dtype=np.float64)
        better = loss < self.loss
        self.loss[better] = loss[better]
        self.scales[better] = scale[better]
        self.zeros[better] = zero[better]
        self.codes[better, :] = codes[better, :]
        return centered

    def _refine(self, scale, zero):
        centered = self._assign(scale, zero)
        for _ in range(self.recipe.refinements):
            weighted = centered * self.energy
            numerator = np.sum(weighted * self.weight, axis=1, dtype=np.float64)
            denominator = np.sum(weighted * centered, axis=1, dtype=np.float64)
            # If no channel contributes, retain the last well-defined scale.
            optimum = np.divide(numerator, denominator, out=scale.copy(), where=denominator > 0)
            updated = self._representable(optimum)
            if np.array_equal(scale, updated):
                break
            scale = updated
            centered = self._assign(scale, zero)

    def _zero_offsets(self):
        yield 0
        for distance in range(1, self.recipe.zero_radius + 1):
            yield -distance
            yield distance

    def solve(self):
        lo = np.minimum(self.weight.min(axis=1), 0.0)
        hi = np.maximum(self.weight.max(axis=1), 0.0)
        if self.recipe.symmetric:
            midpoint = (self.recipe.maximum + 1) // 2
            span = np.maximum(-lo / midpoint, hi / (midpoint - 1))
        else:
            span = (hi - lo) / self.recipe.maximum
        span[span == 0] = 1.0
        fractions = np.linspace(1., self.recipe.min_range, self.recipe.clip_steps + 1)
        for retained in fractions:
            scale = self._representable(span * retained)
            if self.recipe.symmetric:
                self._refine(scale, np.full(len(span), midpoint, dtype=np.float64))
                continue
            origin = np.rint((-lo * retained) / scale)
            for offset in self._zero_offsets():
                zero = np.clip(origin + offset, self.recipe.minimum_zero, self.recipe.maximum)
                self._refine(scale, zero)
        check(np.isfinite(self.loss).all(), "calibration produced no finite candidate", NumericalError)
        return self.codes, self.zeros, self.scales
