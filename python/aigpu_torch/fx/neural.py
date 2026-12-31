# SPDX-License-Identifier: Apache-2.0
"""Functional dense, normalization and attention operations and their adjoints."""

from __future__ import annotations

import math

import torch

from aigpu_cc import DType

from .builder import floating, scalar
from .movement import squeeze
from .types import Unsupported, dtype, need


_PRODUCTS = {"mm", "linear", "mv", "bmm", "matmul", "dot", "addmm", "addmv", "baddbmm"}
_SOFTMAX = {"_softmax", "_log_softmax", "softmax", "log_softmax", "_softmax_backward_data",
            "_log_softmax_backward_data", "_safe_softmax"}
_NORMALIZE = {"native_layer_norm", "native_layer_norm_backward", "layer_norm", "rms_norm"}
_ATTENTION = {"scaled_dot_product_attention", "_scaled_dot_product_flash_attention_for_cpu",
              "_scaled_dot_product_flash_attention_for_cpu_backward"}
NEURAL = _PRODUCTS | _SOFTMAX | _NORMALIZE | _ATTENTION


def _product(ctx, call):
    name = call.name
    args = call.args()
    if name == "linear":
        x, weight, bias = args
        need(weight.rank == 2, "expected a matrix of linear weights")
        if x.rank > 1 and x.dtype == weight.dtype == DType.FP32:
            operands = (x, weight) if bias is None else (x, weight, bias)
            return ctx.emit("matmul", *operands, transpose_b=True)
        result = ctx.matmul(x, ctx.transpose(weight, 0, 1))
        return ctx.add(result, bias) if bias is not None else result
    if name in ("mm", "mv", "bmm", "matmul", "dot"):
        return ctx.matmul(*args)
    bias, x, y, beta, alpha = args
    if beta == alpha == 1 and name == "addmm" and x.dtype == y.dtype == DType.FP32:
        return ctx.emit("matmul", x, y, bias)
    result = ctx.matmul(x, y)
    scaled = ctx.scale(result, alpha)
    # ATen guarantees a NaN in a zero-weight bias is ignored.
    if scalar(beta) == 0:
        return scaled
    return ctx.add(scaled, ctx.scale(bias, beta))


def _empty(ctx, x, axis):
    peak = ctx.reduce("max", x, axis)
    return ctx.binary("eq", peak, -math.inf)


def _softmax(ctx, call):
    name = call.name
    log = "log" in name
    if name.endswith("_backward_data"):
        dy, y, dim, input_dtype = call.args()
        g = ctx.wide(dy)
        out = ctx.wide(y)
        if log:
            dx = ctx.sub(g, ctx.mul(ctx.emit("exp", out), ctx.reduce("sum", g, dim)))
        else:
            dot = ctx.reduce("sum", ctx.mul(g, out), dim)
            dx = ctx.mul(ctx.sub(g, dot), out)
        return ctx.cast(dx, dtype(input_dtype))
    if name in ("_softmax", "_log_softmax"):
        x, axis, upcast = call.args()
        if upcast:
            x = ctx.wide(x)
    else:
        x, axis, target = call.args("default" if name == "_safe_softmax" else "int")
        if target is not None:
            x = ctx.cast(x, dtype(target))
    if not x.rank:
        need(axis in (-1, 0), "scalar softmax axis is invalid")
        vector = ctx.reshape(x, (1,))
        out = ctx.emit("log_softmax" if log else "softmax", vector, axis=0)
        return ctx.reshape(out, ())
    result = ctx.emit("log_softmax" if log else "softmax", x, axis=axis)
    if name == "_safe_softmax":
        return ctx.choose(_empty(ctx, x, axis), 0., result)
    return result


def _norm_shape(x, normalized):
    n = len(normalized)
    need(0 < n <= x.rank and x.shape[-n:] == tuple(normalized), "inconsistent normalized axes")
    return tuple(range(x.rank - n, x.rank))


def _norm(ctx, call):
    call.args()
    args = call.values
    x, weight = args["input"], args["weight"]
    normalized = args["normalized_shape"]
    dims = _norm_shape(x, normalized)
    bias = args.get("bias")
    eps = args.get("eps")
    if eps is None:
        eps = torch.finfo(x.logical).eps
    need(scalar(eps) > 0 and math.isfinite(eps), "epsilon must be positive and finite")
    rms = call.name == "rms_norm"
    values = (x,)
    if weight is not None:
        values += (weight,)
        if bias is not None:
            values += (bias,)
    result = ctx.emit("rms_norm" if rms else "layer_norm", *values, axis=dims[0], epsilon=eps)
    if weight is None and bias is not None:
        result = ctx.add(result, bias)
    if call.name != "native_layer_norm":
        return result
    # Auxiliary statistics disappear at graph slicing when the layer
    # is used for inference and only the normalized output is live.
    source = ctx.wide(x)
    mean = ctx.reduce("mean", source, dims)
    centered = ctx.sub(source, mean)
    variance = ctx.reduce("mean", ctx.emit("square", centered), dims)
    inv = ctx.emit("rsqrt", ctx.add(variance, eps))
    stats_type = weight.dtype if weight is not None else bias.dtype if bias is not None else x.dtype
    return result, ctx.cast(mean, stats_type), ctx.cast(inv, stats_type)


