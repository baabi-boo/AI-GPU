# SPDX-License-Identifier: Apache-2.0
"""Ordered segmented prefix sums with a bounded, vectorized scratch window."""

from __future__ import annotations

import numpy as np

from ..ir import Node, Tensor

_WINDOW = 65536


def _window(x, head, seeds, first, width, carry, exclusive, dest):
    """Evaluate independent runs of similar length with no carries across heads.

    Summing a row and subtracting the previous cumulative total is
    invalid even with FP64 intermediates. It would propagate an old
    NaN past a reset, or erase a small prefix after a very large run.
    Pad runs to powers of two and accumulate directly in operand order.
    """
    starts = head.copy()
    starts[(-first) % width::width] = True
    starts[0] = True
    begin = np.flatnonzero(starts)
    lengths = np.diff(np.append(begin, len(x)))
    initial = np.zeros(len(begin), dtype=x.dtype)
    if seeds is not None:
        live = ~head[begin]
        initial[live] = seeds[(begin[live]+first)//width]
    if first % width and not head[0]:
        initial[0] = carry

    longest = int(lengths.max())
    size = 1
    next_carry = None
    while size//2 < longest:
        group = np.flatnonzero((lengths > size//2) & (lengths <= size))
        if len(group):
            # At most two slots per sample in this run-length class.
            j = np.arange(size)
            valid = j < lengths[group, None]
            addresses = (begin[group, None]+j)[valid]
            block = np.zeros((len(group), size+1), dtype=x.dtype)
            block[:, 0] = initial[group]
            block[:, 1:][valid] = x[addresses]
            np.add.accumulate(block, axis=1, out=block)
            dest[addresses] = (block[:, :-1] if exclusive else block[:, 1:])[valid]
            if group[-1] == len(begin)-1:
                next_carry = block[-1, lengths[-1]]
        size *= 2
    return next_carry


def ordered(node: Node, inputs: tuple[Tensor, ...]) -> Tensor:
    """Reference semantics: a head replaces the running total by +0 before its value."""
    axis = node.options["axis"]
    exclusive = node.options["exclusive"]
    reverse = node.options["reverse"]
    shape = node.type.shape
    width = shape[axis]
    outer = shape[:axis]+shape[axis+1:]
    dtype = np.float32 if node.type.dtype.floating else np.int64

    def flatten(value):
        data = np.moveaxis(np.broadcast_to(value, shape), axis, -1)
        if reverse:
            data = data[..., ::-1]
        return data.reshape(-1)

    data = flatten(inputs[0].array())
    flags = flatten(inputs[1].array())
    seeds = None if len(inputs) == 2 else np.broadcast_to(inputs[2].array(), outer).reshape(-1)
    result = np.empty(data.size, dtype=dtype)
    carry = dtype(0)
    for start in range(0, data.size, _WINDOW):
        part = slice(start, start+_WINDOW)
        carry = _window(data[part].astype(dtype, copy=False), flags[part], seeds, start, width,
                        carry, exclusive, result[part])
    rows = result.reshape(*outer, width)
    if reverse:
        rows = rows[..., ::-1]
    return Tensor.from_array(np.moveaxis(rows, -1, axis), node.type)
