# SPDX-License-Identifier: Apache-2.0
"""Device loops for dense, spatial, normalization and transformer operators."""

from __future__ import annotations

from contextlib import contextmanager

from ..ir import DType, InvalidIR
from ..ir.neural import matrix_dimensions
from .elementwise import epilogue
from .emit import (
    Coordinates, Kernel, axis_coordinates, calculation_type, coordinates, dimensions_product, fp32,
    replace_axis,
)


def matmul(k: Kernel):
    left, right = k.values[:2]
    ta, tb = k.opts["transpose_a"], k.opts["transpose_b"]
    batch, m, depth, n = matrix_dimensions(left.spec, right.spec, ta, tb)
    outer, row, col = k.index[:-2], k.index[-2], k.index[-1]
    li = ("inner", row) if ta else (row, "inner")
    ri = (col, "inner") if tb else ("inner", col)
    lhs = batch + ((depth, m) if ta else (m, depth))
    rhs = batch + ((n, depth) if tb else (depth, n))
    k.line(f"{calculation_type(k.dtype)} acc = 0;")
    with k.loop("inner", depth):
        k.let("left", left.read(outer + li, broadcast=lhs))
        k.let("right", right.read(outer + ri, broadcast=rhs))
        k.line("acc += left * right;")
    epilogue(k, "acc", k.read(2) if len(k.values) == 3 else None)


@contextmanager
def _window(k: Kernel, kernel: tuple[int, int], channel: str):
    top, left, _, _ = k.opts["padding"]
    sy, sx = k.opts["stride"]
    dy, dx = k.opts.get("dilation", (1, 1))
    height, width = k.values[0].spec.shape[2:]
    batch, _, row, col = k.index
    # Coordinates can exceed uint32_t while including padding. Unsigned
    # subtraction also maps a negative logical coordinate outside the window.
    with k.loop("ky", kernel[0]):
        k.let("y", f"uint64_t({row}) * {sy}u + uint64_t(ky) * {dy}u - {top}u")
        with k.loop("kx", kernel[1]):
            k.let("x", f"uint64_t({col}) * {sx}u + uint64_t(kx) * {dx}u - {left}u")
            with k.scope(f"if (y < {height}u && x < {width}u)"):
                index = (batch, channel, "uint32_t(y)", "uint32_t(x)")
                k.let("sample", k.values[0].read(index))
                yield


def convolution(k: Kernel):
    channel = k.index[1]
    filters = k.values[1]
    outputs, count, height, width = filters.spec.shape
    groups = k.opts["groups"]
    per_group = outputs // groups
    k.line(f"{calculation_type(k.dtype)} acc = 0;")
    with k.loop("depth", count):
        k.let("channel", f"({channel} / {per_group}u) * {count}u + depth")
        with _window(k, (height, width), "channel"):
            k.let("weight", filters.read((channel, "depth", "ky", "kx")))
            k.line("acc += sample * weight;")
    bias = k.values[2].read((channel,)) if len(k.values) == 3 else None
    epilogue(k, "acc", bias)


def pooling(k: Kernel):
    kernel = k.opts["kernel"]
    count = dimensions_product(kernel)
    mean = k.kind == "avg_pool2d"
    skip = mean and not k.opts["include_pad"]
    if mean:
        k.line("float acc = 0;")
        if skip:
            k.line("uint32_t valid = 0;")
    else:
        initial = "-INFINITY" if k.dtype.floating else str(k.dtype.bounds[0])
        k.line(f"{calculation_type(k.dtype)} acc = {initial};")
    with _window(k, kernel, k.index[1]):
        if mean:
            k.line("acc += sample;")
            if skip:
                k.line("++valid;")
        else:
            k.line("acc = greater(acc, sample);")
    if mean:
        divisor = "valid" if skip else f"{count}u"
        k.store(f"acc / float({divisor})")
    else:
        k.store("acc")


def normalization(k: Kernel):
    axis = k.opts["axis"]
    prefix = coordinates(k.shape[:axis])
    parameter = coordinates(k.shape[axis:], "element")
    index = prefix + parameter
    count = dimensions_product(k.shape[axis:])
    load = k.values[0].read(index)
    if k.kind == "layer_norm":
        k.line("float sum = 0.0f;")
        with k.loop("element", count):
            k.line(f"sum += {load};")
        k.let("mean", f"sum / float({count}u)")
        load = f"({load} - mean)"
    k.line("float squares = 0.0f;")
    with k.loop("element", count):
        k.let("value", load)
        k.line("squares += value * value;")
    epsilon = fp32(k.opts["epsilon"])
    k.let("scale", f"sqrtf(squares / float({count}u) + {epsilon})")
    with k.loop("element", count):
        k.line(f"float result = {load} / scale;")
        if len(k.values) >= 2:
            k.line(f"result *= {k.values[1].read(parameter)};")
        if len(k.values) == 3:
            k.line(f"result += {k.values[2].read(parameter)};")
        k.store("result", index)


