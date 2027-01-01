# SPDX-License-Identifier: Apache-2.0
"""Encode logical row tiles in GPTQ and AutoAWQ checkpoint order."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import gcd, sqrt

import numpy as np

from ..errors import array, check, readonly, state
from ..geometry import ceil_div
from .policy import Recipe
from .search import Fit, channel_energy, group_order


def fields(codes, bits):
    """Pack each row as a low-bit-first stream with canonical zero padding."""
    state(codes.dtype == np.uint8 and codes.ndim == 2 and bits in (2, 3, 4, 8),
          "invalid code matrix")
    state(int(codes.max()) < (1 << bits), "code too large for the selected format")
    rows, count = codes.shape
    output = np.zeros((rows, ceil_div(count * bits, 32)), dtype="<u4")
    period = 32 // gcd(32, bits)
    step = period * bits // 32
    for lane in range(min(period, count)):
        values = codes[:, lane::period].astype(np.uint32)
        first, shift = divmod(lane * bits, 32)
        end = first + step * values.shape[1]
        output[:, first:end:step] |= values << np.uint32(shift)
        if shift + bits > 32:
            output[:, first + 1:end + 1:step] |= values >> np.uint32(32 - shift)
    return output.view("<i4")


def gemm_words(codes):
    """Interleave each physical block of eight output channels."""
    state(codes.shape[1] % 8 == 0, "incomplete AWQ word")
    result = np.zeros((len(codes), codes.shape[1] // 8), dtype="<u4")
    for nibble, lane in enumerate((0, 2, 4, 6, 1, 3, 5, 7)):
        result |= codes[:, lane::8].astype(np.uint32) << np.uint32(4 * nibble)
    return result.view("<i4")


@dataclass(frozen=True, slots=True)
class Error:
    elements: int
    maximum: float
    squared: float
    signal: float
    weighted: float
    mass: float

    @property
    def rms(self):
        return sqrt(self.squared / self.elements) if self.elements else 0.

    @property
    def weighted_rms(self):
        return sqrt(self.weighted / self.mass) if self.mass else 0.

    def describe(self):
        return {**asdict(self), "rms": self.rms, "weighted_rms": self.weighted_rms}

    def __add__(self, other):
        if not isinstance(other, Error):
            return NotImplemented
        return Error(self.elements + other.elements, max(self.maximum, other.maximum),
                     self.squared + other.squared, self.signal + other.signal,
                     self.weighted + other.weighted, self.mass + other.mass)

    @classmethod
    def zero(cls):
        return cls(0, 0., 0., 0., 0., 0.)

    @classmethod
    def measure(cls, source, decoded, energy):
        x = source.astype(np.float64)
        residual = x - decoded
        squared = residual * residual
        return cls(source.size, float(np.max(np.abs(residual))), float(squared.sum()),
                   float(np.sum(x * x)), float(np.sum(squared * energy)),
                   float(energy.sum()) * len(source))


@dataclass(frozen=True, slots=True)
class Encoded:
    """A row tile. Group maps are per input and can be shared by all its neighbors."""

    recipe: Recipe
    codes: np.ndarray
    zeros: np.ndarray
    scales: np.ndarray
    group_index: np.ndarray | None
    error: Error

    def physical(self, prefix=""):
        """Return owned checkpoint matrices without copying a dense weight table."""
        plan = self.recipe.projection(*self.codes.shape, prefix=prefix)
        if self.recipe.format == "awq_gemm":
            weights = gemm_words(self.codes.T)
            zeros = gemm_words(self.zeros)
        else:
            weights = fields(self.codes, plan.bits).T.copy()
            zeros = fields(self.zeros - self.recipe.minimum_zero, plan.bits)
        result = {
            prefix + "qweight": weights,
            prefix + "qzeros": zeros,
            prefix + "scales": self.scales.copy(),
        }
        if self.group_index is not None:
            result[prefix + "g_idx"] = self.group_index.astype("<i4", copy=True)
        state(all(result[name].shape == shape for name, shape, _ in plan.components()),
              "packed component dimensions disagree with plan")
        return result

    def decode(self):
        """Expand the fitted affine model before serialization."""
        index = self.group_index
        if index is None:
            inputs = self.codes.shape[1]
            size = self.recipe.group_size if self.recipe.group_size > 0 else inputs
            index = np.arange(inputs) // size
        restored = self.codes.astype(np.float32)
        restored -= self.zeros[index].T
        restored *= self.scales[index].T
        return restored


def encode(matrix, recipe=Recipe(), *, energy=None):
    """Fit one complete group of output rows, retaining logical column order.

    Passing energy weights the objective by a diagonal estimate of the
    per-input second moment. A stable descending rank determines group
    membership when the recipe enables reordering.
    """
    check(isinstance(recipe, Recipe), "expected compression recipe")
    check(isinstance(matrix, np.ndarray) and matrix.ndim == 2, "expected rank-two weight tile")
    plan = recipe.projection(*matrix.shape)
    return fit_rows(matrix, recipe, plan, energy)


def fit_rows(matrix, recipe, plan, energy):
    """Fit a slice of the logical matrix, allowing partial output words on disk."""
    array(matrix, (len(matrix), plan.inputs), "weight tile", exact_dtype=np.float32)
    state(0 < len(matrix) <= plan.outputs, "invalid fit window")
    check(not recipe.reorder or energy is not None, "reordering requires input energy")
    energy = channel_energy(energy, plan.inputs)
    order, group_index = group_order(energy, plan)
    normalized = energy / float(np.max(energy))
    codes = np.empty(matrix.shape, dtype=np.uint8)
    zeros = np.empty((plan.groups, len(matrix)), dtype=np.uint8)
    scales = np.empty_like(zeros, dtype="<f2" if recipe.scale_type == "F16" else "<f4")
    error = Error.zero()
    for group in range(plan.groups):
        start = group * plan.group
        columns = order[start:start + plan.group]
        tile = np.ascontiguousarray(matrix[:, columns])
        fitter = Fit(recipe, tile, energy[columns])
        q, z, scale = fitter.solve()
        codes[:, columns] = q
        zeros[group] = z
        scales[group] = scale
        restored = (q.astype(np.float32) - z[:, None]) * scale[:, None]
        error += Error.measure(tile, restored, normalized[columns])
    return Encoded(recipe, readonly(codes), readonly(zeros), readonly(scales),
                   readonly(group_index) if group_index is not None else None, error)
