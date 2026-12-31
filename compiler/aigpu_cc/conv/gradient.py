# SPDX-License-Identifier: Apache-2.0
"""Convolution gradients by strided NumPy slices without an im2col allocation."""

from __future__ import annotations

import numpy as np

from ..ir import InvalidIR, Tensor
from ..reference.arithmetic import wide
from .signature import Direction, Problem


def _slices(axis, tap):
    source, target = axis.pairs(tap)
    if not target:
        return None
    return slice(source.start, source.stop, source.step), slice(target.start, target.stop)


def gradient(p: Problem, args: tuple[Tensor, ...]):
    """Accumulate disjoint edges for each spatial tap into a binary32 output."""
    p.check(args)
    if p.direction is Direction.FORWARD:
        raise InvalidIR("expected a convolution gradient")
    result = np.zeros(p.operation.type.shape, dtype=np.float32)
    if p.direction is Direction.DATA:
        dy, w = (wide(t.array()) for t in args)
        x = result
    else:
        x, dy = (wide(t.array()) for t in args)
        w = result
    for row in range(p.height.taps):
        ys = _slices(p.height, row)
        if ys is None:
            continue
        src_y, dst_y = ys
        for col in range(p.width.taps):
            xs = _slices(p.width, col)
            if xs is None:
                continue
            src_x, dst_x = xs
            for group in range(p.groups):
                ci = slice(group*p.channels, (group+1)*p.channels)
                co = slice(group*p.filters, (group+1)*p.filters)
                pixels = x[:, ci, src_y, src_x]
                sensitivity = dy[:, co, dst_y, dst_x]
                kernel = w[co, :, row, col]
                if p.direction is Direction.DATA:
                    pixels += np.einsum("nofg,oc->ncfg", sensitivity, kernel)
                else:
                    np.einsum("nofg,ncfg->oc", sensitivity, pixels, out=kernel)
    return Tensor.from_array(result, p.operation.type)
