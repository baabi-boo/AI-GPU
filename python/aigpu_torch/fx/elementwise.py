# SPDX-License-Identifier: Apache-2.0
"""Elementwise, reduction and activation derivative graphs."""

from __future__ import annotations

from dataclasses import replace
import math

import torch

from aigpu_cc import DType
from aigpu_cc.ir.infer import COMPARISONS, FLOAT_UNARY, LOGICAL, PREDICATES

from .builder import floating, scalar
from .types import Unsupported, Value, dtype, need


_BASIC = (FLOAT_UNARY - {"gelu"}) | PREDICATES | {"abs", "relu", "neg", "square", "logical_not"}
_BINARY = COMPARISONS | LOGICAL | {"add", "sub", "mul", "div", "minimum", "maximum", "rsub"}
_REDUCTIONS = {"sum", "mean", "amax", "amin", "min", "max", "argmax", "argmin", "all", "any",
               "var", "var_mean", "logsumexp", "cumsum"}
_NONLINEAR = {"threshold_backward", "sigmoid_backward", "tanh_backward", "silu_backward",
              "gelu", "gelu_backward", "softplus", "softplus_backward", "hardtanh",
              "hardtanh_backward", "leaky_relu", "leaky_relu_backward"}
ELEMENTS = _BASIC | _BINARY | _REDUCTIONS | _NONLINEAR | {
    "where", "masked_fill", "clamp", "clamp_min", "clamp_max", "pow", "lerp", "bitwise_not",
    "bitwise_and", "bitwise_or", "bitwise_xor",
}


def _pow(ctx, x, y):
    floating(x)
    scalar(y, "exponent")
    if y == .5:
        return ctx.emit("sqrt", x)
    if y == -.5:
        return ctx.emit("rsqrt", x)
    need(-16 <= y <= 16 and y == int(y), "power requires a small integer or square root")
    if not y:
        return ctx.emit("fill", shape=x.shape, dtype=x.dtype.value, value=1.)
    result = None
    power = ctx.wide(x)
    remaining = abs(int(y))
    while remaining:
        if remaining & 1:
            result = power if result is None else ctx.mul(result, power)
        remaining >>= 1
        if remaining:
            power = ctx.emit("square", power)
    if y < 0:
        result = ctx.emit("reciprocal", result)
    if y == 1:
        result = ctx.emit("copy", result)
    return ctx.cast(result, x.dtype)


def _binary(ctx, call):
    name = call.name
    x, y, *opts = call.args("Tensor", "Scalar", "default", "Tensor_mode", "Scalar_mode")
    if name in COMPARISONS or name == "div":
        if isinstance(x, Value) and x.index64:
            x = replace(x, index64=False)
        if isinstance(y, Value) and y.index64:
            y = replace(y, index64=False)
    if name in ("add", "sub", "rsub"):
        if name == "rsub":
            x, y = y, x
            name = "sub"
        alpha = scalar(opts[0]) if opts else 1
        if (name == "add" and isinstance(x, Value) and x.index64 and x.rank == 0
                and type(y) is int and y == 1 and type(alpha) is int and alpha == 1):
            # AOTAutograd functionalizes BatchNorm's num_batches_tracked
            # increment. Both staging and TensorIR addition check i32 range.
            value = ctx.emit("add", replace(x, index64=False), ctx.constant(1, DType.I32))
            return replace(value, index64=True)
        if alpha != 1:
            y = ctx.mul(y, alpha) if isinstance(y, Value) else scalar(y) * alpha
    elif name == "div" and opts:
        need(opts == [None], "rounded division is unsupported")
    else:
        need(not opts, "unexpected numeric options")
    return ctx.binary(name, x, y)


