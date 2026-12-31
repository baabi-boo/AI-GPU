# SPDX-License-Identifier: Apache-2.0
"""Emit factored second moments over the innermost matrix of each parameter."""

from __future__ import annotations

from ..ir import DType, TensorType


def buffers(e, method, spec):
    """Choose compact moments only where both reduced axes save storage."""
    result = {}
    if method.factored(spec):
        prefix = spec.shape[:-2]
        row = TensorType((*prefix, spec.shape[-2], 1), DType.FP32)
        col = TensorType((*prefix, 1, spec.shape[-1]), DType.FP32)
        result["row_square"] = e.seed(row, "row_square")
        result["column_square"] = e.seed(col, "column_square")
    else:
        result["square"] = e.seed(spec, "square")
    if method.momentum:
        result["mean"] = e.seed(spec, "mean")
    return result


def _safe(e, divisor):
    return e.op("where", e.op("eq", divisor, e.fill(0.)), e.fill(1.), divisor)


def _rms(e, data):
    if not e.type(data).rank:
        return e.op("abs", data)
    peak = e.op("max", e.op("abs", data))
    scaled = e.op("div", data, _safe(e, peak))
    square = e.op("mean", e.op("square", scaled))
    return e.times(peak, e.op("sqrt", square))


def _mean(e, data, axis):
    """Preserve a finite nonnegative mean when the unreduced sum overflows."""
    attrs = {"axes": (axis,), "keepdims": True}
    peak = e.op("max", data, **attrs)
    reduced = e.op("mean", e.op("div", data, _safe(e, peak)), **attrs)
    return e.times(peak, reduced)


def _blend(e, previous, current, mix, floor):
    kept = e.op("sub", e.fill(1.), mix)
    merged = e.op("add", e.times(previous, kept), e.times(current, mix))
    return e.op("maximum", floor, merged)


def _second_moment(e, method, gradient, old, contribution):
    floor = e.fill(method.epsilon)
    square = e.op("add", e.op("square", gradient), floor)
    if "square" in old:
        estimate = _blend(e, old["square"], square, contribution, floor)
        return e.times(gradient, e.op("rsqrt", estimate)), {"square": estimate}
    row = _blend(e, old["row_square"], _mean(e, square, -1), contribution, floor)
    col = _blend(e, old["column_square"], _mean(e, square, -2), contribution, floor)
    # sqrt(E[row]) / sqrt(row) avoids forming an extreme ratio of
    # second moments. Keep the reciprocal column scale factored too.
    aggregate = _mean(e, row, -2)
    row_scale = e.times(e.op("sqrt", aggregate), e.op("rsqrt", row))
    scaled = e.times(gradient, e.op("rsqrt", col), row_scale)
    return scaled, {"row_square": row, "column_square": col}


def update(e, group, gradient, old, control):
    """Condition, RMS-clip and scale a proposed Adafactor step.

    The optional first moment tracks the scaled, clipped update. Weight
    decay uses the same effective rate and is excluded from momentum.
    """
    method = group.method
    source = old.get("master", old["parameter"])
    rate = control["rate"]
    if method.scale_parameter:
        size = e.op("maximum", _rms(e, source), e.fill(method.scale_floor))
        rate = e.times(rate, size)
    direction, slots = _second_moment(e, method, gradient, old, control["contribution"])
    ratio = e.op("div", _rms(e, direction), e.fill(method.clip_threshold))
    denominator = e.op("maximum", e.fill(1.), ratio)
    delta = e.times(rate, e.op("div", direction, denominator))
    if method.momentum:
        delta = e.op("add", e.times(e.fill(method.momentum), old["mean"]),
                     e.times(e.fill(1.-method.momentum), delta))
        slots["mean"] = delta
    if group.weight_decay:
        shrink = e.op("sub", e.fill(1.), e.times(rate, e.fill(group.weight_decay)))
        source = e.times(source, shrink)
    value = e.op("sub", source, delta)
    if "master" in old:
        slots["master"] = value
    slots["parameter"] = e.cast(value, e.type(old["parameter"]).dtype)
    return slots
