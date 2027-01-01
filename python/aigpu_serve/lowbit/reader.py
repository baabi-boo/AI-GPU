# SPDX-License-Identifier: Apache-2.0
"""Recover output-major tiles directly from compressed column ranges."""

from __future__ import annotations

import numpy as np

from ..errors import InvalidModel, check, state
from .layout import words
from .unpack import awq_columns, check_tail, split_code, unpack


def _indices(plan, read):
    if not plan.indexed:
        return np.arange(plan.inputs, dtype=np.int32) // plan.group
    indices = read(plan.prefix + "g_idx")
    check(np.all(indices >= 0) and np.all(indices < plan.groups),
          f"invalid group indices for {plan.prefix}weight", InvalidModel)
    populations = np.bincount(indices, minlength=plan.groups)
    check(np.all(populations[:-1] == plan.group) and
          populations[-1] == plan.inputs - plan.group * (plan.groups - 1),
          f"wrong group populations for {plan.prefix}weight", InvalidModel)
    return indices


def _zeros(plan, start, stop, matrix):
    name = plan.prefix + "qzeros"
    first, shift = divmod(start * plan.bits, 32)
    end = words(stop, plan.bits)
    n = stop - start
    # A one-output tile may straddle a word boundary for three-bit
    # zero points. Keep every read within the decoded weight tile.
    if n == 1 and end - first == 2:
        low = matrix(name, first, first + 1)
        high = matrix(name, first + 1, end)
        result = split_code(low, high, shift, plan.bits)
        last = high
    else:
        last = matrix(name, first, end)
        result = unpack(last, plan.bits, n, offset=shift)
    if stop == plan.outputs:
        check_tail(last, plan.outputs, plan.bits, name)
    if plan.packing.legacy:
        result += np.float32(1)
        check(np.all(result < (1 << plan.bits)), f"zero point overflow in {name}", InvalidModel)
    return result


def _codes(plan, start, stop, matrix):
    name = plan.prefix + "qweight"
    packed = matrix(name, start, stop).T
    check_tail(packed, plan.inputs, plan.bits, name)
    return unpack(packed, plan.bits, plan.inputs)


def _awq(plan, start, stop, matrix):
    first = start // 8
    end = words(stop, 4)
    zeros = matrix(plan.prefix + "qzeros", first, end)
    codes = matrix(plan.prefix + "qweight", first, end)
    offset = start % 8
    width = stop - start
    return awq_columns(zeros, offset, width), awq_columns(codes, offset, width, output_major=True)


def decode(plan, start, stop, *, matrix, vector):
    """Read only the requested outputs, applying the map in logical input order."""
    state(0 <= start < stop <= plan.outputs, "bad packed projection window")
    indices = _indices(plan, vector)
    scales = matrix(plan.prefix + "scales", start, stop).astype(np.float32, copy=False)
    check(np.isfinite(scales).all() and np.all(scales > 0),
          f"invalid group scales for {plan.prefix}weight", InvalidModel)
    if plan.packing.method == "awq":
        zeros, output = _awq(plan, start, stop, matrix)
    else:
        zeros = _zeros(plan, start, stop, matrix)
        output = _codes(plan, start, stop, matrix)
    with np.errstate(over="ignore", invalid="ignore"):
        np.subtract(output, zeros[indices].T, out=output)
        np.multiply(output, scales[indices].T, out=output)
    check(np.isfinite(output).all(), f"nonfinite packed projection {plan.prefix}weight", InvalidModel)
    return output
