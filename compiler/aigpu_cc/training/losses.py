# SPDX-License-Identifier: Apache-2.0
"""Differentiable training objectives built from public TensorIR primitives."""

from __future__ import annotations

from ..ir import Builder, DType, InvalidIR
from ..ir.types import axis_index, broadcast_shape, integer
from .config import _positive, fp32


def _check(b):
    if type(b) is not Builder:
        raise InvalidIR("a loss requires a TensorIR builder")


def _wide(b, key):
    spec = b.type(key)
    if not spec.dtype.floating:
        raise InvalidIR(f"{key}: expected a real-valued objective operand")
    return key if spec.dtype == DType.FP32 else b.op("cast", key, dtype=DType.FP32)


def _pair(b, prediction, target):
    _check(b)
    if b.type(prediction).shape != b.type(target).shape:
        raise InvalidIR("prediction and target must have identical logical shapes")
    return _wide(b, prediction), _wide(b, target)


def _weight(b, key, shape):
    if broadcast_shape(b.type(key).shape, shape) != shape:
        raise InvalidIR("loss weight would enlarge the prediction shape")
    return _wide(b, key)


def _constant(b, value, dtype=DType.FP32):
    return b.op("fill", value=value, dtype=dtype, shape=())


def _sum(b, key):
    return b.op("sum", key) if b.type(key).rank else key


def _finish(b, key, reduction, name, *, denominator=None, empty="nan"):
    if type(reduction) is not str or reduction not in ("mean", "sum", "none"):
        raise InvalidIR("loss reduction must be mean, sum or none")
    if type(empty) is not str or empty not in ("nan", "zero"):
        raise InvalidIR("expected zero or nan for an empty weighted mean")
    if reduction == "sum":
        key = _sum(b, key)
    elif reduction == "mean":
        if denominator is not None:
            total = _sum(b, key)
            if empty == "zero":
                zero = _constant(b, 0.)
                missing = b.op("eq", denominator, zero)
                safe = b.op("where", missing, _constant(b, 1.), denominator)
                key = b.op("where", missing, zero, b.op("div", total, safe))
            else:
                key = b.op("div", total, denominator)
        elif b.type(key).rank:
            key = b.op("mean", key)
    return b.op("copy", key, name=name) if name is not None else key


def log_probabilities(b, logits, *, axis=-1):
    """FP32 log probabilities retaining the small loss of a dominant class.

    Choose one mode per row and leave its unit mass out of the
    exponential reduction. On that lane the numerator is exactly zero
    in log space. Excluding its cancelling subtraction from the live
    derivative also preserves very small gradients there.
    """
    _check(b)
    x = _wide(b, logits)
    shape = b.type(x).shape
    axis = axis_index(axis, len(shape))
    location = b.op("argmax", x, axis=axis, keepdims=True)
    peak = b.op("take_along_axis", x, location, axis=axis)
    order = b.op("arange", stop=shape[axis])
    coords = tuple(size if i == axis else 1 for i, size in enumerate(shape))
    selected = b.op("eq", b.op("reshape", order, shape=coords), location)
    zero = _constant(b, 0.)
    delta = b.op("where", selected, zero, b.op("sub", x, peak))
    other = b.op("where", selected, zero, b.op("exp", delta))
    tail = b.op("sum", other, axes=(axis,), keepdims=True)
    return b.op("sub", delta, b.op("log1p", tail))


def _weights(b, logits, axis, key):
    width = b.type(logits).shape[axis]
    if b.type(key).shape != (width,):
        raise InvalidIR("expected one weight per class")
    shape = (1,)*axis+(width,)+(1,)*(b.type(logits).rank-axis-1)
    return b.op("reshape", _wide(b, key), shape=shape)


def _class_values(b, rows, index, axis):
    selected = b.op("take_along_axis", rows, b.op("unsqueeze", index, axis=axis), axis=axis)
    return b.op("squeeze", selected, axes=(axis,))