def softmax(k: Kernel):
    axis = k.opts["axis"]
    size = k.shape[axis]
    index = axis_coordinates(k.shape, axis, "element")
    load = k.values[0].read(index)
    k.line("float peak = -INFINITY;")
    with k.loop("element", size):
        k.line(f"peak = greater(peak, {load});")
    k.line("float sum = 0.0f;")
    with k.loop("element", size):
        k.line(f"sum += expf({load} - peak);")
    if k.kind == "log_softmax":
        k.let("normalizer", "logf(sum)")
        expression = f"({load} - peak) - normalizer"
    else:
        expression = f"expf({load} - peak) / sum"
    with k.loop("element", size):
        k.store(expression, index)


def rotation(k: Kernel):
    source, cosine, sine = k.values
    dim = k.index[-1]
    half = k.opts["width"] // 2
    target = k.shape[:-1] + (half,)
    with k.scope(f"if ({dim} < {2 * half}u)"):
        if k.opts["interleaved"]:
            k.let("second", f"({dim} & 1u) != 0u")
            j = f"({dim} / 2u)"
            other = f"({dim} ^ 1u)"
        else:
            k.let("second", f"{dim} >= {half}u")
            j = f"({dim} % {half}u)"
            other = f"(second ? {dim} - {half}u : {dim} + {half}u)"
        coef = (*k.index[:-1], j)
        pair = (*k.index[:-1], other)
        k.let("c", cosine.read(coef, broadcast=target))
        k.let("s", sine.read(coef, broadcast=target))
        k.let("x", source.read(k.index))
        k.let("y", source.read(pair))
        k.store("second ? y * s + x * c : x * c - y * s")
    with k.scope("else"):
        k.store(source.read(k.index, raw=True), raw=True)


def _score(k: Kernel, kv_index: Coordinates):
    query, keys = k.values[:2]
    batch, heads, rows, width = query.spec.shape
    columns = keys.spec.shape[2]
    k.line("float dot = 0.0f;")
    with k.loop("feature", width):
        q = query.read(replace_axis(k.index, 3, "feature"))
        key = keys.read((*kv_index, "feature"))
        k.line(f"dot += {q} * {key};")
    k.line(f"float score = dot * {fp32(k.opts['scale'])};")
    predicates = []
    if k.opts["causal"]:
        predicates.append("int64_t(key) <= center")
    if k.opts["window_left"] >= 0:
        predicates.append(f"int64_t(key) >= center - {k.opts['window_left']}")
    if k.opts["window_right"] >= 0:
        predicates.append(f"int64_t(key) <= center + {k.opts['window_right']}")
    if len(k.values) == 4:
        mask = k.values[3]
        index = replace_axis(k.index, 3, "key")
        value = mask.read(index, broadcast=(batch, heads, rows, columns))
        if mask.spec.dtype is DType.BOOL:
            predicates.append(value)
        else:
            k.line(f"score += {value};")
    if predicates:
        with k.scope("if (!(" + " && ".join(predicates) + "))"):
            k.line("score = -INFINITY;")


def attention(k: Kernel):
    query, keys, values = k.values[:3]
    groups = query.spec.shape[1] // keys.spec.shape[1]
    columns = keys.spec.shape[2]
    batch, head, row, feature = k.index
    kv_index = batch, f"({head} / {groups}u)", "key"
    if k.opts["causal"] or k.opts["window_left"] >= 0 or k.opts["window_right"] >= 0:
        k.let("center", f"int64_t({row}) + ({columns - query.spec.shape[2]})")
    k.line("float peak = -INFINITY;")
    with k.loop("key", columns):
        _score(k, kv_index)
        k.line("peak = greater(peak, score);")
    # A fully masked row contributes zero weight to every key. No 0/0.
    if k.opts.get("empty", "zero") == "zero":
        with k.scope("if (peak == -INFINITY)"):
            k.line("peak = 0.0f;")
    k.line("float denominator = 0.0f;")
    with k.loop("key", columns):
        _score(k, kv_index)
        k.line("denominator += expf(score - peak);")
    with k.scope("if (denominator == 0.0f)"):
        k.line("denominator = 1.0f;")
    k.line("float result = 0.0f;")
    with k.loop("key", columns):
        _score(k, kv_index)
        k.let("probability", "expf(score - peak) / denominator")
        value = values.read((*kv_index, feature))
        k.line(f"result += probability * {value};")
    k.store("result")


def layer(k: Kernel):
    if k.kind == "matmul":
        matmul(k)
    elif k.kind == "conv2d":
        convolution(k)
    elif k.kind in ("conv2d_dx", "conv2d_dw"):
        from .conv import gradient
        gradient(k)
    elif k.kind in ("max_pool2d", "avg_pool2d"):
        pooling(k)
    elif k.kind in ("layer_norm", "rms_norm"):
        normalization(k)
    elif k.kind in ("softmax", "log_softmax"):
        softmax(k)
    elif k.kind == "rope":
        rotation(k)
    elif k.kind == "attention":
        attention(k)
    else:
        raise InvalidIR(f"{k.kind}: no RV64 layer implementation")