def _reduce(ctx, call):
    name = call.name
    params = call.values
    x = params["self"]
    dims = params.get("dim")
    keep = params.get("keepdim", False)
    if name == "sum" and x.dtype == DType.BOOL and params.get("dtype") in (None, torch.long):
        call.args("dim_IntList", "default")
        need(x.spec.numel <= DType.I32.bounds[1], "boolean population exceeds i32")
        count = ctx.reduce("sum", ctx.cast(x, DType.I32), dims, keep)
        return replace(count, index64=True)
    output = dtype(params["dtype"]) if params.get("dtype") is not None else x.dtype
    if name == "cumsum":
        call.args()
        return ctx.cast(ctx.emit("cumsum", ctx.cast(floating(x), output), axis=dims), output)
    if name in ("sum", "mean"):
        call.args("dim_IntList" if name == "sum" else "dim", "default")
        need(output.floating, "integer reductions require a wider accumulator")
        return ctx.cast(ctx.reduce(name, ctx.cast(x, output), dims, keep), output)
    if name in ("var", "var_mean"):
        call.args("default", "dim", "correction")
        correction = params.get("correction")
        if correction is None:
            correction = int(params.get("unbiased", True))
        need(type(correction) is int, "only integral variance corrections are supported")
        var = ctx.reduce("variance", floating(x), dims, keep, correction=correction)
        y = ctx.cast(var, x.dtype)
        if name == "var_mean":
            return y, ctx.cast(ctx.reduce("mean", x, dims, keep), x.dtype)
        return y
    if name in ("argmax", "argmin") or name in ("max", "min") and dims is not None:
        call.args("default", "dim")
        source = x if dims is not None else ctx.reshape(x, (-1,))
        idx = ctx.emit(name if name.startswith("arg") else "arg" + name, source,
                       axis=0 if dims is None else dims, keepdims=keep)
        if dims is None and keep:
            idx = ctx.reshape(idx, (1,) * x.rank)
        idx = replace(idx, index64=True)
        if name in ("min", "max"):
            return ctx.reduce(name, x, dims, keep), idx
        return idx
    if name in ("all", "any"):
        call.args("default", "dim", "dims")
        need(x.dtype == DType.BOOL, "expected a boolean reduction")
    else:
        call.args()
    kind = {"amax": "max", "amin": "min"}.get(name, name)
    return ctx.cast(ctx.reduce(kind, x, dims, keep), output)


def _gelu(ctx, x, approximation, grad=None):
    need(approximation in ("none", "tanh"), "unsupported GELU approximation")
    if grad is None and approximation == "none":
        return ctx.emit("gelu", x)
    u = ctx.wide(x)
    square = ctx.mul(u, u)
    if approximation == "none":
        cdf = ctx.mul(.5, ctx.add(1., ctx.emit("erf", ctx.mul(u, math.sqrt(.5)))))
        density = ctx.mul(math.sqrt(.5 / math.pi), ctx.emit("exp", ctx.mul(-.5, square)))
        value = ctx.add(cdf, ctx.mul(u, density))
    else:
        scale = math.sqrt(2. / math.pi)
        cubic = ctx.mul(.044715, square)
        z = ctx.mul(scale, ctx.mul(u, ctx.add(1., cubic)))
        t = ctx.emit("tanh", z)
        cdf = ctx.mul(.5, ctx.add(1., t))
        if grad is None:
            value = ctx.mul(u, cdf)
        else:
            tangent = ctx.sub(1., ctx.mul(t, t))
            slope = ctx.mul(scale, ctx.add(1., ctx.mul(3., cubic)))
            value = ctx.add(cdf, ctx.mul(.5, ctx.mul(u, ctx.mul(tangent, slope))))
    if grad is not None:
        value = ctx.mul(ctx.wide(grad), value)
    return ctx.cast(value, x.dtype)