def _hard(b, loss, label, axis, ignore, smoothing, weight):
    shape = b.type(loss).shape
    if b.type(label).shape != shape[:axis]+shape[axis+1:]:
        raise InvalidIR("class indices must omit exactly the class dimension")
    if ignore is not None:
        integer(ignore, "ignore index", *DType.I32.bounds)
        ignored = b.op("eq", label, _constant(b, ignore, DType.I32))
        safe = b.op("where", ignored, _constant(b, 0, DType.I32), label)
    else:
        ignored = None
        safe = label
    exact = _class_values(b, loss, safe, axis)
    if smoothing:
        smooth = b.op("mean", loss, axes=(axis,))
        exact = b.op("add", b.op("mul", exact, _constant(b, 1.-smoothing)),
                     b.op("mul", smooth, _constant(b, smoothing)))
    if weight is not None:
        mass = b.op("gather", _wide(b, weight), safe, axis=0)
    else:
        mass = b.op("fill", shape=b.type(label).shape, value=1., dtype=DType.FP32)
    if ignored is not None:
        zero = _constant(b, 0.)
        exact = b.op("where", ignored, zero, exact)
        mass = b.op("where", ignored, zero, mass)
    return exact, _sum(b, mass)


def _soft(b, loss, target, axis, smoothing):
    if b.type(loss).shape != b.type(target).shape:
        raise InvalidIR("soft targets must have the logits shape")
    target = _wide(b, target)
    if smoothing:
        prior = smoothing/b.type(loss).shape[axis]
        target = b.op("add", b.op("mul", target, _constant(b, 1.-smoothing)), _constant(b, prior))
    return b.op("sum", b.op("mul", target, loss), axes=(axis,))


def cross_entropy(b: Builder, logits, target, *, axis=-1, weight=None, ignore=None,
                  smoothing=0., reduction="mean", empty="nan", name=None):
    """Categorical loss with hard labels or dense targets.

    For the hard-label mean, class weights on nonignored labels form
    the denominator, including with smoothing. For dense targets the
    denominator is the number of distributions. Soft targets and
    weights are supplied by the caller and are not renormalized.
    """
    _check(b)
    axis = axis_index(axis, b.type(logits).rank)
    smoothing = fp32(smoothing, "label smoothing", low=0., high=1.)
    hard = b.type(target).dtype == DType.I32
    if not hard and (ignore is not None or empty != "nan"):
        raise InvalidIR("ignore and empty-mean controls require hard labels")
    if empty != "nan" and reduction != "mean":
        raise InvalidIR("empty-mean controls require mean reduction")
    losses = b.op("neg", log_probabilities(b, logits, axis=axis))
    if weight is not None:
        losses = b.op("mul", losses, _weights(b, logits, axis, weight))
    if hard:
        value, total = _hard(b, losses, target, axis, ignore, smoothing, weight)
    else:
        value = _soft(b, losses, target, axis, smoothing)
        total = None
    return _finish(b, value, reduction, name, denominator=total, empty=empty)


def _softplus_terms(b, x):
    tail = b.op("log1p", b.op("exp", b.op("neg", b.op("abs", x))))
    zero = _constant(b, 0.)
    positive = b.op("add", b.op("maximum", b.op("neg", x), zero), tail)
    negative = b.op("add", b.op("maximum", x, zero), tail)
    return positive, negative


def _power(b, value, exponent):
    """A statically bounded integer exponent without an implicit logarithm at zero."""
    result = None
    while exponent:
        if exponent & 1:
            result = value if result is None else b.op("mul", result, value)
        exponent //= 2
        if exponent:
            value = b.op("square", value)
    return result


def binary_cross_entropy(b: Builder, logits, target, *, weight=None, positive_weight=None,
                         focal=0, reduction="mean", name=None):
    """Logistic loss, optional positive weighting and class-conditional focal modulation."""
    x, t = _pair(b, logits, target)
    integer(focal, "focal exponent", 0, 32)
    shape = b.type(x).shape
    a, c = _softplus_terms(b, x)
    if focal:
        a = b.op("mul", a, _power(b, b.op("sigmoid", b.op("neg", x)), focal))
        c = b.op("mul", c, _power(b, b.op("sigmoid", x), focal))
    if positive_weight is not None:
        a = b.op("mul", a, _weight(b, positive_weight, shape))
    value = b.op("add", b.op("mul", t, a), b.op("mul", b.op("sub", _constant(b, 1.), t), c))
    if weight is not None:
        value = b.op("mul", value, _weight(b, weight, shape))
    return _finish(b, value, reduction, name)