def _norm_backward(ctx, call):
    dy, x, normalized, mean, inv, weight, bias, selected = call.args()
    dims = _norm_shape(x, normalized)
    groups = tuple(range(dims[0]))
    g = ctx.wide(dy)
    rstd = ctx.wide(inv)
    normalized_value = ctx.mul(ctx.sub(ctx.wide(x), ctx.wide(mean)), rstd)
    dx = dw = db = None
    if selected[0]:
        du = ctx.mul(g, ctx.wide(weight)) if weight is not None else g
        shift = ctx.reduce("mean", du, dims)
        scale = ctx.reduce("mean", ctx.mul(du, normalized_value), dims)
        centered = ctx.sub(ctx.sub(du, shift), ctx.mul(normalized_value, scale))
        dx = ctx.cast(ctx.mul(centered, rstd), x.dtype)

    def collapse(source, target):
        need(target is not None, "requested gradient for an absent normalization parameter")
        result = ctx.reduce("sum", source, groups, keep=False) if groups else ctx.emit("copy", source)
        return ctx.cast(result, target.dtype)

    if selected[1]:
        dw = collapse(ctx.mul(g, normalized_value), weight)
    if selected[2]:
        db = collapse(g, bias)
    return dx, dw, db


def _attention_mask(ctx, query, key, mask, causal):
    if not causal:
        return mask
    # PyTorch uses an upper-left triangle for unequal lengths.
    # TensorIR's causal flag aligns the final query and final key.
    # Make the frontend policy explicit for every rectangular score.
    rows = query.shape[2]
    cols = key.shape[2]
    row = ctx.reshape(ctx.emit("arange", stop=rows), (rows, 1))
    column = ctx.reshape(ctx.emit("arange", stop=cols), (1, cols))
    triangle = ctx.binary("le", column, row)
    if mask is None:
        return triangle
    if mask.dtype == DType.BOOL:
        return ctx.emit("logical_and", triangle, mask)
    return ctx.choose(triangle, ctx.wide(mask), -math.inf)


def _scores(ctx, q, k, mask, scale):
    raw = ctx.matmul(ctx.wide(q), ctx.wide(k), transpose_b=True)
    score = ctx.scale(raw, scale)
    if mask is not None:
        if mask.dtype == DType.BOOL:
            score = ctx.choose(mask, score, -math.inf)
        else:
            score = ctx.add(score, ctx.wide(mask))
    return score


def _attention(ctx, call):
    call.args()
    data = call.values
    q, k, v = (data[key] for key in ("query", "key", "value"))
    need(q.rank == k.rank == v.rank == 4, "attention requires batch, head, token and feature axes")
    need(q.dtype.floating and q.dtype == k.dtype == v.dtype, "attention dtypes must agree")
    need(q.shape[:2] == k.shape[:2] == v.shape[:2] and k.shape[2] == v.shape[2] and
         q.shape[-1] == k.shape[-1], "incompatible attention shapes")
    need(data["dropout_p"] == 0, "stochastic attention requires an explicit mask")
    causal = data["is_causal"]
    scale = data["scale"]
    scale = q.shape[-1] ** -.5 if scale is None else scalar(scale)
    need(math.isfinite(scale) and scale > 0., "attention scale must be positive and finite")
    mask = data.get("attn_mask")
    if mask is not None and mask.dtype != DType.BOOL:
        mask = ctx.wide(mask)
    mask = _attention_mask(ctx, q, k, mask, causal)
    if not call.name.endswith("_backward"):
        inputs = (q, k, v) if mask is None else (q, k, v, mask)
        result = ctx.emit("attention", *inputs, scale=scale)
        if call.name == "scaled_dot_product_attention":
            return result
        score = _scores(ctx, q, k, mask, scale)
        lse = ctx.reduce("logsumexp", score, -1)
        lse = ctx.choose(_empty(ctx, score, -1), 0., lse)
        return result, squeeze(ctx, lse, (-1,))
    # Recompute centered probabilities instead of subtracting a rounded
    # saved log-partition value from each potentially very large score.
    scores = _scores(ctx, q, k, mask, scale)
    empty = _empty(ctx, scores, -1)
    probs = ctx.emit("softmax", ctx.choose(empty, 0., scores), axis=-1)
    probs = ctx.choose(empty, 0., probs)
    grad = ctx.wide(data["grad_out"])
    dp = ctx.matmul(grad, ctx.wide(v), transpose_b=True)
    dot = ctx.reduce("sum", ctx.mul(probs, dp), -1)
    ds = ctx.scale(ctx.mul(probs, ctx.sub(dp, dot)), scale)
    dq = ctx.matmul(ds, ctx.wide(k))
    dk = ctx.matmul(ds, ctx.wide(q), transpose_a=True)
    dv = ctx.matmul(probs, grad, transpose_a=True)
    return tuple(ctx.cast(d, q.dtype) for d in (dq, dk, dv))


def neural(ctx, call):
    name = call.name
    if name in _PRODUCTS:
        return _product(ctx, call)
    if name in _SOFTMAX:
        return _softmax(ctx, call)
    if name == "native_layer_norm_backward":
        return _norm_backward(ctx, call)
    if name in _NORMALIZE:
        return _norm(ctx, call)
    if name in _ATTENTION:
        return _attention(ctx, call)
    raise Unsupported(f"unrecognized neural operation {name}")