def _nonlinear(ctx, call):
    name = call.name
    args = call.args()
    backward = name.endswith("_backward")
    if backward:
        dy, x, *params = args
    else:
        x, *params = args
        dy = None
    floating(x)
    if name in ("gelu", "gelu_backward"):
        return _gelu(ctx, x, params[0], dy)
    if name == "threshold_backward":
        return ctx.choose(ctx.binary("le", x, params[0]), 0., dy)
    if name in ("hardtanh", "hardtanh_backward"):
        lo, hi = params
        if not backward:
            return ctx.emit("clamp", x, minimum=lo, maximum=hi)
        outside = ctx.emit("logical_or", ctx.binary("le", x, lo), ctx.binary("ge", x, hi))
        return ctx.choose(outside, 0., dy)
    if name in ("leaky_relu", "leaky_relu_backward"):
        slope = scalar(params[0])
        need(not backward or not params[1] or slope >= 0., "negative leaky slope with saved output")
        arg = dy if backward else x
        return ctx.choose(ctx.binary("gt", x, 0.), arg, ctx.mul(slope, arg))
    u = ctx.wide(x)
    if name in ("softplus", "softplus_backward"):
        beta, threshold = params
        need(scalar(beta) > 0, "softplus requires positive beta")
        z = ctx.mul(u, beta)
        linear = ctx.binary("gt", z, threshold)
        if backward:
            result = ctx.choose(linear, 1., ctx.emit("sigmoid", z))
        else:
            correction = ctx.emit("log1p", ctx.emit("exp", ctx.emit("neg", ctx.emit("abs", z))))
            result = ctx.choose(linear, u, ctx.div(ctx.add(ctx.emit("relu", z), correction), beta))
    elif name == "sigmoid_backward":
        result = ctx.mul(u, ctx.sub(1., u))
    elif name == "tanh_backward":
        result = ctx.sub(1., ctx.mul(u, u))
    elif name == "silu_backward":
        gate = ctx.emit("sigmoid", u)
        result = ctx.mul(gate, ctx.add(1., ctx.mul(u, ctx.sub(1., gate))))
    else:
        raise Unsupported(f"unknown activation {name}")
    if backward:
        result = ctx.mul(ctx.wide(dy), result)
    return ctx.cast(result, x.dtype)


def elementwise(ctx, call):
    name = call.name
    if name.startswith("bitwise_"):
        operands = call.args("default", "Tensor")
        need(all(v.dtype == DType.BOOL for v in operands), "expected boolean operands")
        return ctx.emit(name.replace("bitwise_", "logical_"), *operands)
    if name in _BASIC:
        x, = call.args()
        if name not in ("logical_not",):
            floating(x)
        return ctx.emit(name, x)
    if name in _BINARY:
        return _binary(ctx, call)
    if name in _REDUCTIONS:
        return _reduce(ctx, call)
    if name in _NONLINEAR:
        return _nonlinear(ctx, call)
    if name == "pow":
        return _pow(ctx, *call.args("Tensor_Scalar"))
    if name == "where":
        cond, a, b = call.args("self", "ScalarSelf", "ScalarOther")
        return ctx.choose(cond, a, b)
    if name == "masked_fill":
        x, mask, value = call.args("Scalar", "Tensor")
        return ctx.choose(mask, ctx.cast(value, x.dtype), x)
    if name in ("clamp", "clamp_min", "clamp_max"):
        call.args("default", "Tensor")
        x = floating(call.values["self"])
        for key, op in (("min", "maximum"), ("max", "minimum")):
            bound = call.values.get(key)
            if bound is not None:
                x = ctx.binary(op, x, bound)
        return x
    if name == "lerp":
        x, y, weight = call.args("Scalar", "Tensor")
        # Anchor the interpolation at the closer endpoint. In particular
        # a weight of one must preserve a small end value beside a large start.
        start, end = ctx.wide(x), ctx.wide(y)
        w = ctx.cast(weight, DType.FP32)
        delta = ctx.sub(end, start)
        a = ctx.add(start, ctx.mul(delta, w))
        b = ctx.sub(end, ctx.mul(delta, ctx.sub(1., w)))
        near = ctx.binary("lt", ctx.emit("abs", w), .5)
        return ctx.cast(ctx.choose(near, a, b), x.dtype)
    raise Unsupported(f"unknown elementwise operation {name}")
