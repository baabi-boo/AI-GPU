# SPDX-License-Identifier: Apache-2.0
"""Deterministic binary64 reductions for repeated row IDs, pooling and pullbacks."""

from __future__ import annotations

import math

import numpy as np


def publish(values, name):
    """Round once to a finite FP32 result."""
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        result = np.asarray(values, dtype=np.float32, order="C")
    if not np.all(np.isfinite(result)):
        raise OverflowError(f"{name} exceeds FP32 range")
    return result


class Accumulator:
    """Each component has a leading value and a residual.

    The wire format contains both words, so cancellation at an owner
    can reveal a small contribution originating on another worker.
    """

    def __init__(self, rows, width):
        self.values = np.zeros((rows, width, 2), dtype="<f8")

    def add(self, index, terms):
        pair = self.values[index]
        high = pair[:, 0]
        low = pair[:, 1]
        total = high + terms
        error = np.where(np.abs(high) >= np.abs(terms), (high - total) + terms,
                         (terms - total) + high)
        low += error
        high[:] = total

    def result(self):
        return self.values[:, :, 0] + self.values[:, :, 1]

    def packets(self):
        shape = self.values.shape
        return self.values.view(np.int8).reshape(shape[0], shape[1] * 16)

    def merge(self, positions, data):
        width = self.values.shape[1]
        if data.shape != (positions.size, width * 16) or data.dtype != np.int8:
            raise ValueError("wrong row-gradient packet shape")
        pairs = data.view("<f8").reshape(positions.size, width, 2)
        if not np.all(np.isfinite(pairs)):
            raise ValueError("nonfinite row-gradient partial")
        with np.errstate(over="raise", invalid="raise"):
            for index, (high, low) in zip(positions, pairs.transpose(0, 2, 1)):
                self.add(index, high)
                self.add(index, low)


def inner(left, right):
    # Input components are FP32. Each individual product fits exactly
    # in binary64 before the compensated reduction.
    return math.fsum(float(x) * float(y) for x, y in zip(left, right))
