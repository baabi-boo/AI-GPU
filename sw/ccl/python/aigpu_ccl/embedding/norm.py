# SPDX-License-Identifier: Apache-2.0
"""Partition-independent squared norms of already rounded FP32 row gradients."""

import math

import numpy as np


# Every finite FP32 value is an integer multiple of 2**-149.
# Even the largest exponent, significand and signed-31-bit table
# extents give fewer than 554 + 62 bits for the sum of squares.
MAX_SQUARE = ((1 << 24) - 1) ** 2 << 506
PACKED_BYTES = 80
_BLOCK = 1 << 15


def _small(words):
    total = 0
    for word in words:
        bits = int(word)
        exponent = (bits >> 23) & 255
        if exponent == 255:
            raise ValueError("non-finite row gradient")
        significand = bits & 0x7fffff
        if exponent:
            significand |= 1 << 23
        total += significand ** 2 << (2 * max(0, exponent - 1))
    return total


def _block(words):
    # Bin by exponent. Each square has at most 48 bits so up to
    # 32768 terms fit exactly even if they all land in one bucket.
    exponent = ((words >> 23) & 255).astype(np.uint8)
    if np.any(exponent == 255):
        raise ValueError("non-finite row gradient")
    significand = (words & 0x7fffff).astype(np.uint64)
    significand[exponent != 0] |= 1 << 23
    significand *= significand
    partial = np.zeros(255, dtype=np.uint64)
    np.add.at(partial, exponent, significand)
    return sum(int(value) << (2 * max(0, e - 1))
               for e, value in enumerate(partial) if value)


def squares(values):
    """Sum FP32 squares in units of 2**-298 with bounded block scratch."""
    if values.dtype != np.float32 or not values.flags.c_contiguous:
        raise TypeError("expected native contiguous FP32 row gradients")
    words = values.reshape(-1).view(np.uint32)
    total = 0
    for start in range(0, words.size, _BLOCK):
        part = words[start:start + _BLOCK]
        total += _small(part) if part.size < 128 else _block(part)
    return total


def finish(units):
    """Round the globally summed squares to binary64 once before taking the root."""
    return math.sqrt(units / (1 << 298))
