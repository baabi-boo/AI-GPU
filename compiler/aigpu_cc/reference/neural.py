# SPDX-License-Identifier: Apache-2.0
"""FP32 and checked integer accumulation for the host interpreter."""

from __future__ import annotations

import numpy as np

from ..ir import ArithmeticFault, DType, Node, Tensor
from .arithmetic import activate, wide


def matmul_sides(node: Node, args: tuple[Tensor, ...]):
    a = args[0].array()
    b = args[1].array()
    opts = node.options
    if opts["transpose_a"]:
        a = a.swapaxes(-1, -2)
    if opts["transpose_b"]:
        b = b.swapaxes(-1, -2)
    return a, b


def finish_product(node: Node, args: tuple[Tensor, ...], product) -> Tensor:
    if len(args) == 3:
        product = product + wide(args[2].array())
        if node.type.dtype == DType.I32:
            low, high = DType.I32.bounds
            if product.min() < low or product.max() > high:
                raise ArithmeticFault("matmul bias addition exceeds i32")
    return Tensor.from_array(activate(node.options["activation"], product), node.type)


def matmul(node: Node, args: tuple[Tensor, ...]) -> Tensor:
    left, right = matmul_sides(node, args)
    return finish_product(node, args, np.matmul(wide(left), wide(right)))


def normalize(node: Node, args: tuple[Tensor, ...]) -> Tensor:
    opts = node.options
    x = wide(args[0].array())
    axes = tuple(range(opts["axis"], x.ndim))
    if node.kind == "layer_norm":
        x = x - x.mean(axis=axes, keepdims=True)
    square = (x * x).mean(axis=axes, keepdims=True)
    y = x / np.sqrt(square + np.float32(opts["epsilon"]))
    if len(args) > 1:
        y *= wide(args[1].array())
    if len(args) > 2:
        y += wide(args[2].array())
    return Tensor.from_array(y, node.type)


def softmax(x, axis, *, log=False, allow_empty=False):
    peak = np.max(x, axis=axis, keepdims=True)
    if allow_empty:
        peak = np.where(np.isneginf(peak), 0.0, peak)
    delta = x - peak
    weights = np.exp(delta)
    denom = weights.sum(axis=axis, keepdims=True)
    if allow_empty:
        denom = np.where(denom == 0, 1.0, denom)
    if log:
        return delta - np.log(denom)
    return weights / denom


def attention(node: Node, args: tuple[Tensor, ...]) -> Tensor:
    q, keys, values = (wide(t.array()) for t in args[:3])
    batch, heads, rows, _ = q.shape
    columns = keys.shape[2]
    group_size = heads // keys.shape[1]
    opts = node.options
    center = np.arange(rows)[:, None] + (columns - rows)
    key_index = np.arange(columns)[None, :]
    allowed = np.ones((rows, columns), dtype=bool)
    if opts["causal"]:
        allowed &= key_index <= center
    if opts["window_left"] >= 0:
        allowed &= key_index >= center - opts["window_left"]
    if opts["window_right"] >= 0:
        allowed &= key_index <= center + opts["window_right"]
    mask = None
    if len(args) == 4:
        mask = np.broadcast_to(args[3].array(), (batch, heads, rows, columns))
    output = np.empty(node.type.shape, dtype=np.float32)
    for b in range(batch):
        for h in range(heads):
            kv_head = h // group_size
            scores = np.matmul(q[b, h], keys[b, kv_head].T) * np.float32(opts["scale"])
            active = allowed
            if mask is not None:
                if mask.dtype == np.bool_:
                    active = allowed & mask[b, h]
                else:
                    scores += mask[b, h]
            scores = np.where(active, scores, -np.inf)
            weights = softmax(scores, -1, allow_empty=opts.get("empty", "zero") == "zero")
            output[b, h] = weights @ values[b, kv_head]
    return Tensor.from_array(output, node.type)


def rope(node: Node, args: tuple[Tensor, ...]) -> Tensor:
    x, cosine, sine = (wide(t.array()) for t in args)
    width = node.options["width"]
    if node.options["interleaved"]:
        first = slice(0, width, 2)
        second = slice(1, width, 2)
    else:
        first = slice(0, width // 2)
        second = slice(width // 2, width)
    y = x.copy()
    y[..., first] = x[..., first] * cosine - x[..., second] * sine
    y[..., second] = x[..., first] * sine + x[..., second] * cosine
    return Tensor.from_array(y, node.type)


def _windows(node: Node, x, kernel):
    opts = node.options
    top, left, _, _ = opts["padding"]
    dy, dx = opts["stride"]
    sy, sx = opts.get("dilation", (1, 1))
    height, width = x.shape[2:]
    kh, kw = kernel
    for row in range(node.type.shape[2]):
        start = row * dy - top
        i0 = min(kh, max(0, -(start // sy)))
        i1 = min(kh, max(0, (height - start + sy - 1) // sy))
        ys = slice(start + i0 * sy, start + i1 * sy, sy)
        for col in range(node.type.shape[3]):
            start_x = col * dx - left
            j0 = min(kw, max(0, -(start_x // sx)))
            j1 = min(kw, max(0, (width - start_x + sx - 1) // sx))
            xs = slice(start_x + j0 * sx, start_x + j1 * sx, sx)
            yield row, col, ys, xs, slice(i0, i1), slice(j0, j1)


def convolution(node: Node, args: tuple[Tensor, ...]) -> Tensor:
    x, weights = (wide(t.array()) for t in args[:2])
    groups = node.options["groups"]
    per_group = weights.shape[1]
    outputs_per_group = weights.shape[0] // groups
    output = np.zeros(node.type.shape, dtype=x.dtype)
    for row, col, ys, xs, ky, kx in _windows(node, x, weights.shape[2:]):
        if ky.stop <= ky.start or kx.stop <= kx.start:
            continue
        for group in range(groups):
            ci = slice(group * per_group, (group + 1) * per_group)
            co = slice(group * outputs_per_group, (group + 1) * outputs_per_group)
            pixels = x[:, ci, ys, xs].reshape(x.shape[0], -1)
            filters = weights[co, :, ky, kx].reshape(outputs_per_group, -1)
            output[:, co, row, col] = pixels @ filters.T
    if len(args) == 3:
        output += wide(args[2].array())[None, :, None, None]
        if node.type.dtype == DType.I32:
            low, high = DType.I32.bounds
            if output.min() < low or output.max() > high:
                raise ArithmeticFault("convolution bias addition exceeds i32")
    return Tensor.from_array(activate(node.options["activation"], output), node.type)


def pooling(node: Node, args: tuple[Tensor, ...]) -> Tensor:
    x = wide(args[0].array())
    opts = node.options
    kernel = opts["kernel"]
    output = np.empty(node.type.shape, dtype=x.dtype)
    for row, col, ys, xs, _, _ in _windows(node, x, kernel):
        tile = x[:, :, ys, xs]
        if node.kind == "max_pool2d":
            value = tile.max(axis=(2, 3))
        else:
            denominator = kernel if opts["include_pad"] else tile.shape[2:]
            value = tile.sum(axis=(2, 3)) / (denominator[0] * denominator[1])
        output[:, :, row, col] = value
    return Tensor.from_array(output, node.type)
