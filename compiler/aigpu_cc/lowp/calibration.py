# SPDX-License-Identifier: Apache-2.0
"""Bounded per-group scale search against an explicit distortion objective."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math

import numpy as np

from ..ir.tensor import ArithmeticFault, Tensor
from ..ir.types import InvalidIR, integer
from .bits import choose_groups, decode_groups, encode_groups
from .formats import Format
from .geometry import Blocks
from .packing import Packed
from .windows import Plane, Source, Window, windows


@dataclass(frozen=True, slots=True)
class Search:
    """Radius zero uses the covering scale alone. Ties retain the nearest covering code."""

    metric: str = "mse"
    radius: int = 0

    def __post_init__(self):
        if type(self.metric) is not str or self.metric not in ("mse", "mae", "max_abs"):
            raise InvalidIR("expected mse, mae or max_abs as the scale objective")
        integer(self.radius, "scale search radius", 0, 32)

    @property
    def offsets(self):
        return (0,) + tuple(delta for i in range(1, self.radius+1) for delta in (-i, i))

    def work(self, blocks: Blocks) -> int:
        return math.prod(blocks.shape) * (2*self.radius + 1)

    def loss(self, original, reconstructed, group: int, weights=None):
        error = original.astype(np.float64) - reconstructed
        if self.metric == "mse":
            np.square(error, out=error)
        else:
            np.abs(error, out=error)
        if weights is not None:
            error *= weights
        starts = np.arange(0, error.shape[-1], group)
        if self.metric == "max_abs":
            return np.maximum.reduceat(error, starts, axis=-1)
        return np.add.reduceat(error, starts, axis=-1)

    def summarize(self, scores, count: int) -> float:
        if self.metric == "max_abs":
            return max(scores)
        return math.fsum(scores) / count

    def reduce(self, scores):
        return float(np.max(scores) if self.metric == "max_abs" else np.sum(scores))


@dataclass(frozen=True, slots=True)
class Report:
    """Scalar loss is per element for means and per tensor for max absolute error."""

    search: Search
    elements: int
    groups: int
    changed: int
    baseline: float
    loss: float
    offsets: tuple[tuple[int, int], ...]
    importance_sha256: str | None

    def __post_init__(self):
        if type(self.search) is not Search:
            raise InvalidIR("invalid calibration objective")
        integer(self.elements, "element count", 1, (1 << 48) - 1)
        integer(self.groups, "group count", 1, self.elements)
        integer(self.changed, "changed groups", 0, self.groups)
        if not math.isfinite(self.baseline) or not 0 <= self.loss <= self.baseline:
            raise InvalidIR("calibration loss exceeds baseline")
        if self.offsets != tuple(sorted(set(self.offsets))):
            raise InvalidIR("unordered calibration histogram")
        if len(dict(self.offsets)) != len(self.offsets) or sum(dict(self.offsets).values()) != self.groups:
            raise InvalidIR("incomplete calibration histogram")
        for shift, count in self.offsets:
            integer(shift, "scale offset", -self.search.radius, self.search.radius)
            integer(count, "offset count", 1, self.groups)
        if self.groups - dict(self.offsets).get(0, 0) != self.changed:
            raise InvalidIR("inconsistent scale change count")

    @property
    def reduction(self) -> float:
        return 0. if self.baseline == 0. else 1 - self.loss/self.baseline

    def describe(self):
        return {**asdict(self), "relative_reduction": self.reduction}


@dataclass(frozen=True, slots=True)
class Calibration:
    packed: Packed
    report: Report

    def describe(self):
        return {"packed": self.packed.describe(), "calibration": self.report.describe()}


class _Importance:
    def __init__(self, blocks: Blocks, value: Tensor | None):
        if value is None:
            self.data = None
            return
        if (type(value) is not Tensor or not value.type.dtype.floating
                or value.type.shape != (blocks.length,)):
            raise InvalidIR("importance must be a floating vector along the packed axis")
        self.data = Source(Blocks((blocks.length,), blocks.format), value)
        seen = False
        for tile in windows(self.data.blocks):
            numbers = self.data.read(tile)
            if not np.isfinite(numbers).all() or np.any(numbers < 0):
                raise ArithmeticFault("importance vector must be nonnegative and finite")
            seen |= bool(np.any(numbers > 0))
        if not seen:
            raise ArithmeticFault("importance vector has no positive weights")

    def read(self, tile: Window):
        if self.data is None:
            return None
        return self.data.read(Window(self.data.blocks, 0, 1, tile.start, tile.stop))


def _optimize(values, kind: Format, search: Search, weights):
    base = choose_groups(values, kind)
    chosen = base.copy()
    original_loss = None
    best = None
    for delta in search.offsets:
        if delta == 0:
            codes = base
        else:
            codes = np.clip(base.astype(np.int16) + delta,
                            kind.scale.lowest, kind.scale.highest).astype(np.uint8)
            if np.array_equal(codes, base):
                continue
        trial = encode_groups(values, codes, kind)
        decoded = decode_groups(trial, codes, kind, values.shape[-1])
        score = search.loss(values, decoded, kind.group, weights)
        if delta == 0:
            original_loss = score
            best = score.copy()
        else:
            # Strict comparison imposes deterministic ties, preserving
            # the covering code whenever there is no improvement.
            better = score < best
            np.copyto(chosen, codes, where=better)
            np.copyto(best, score, where=better)
    differences = chosen.astype(np.int16) - base
    payload = encode_groups(values, chosen, kind)
    return chosen, payload, differences, search.reduce(original_loss), search.reduce(best)


def calibrate(source: Tensor, format: Format | str, axis: int = -1, *,
              search: Search = Search(), importance: Tensor | None = None,
              max_work: int = 500_000_000) -> Calibration:
    """Calibrate one tensor. Weighting by per-channel importance is optional and explicit."""
    if type(source) is not Tensor or type(search) is not Search:
        raise InvalidIR("expected a tensor and scale search policy")
    blocks = Blocks(source.type.shape, format, axis)
    original = Source(blocks, source)
    work = search.work(blocks)
    if work > integer(max_work, "calibration work", 1, (1 << 63) - 1):
        raise InvalidIR(f"calibration needs {work} candidate elements, exceeds limit")
    weights = _Importance(blocks, importance)
    scales = Plane(blocks, scales=True)
    values = Plane(blocks)
    histogram = np.zeros(2*search.radius+1, dtype=np.int64)
    baseline, losses = [], []
    for window in windows(blocks):
        result = _optimize(original.read(window), blocks.format, search, weights.read(window))
        codes, data, differences, initial, final = result
        histogram += np.bincount(differences.ravel() + search.radius, minlength=len(histogram))
        baseline.append(initial)
        losses.append(final)
        scales.write(window, codes)
        values.write(window, data)
    elements, groups = source.type.numel, blocks.scales.numel
    report = Report(search, elements, groups, groups-int(histogram[search.radius]),
                    search.summarize(baseline, elements), search.summarize(losses, elements),
                    tuple((i-search.radius, int(n)) for i, n in enumerate(histogram) if n),
                    None if importance is None else importance.digest())
    return Calibration(Packed(blocks, values.tensor(), scales.tensor()), report)
