# SPDX-License-Identifier: Apache-2.0
"""Quantization diagnostics measured directly on packed and original arrays."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math

import numpy as np

from ..ir.tensor import ArithmeticFault, Tensor
from ..ir.types import InvalidIR
from .bits import group_factors, unpack_codes
from .packing import Packed
from .windows import Source


@dataclass(frozen=True, slots=True)
class Distribution:
    elements: int
    zeros: int
    signed_zeros: int
    subnormals: int
    largest_magnitude: int
    positive: int
    negative: int
    scale_counts: tuple[tuple[int, int], ...]
    element_counts: tuple[tuple[int, int], ...]

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Peak:
    position: tuple[int, ...]
    original: float
    unpacked: float
    error: float


@dataclass(frozen=True, slots=True)
class Quality:
    distribution: Distribution
    exact: int
    nonzero_to_zero: int
    outside_range: int
    original_energy: float
    quantized_energy: float
    inner_product: float
    absolute_error: float
    squared_error: float
    maximum_absolute: Peak
    maximum_relative: Peak | None

    @property
    def cosine(self) -> float | None:
        if self.original_energy == 0 or self.quantized_energy == 0:
            return None
        ratio = self.inner_product / math.sqrt(self.original_energy*self.quantized_energy)
        return min(1., max(-1., ratio))

    @property
    def mse(self):
        return self.squared_error / self.distribution.elements

    @property
    def mae(self):
        return self.absolute_error / self.distribution.elements

    @property
    def sqnr_db(self) -> float | None:
        if self.original_energy == 0 or self.squared_error == 0:
            return None
        return 10*math.log10(self.original_energy/self.squared_error)

    def describe(self):
        return {**asdict(self), "mse": self.mse, "mae": self.mae,
                "cosine": self.cosine, "sqnr_db": self.sqnr_db}


class _Histogram:
    def __init__(self, data: Packed):
        self.kind = data.blocks.format
        self.levels = np.zeros(self.kind.element.encoding.mask+1, dtype=np.int64)
        self.scales = np.zeros(256, dtype=np.int64)

    def add(self, raw, scales, width):
        decoded = unpack_codes(raw, self.kind.element, width)
        self.levels += np.bincount(decoded.ravel(), minlength=self.levels.size)
        self.scales += np.bincount(scales.ravel(), minlength=self.scales.size)

    def result(self):
        field = self.kind.element.encoding
        mid = field.sign
        counts = self.levels[:mid] + self.levels[mid:]

        def entries(histogram):
            return tuple((i, int(v)) for i, v in enumerate(histogram) if v)

        return Distribution(int(self.levels.sum()), int(counts[0]), int(self.levels[mid]),
                            int(counts[1:field.subnormals+1].sum()), int(counts[field.largest]),
                            int(self.levels[1:mid].sum()), int(self.levels[mid+1:].sum()),
                            entries(self.scales), entries(self.levels))


def distribution(data: Packed) -> Distribution:
    counts = _Histogram(data)
    for tile, raw, scales, _ in data.tiles():
        counts.add(raw, scales, tile.width)
    return counts.result()


def _peak(previous: Peak | None, window, error, before, after):
    index = int(error.argmax())
    location = divmod(index, window.width)
    value = float(error[location])
    if value < 0:
        return previous
    point = window.coordinates(*location)
    if previous is None or value > previous.error or (value == previous.error and point < previous.position):
        return Peak(point, float(before[location]), float(after[location]), value)
    return previous


def compare(source: Tensor, data: Packed) -> Quality:
    """Byte-exact match count refers to widened FP32, including signed zero."""
    if type(data) is not Packed or type(source) is not Tensor:
        raise InvalidIR("expected a source tensor and a packed reconstruction")
    original = Source(data.blocks, source)
    counts = _Histogram(data)
    signal, reconstructed, pair, l1, l2 = [], [], [], [], []
    exact = lost = clipped = 0
    absolute = relative = None
    kind = data.blocks.format
    for window, raw, scales, decoded in data.tiles():
        samples = original.read(window)
        if not np.isfinite(samples).all():
            raise ArithmeticFault("quality comparison requires a finite source")
        counts.add(raw, scales, window.width)
        exact += int(np.count_nonzero(samples.view("<u4") == decoded.view("<u4")))
        lost += int(np.count_nonzero((samples != 0) & (decoded == 0)))
        factors = group_factors(scales, kind, samples.shape)
        clipped += int(np.count_nonzero(np.abs(samples) > factors * kind.element.encoding.maximum))
        a = samples.astype(np.float64)
        b = decoded.astype(np.float64)
        signal.append(float(np.sum(a*a)))
        reconstructed.append(float(np.sum(b*b)))
        pair.append(float(np.sum(a*b)))
        difference = np.abs(a-b)
        l1.append(float(np.sum(difference)))
        l2.append(float(np.sum(difference*difference)))
        absolute = _peak(absolute, window, difference, a, b)
        # Undefined relative errors at an original zero are excluded.
        ratios = np.full_like(difference, -1.)
        np.divide(difference, np.abs(a), out=ratios, where=(a != 0))
        relative = _peak(relative, window, ratios, a, b)
    return Quality(counts.result(), exact, lost, clipped,
                   math.fsum(signal), math.fsum(reconstructed), math.fsum(pair),
                   math.fsum(l1), math.fsum(l2), absolute, relative)