def regression(b: Builder, prediction, target, *, kind="mse", delta=None, weight=None,
               reduction="mean", name=None):
    """Pointwise regression with a common weighted reduction convention."""
    x, y = _pair(b, prediction, target)
    if type(kind) is not str or kind not in ("mse", "l1", "huber", "smooth_l1"):
        raise InvalidIR("expected mse, l1, huber or smooth_l1 regression")
    if kind not in ("huber", "smooth_l1") and delta is not None:
        raise InvalidIR("a transition width requires huber or smooth_l1")
    gap = b.op("sub", x, y)
    if kind == "mse":
        value = b.op("square", gap)
    elif kind == "l1":
        value = b.op("abs", gap)
    else:
        threshold = _positive(1. if delta is None else delta, "transition width")
        clip = _constant(b, threshold)
        absolute = b.op("abs", gap)
        inside = b.op("lt", absolute, clip)
        # Avoid an overflowing quotient on an inactive branch. In
        # reverse mode a zero seed times infinity would still be NaN.
        local = b.op("where", inside, gap, _constant(b, 0.))
        linear = b.op("sub", absolute, _constant(b, .5*threshold))
        if kind == "huber":
            linear = b.op("mul", linear, clip)
            quadratic = b.op("mul", b.op("mul", local, _constant(b, .5)), local)
        else:
            quadratic = b.op("mul", b.op("mul", local, _constant(b, .5)), b.op("div", local, clip))
        value = b.op("where", inside, quadratic, linear)
    if weight is not None:
        value = b.op("mul", value, _weight(b, weight, b.type(x).shape))
    return _finish(b, value, reduction, name)


def _unit(b, data, axis, epsilon):
    # Clamp a zero row before square root. The selected constant
    # branch must not send a zero gradient through rsqrt(0).
    maximum = b.op("max", b.op("abs", data), axes=(axis,), keepdims=True)
    scale = b.op("maximum", maximum, _constant(b, epsilon))
    scaled = b.op("div", data, scale)
    power = b.op("sum", b.op("square", scaled), axes=(axis,), keepdims=True)
    threshold = b.op("div", _constant(b, epsilon), scale)
    safe = b.op("maximum", power, b.op("square", threshold))
    return b.op("div", scaled, b.op("sqrt", safe))


def cosine_distance(b: Builder, first, second, *, axis=-1, epsilon=1.e-8, reduction="mean", name=None):
    x, y = _pair(b, first, second)
    axis = axis_index(axis, b.type(x).rank)
    eps = _positive(epsilon, "cosine epsilon")
    product = b.op("mul", _unit(b, x, axis, eps), _unit(b, y, axis, eps))
    similarity = b.op("sum", product, axes=(axis,))
    return _finish(b, b.op("sub", _constant(b, 1.), similarity), reduction, name)


def contrastive(b: Builder, first, second, *, temperature=.07, symmetric=True,
                epsilon=1.e-8, reduction="mean", name=None):
    """In-batch paired contrastive loss with diagonal positives and optional reverse retrieval."""
    x, y = _pair(b, first, second)
    if b.type(x).rank != 2 or b.type(x).shape[0] < 2:
        raise InvalidIR("contrastive training requires two or more feature rows")
    if type(symmetric) is not bool:
        raise InvalidIR("symmetric retrieval must be boolean")
    eps = _positive(epsilon, "cosine epsilon")
    logits = b.op("matmul", _unit(b, x, 1, eps), _unit(b, y, 1, eps), transpose_b=True)
    scores = b.op("div", logits, _constant(b, _positive(temperature, "temperature")))
    indices = b.op("arange", stop=b.type(x).shape[0])
    loss = cross_entropy(b, scores, indices, reduction="none")
    if symmetric:
        reverse = cross_entropy(b, scores, indices, axis=0, reduction="none")
        loss = b.op("mul", b.op("add", loss, reverse), _constant(b, .5))
    return _finish(b, loss, reduction, name)
