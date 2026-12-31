# SPDX-License-Identifier: Apache-2.0
"""Decode low-first signed I32 storage without arithmetic right shifts."""

from __future__ import annotations

from math import gcd

import numpy as np

from ..errors import InvalidModel, check, state


def unsigned(words):
    state(words.dtype == np.dtype("<i4") and words.ndim == 2, "invalid packed word matrix")
    return words.view("<u4")


def check_tail(words, total, bits, label):
    """Check unused high bits when a slice reaches the final physical word."""
    used = (total * bits) % 32
    if used:
        check(not np.any(unsigned(words)[:, -1] >> used), f"nonzero high padding in {label}", InvalidModel)


def unpack(words, bits, count, *, offset=0):
    """Extract FP32 codes for a window of adjacent fields per word stream.

    offset is measured in bits within the first requested word. Fields
    in a given lane of the repeating period share a shift and stride.
    A three-bit code may use the high bits of one word and low bits of
    the next. Slice boundaries may fall on either side of such a code.
    """
    source = unsigned(words)
    state(0 <= offset < 32 and 0 < count and count * bits + offset <= 32 * source.shape[1],
          "word window cannot cover requested codes")
    result = np.empty((len(source), count), dtype=np.float32)
    period = 32 // gcd(bits, 32)
    step = (period * bits) // 32
    mask = np.uint32((1 << bits) - 1)
    for lane in range(min(period, count)):
        word, shift = divmod(offset + lane * bits, 32)
        slot = result[:, lane::period]
        end = word + step * slot.shape[1]
        lower = source[:, word:end:step] >> np.uint32(shift)
        if shift + bits > 32:
            upper = source[:, word + 1:end + 1:step] << np.uint32(32 - shift)
            np.bitwise_or(lower, upper, out=lower)
        np.bitwise_and(lower, mask, out=lower)
        slot[:] = lower
    return result


def split_code(low, high, shift, bits):
    """One boundary field when two adjacent words exceed a one-column budget."""
    state(shift + bits > 32 and 0 < shift < 32, "expected a split field")
    value = unsigned(low) >> np.uint32(shift)
    value |= unsigned(high) << np.uint32(32 - shift)
    value &= np.uint32((1 << bits) - 1)
    return value.astype(np.float32)


def awq_columns(words, offset, count, *, output_major=False):
    """Expand a GEMM word window with even lanes stored before odd lanes.

    A row starts at the first physical word covering the desired logical
    interval. Each of the eight logical lane positions therefore maps to
    a strided view of the result and one contiguous series of words.
    """
    source = unsigned(words)
    state(0 <= offset < 8 and 0 < count <= 8 * source.shape[1] - offset,
          "invalid AWQ column window")
    # Keep the same contiguous output rows and dot-product order as a
    # dense checkpoint, even for a slice starting inside a packed word.
    result = np.empty((len(source), count), dtype=np.float32, order="F" if output_major else "C")
    for position in range(min(8, count)):
        word, lane = divmod(offset + position, 8)
        shift = (lane // 2 + 4 * (lane % 2)) * 4
        slot = result[:, position::8]
        fields = source[:, word:word + slot.shape[1]] >> np.uint32(shift)
        np.bitwise_and(fields, np.uint32(15), out=fields)
        slot[:] = fields
    return result.T if output_major else result
