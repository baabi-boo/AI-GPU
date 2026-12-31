# SPDX-License-Identifier: Apache-2.0
"""Causal and local attention masks evaluated one page at a time."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from .errors import NumericalError, boolean, check, integer, number


def alibi_slopes(heads):
    """Head slopes in the original interleaved order for non-powers of two."""
    heads = integer(heads, "heads", 1, 65536)
    base = 1 << (heads.bit_length() - 1)
    step = math.exp2(-8.0 / base)
    regular = [step ** i for i in range(1, base + 1)]
    step2 = math.exp2(-4.0 / base)
    return tuple(regular + [step2 ** (2 * i + 1) for i in range(heads - base)])


@dataclass(frozen=True, slots=True)
class Policy:
    causal: bool = True
    window: int | None = None
    sink: int = 0
    scale: float | None = None
    softcap: float | None = None
    slopes: tuple[float, ...] | None = None

    def __post_init__(self):
        boolean(self.causal, "causal")
        if self.window is not None:
            object.__setattr__(self, "window", integer(self.window, "local window", 1, 1 << 31))
        object.__setattr__(self, "sink", integer(self.sink, "sink length", 0, 1 << 31))
        for key in ("scale", "softcap"):
            value = getattr(self, key)
            if value is not None:
                value = number(value, key, 1e-30, 1e30)
                object.__setattr__(self, key, value)
        if self.slopes is not None:
            check(isinstance(self.slopes, (tuple, list, np.ndarray)) and
                  0 < len(self.slopes) <= 65536, "expected ALiBi slopes")
            slopes = tuple(number(value, "ALiBi slope", 0, 1e20) for value in self.slopes)
            object.__setattr__(self, "slopes", slopes)

    def ranges(self, positions, length):
        """Conservative union of visible key ranges for a tile of queries."""
        start = 0
        stop = length
        if self.causal:
            stop = min(stop, int(np.max(positions)) + 1)
        if self.window is not None:
            start = max(0, int(np.min(positions)) + 1 - self.window)
            if not self.causal:
                stop = min(stop, int(np.max(positions)) + self.window)
        sink_end = min(self.sink, length)
        if self.causal:
            sink_end = min(sink_end, stop)
        if start <= sink_end:
            yield 0, max(stop, sink_end)
        else:
            if sink_end:
                yield 0, sink_end
            if start < stop:
                yield start, stop

    def visibility(self, positions, keys):
        distance = positions[:, None] - keys[None, :]
        visible = distance >= 0 if self.causal else np.ones_like(distance, dtype=bool)
        if self.window is not None:
            visible &= (np.abs(distance) < self.window) | (keys[None, :] < self.sink)
        return visible, distance


class Mask:
    """Broadcast an optional boolean or additive mask to [query, head, key]."""

    def __init__(self, data, queries, heads, length):
        self.data = None
        if data is None:
            return
        check(isinstance(data, np.ndarray) and data.ndim in (1, 2, 3),
              "mask needs one, two or three axes")
        check(data.dtype.kind in "bf", "expected boolean or floating mask")
        if data.dtype.kind == "f":
            check(not np.any(np.isnan(data) | np.isposinf(data)), "invalid additive mask")
        if data.ndim == 1:
            data = data[None, None, :]
        elif data.ndim == 2:
            data = data[:, None, :]
        shape = queries, heads, length
        check(all(actual in (1, expected) for actual, expected in zip(data.shape, shape)),
              f"mask cannot broadcast to {shape}")
        self.data = np.broadcast_to(data, shape)

    def apply(self, scores, start, lo, hi):
        if self.data is None:
            return
        count = len(scores)
        portion = self.data[start:start + count, :, lo:hi].reshape(scores.shape)
        if portion.dtype.kind == "b":
            np.copyto(scores, -np.inf, where=~portion)
        else:
            scores += portion
            check(not np.any(np.isneginf(scores) & np.isfinite(portion)),
                  "additive mask underflow", NumericalError)
