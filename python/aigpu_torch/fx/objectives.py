# SPDX-License-Identifier: Apache-2.0
"""Loss reductions and index-aware first-order derivatives."""

from __future__ import annotations

import math

from aigpu_cc import DType

from .builder import floating, scalar
from .movement import indices
from .types import need


_REGRESSION = {"mse_loss", "smooth_l1_loss", "huber_loss"}
_NLL = {"nll_loss_forward", "nll_loss_backward", "nll_loss2d_forward", "nll_loss2d_backward"}
OBJECTIVES = _REGRESSION | {kind + "_backward" for kind in _REGRESSION} | _NLL | {
    "binary_cross_entropy_with_logits", "log_sigmoid_forward", "log_sigmoid_backward",
}


def _reduced(ctx, value, reduction):
    need(reduction in (0, 1, 2), "unsupported loss reduction")
    if reduction == 0:
        return value
    return ctx.reduce("mean" if reduction == 1 else "sum", value, None, False)


def _regression(ctx, call):
    call.args()
    args = call.values
    x = floating(args["self"])
    target = floating(args["target"])
    reduction = args["reduction"]
    need(reduction in (0, 1, 2), "unsupported loss reduction")
    backward = "grad_output" in args
    name = call.name.removesuffix("_backward")
    difference = ctx.sub(ctx.wide(x), ctx.wide(target))
    if name == "mse_loss":
        value = ctx.mul(difference, 2.) if backward else ctx.emit("square", difference)
    else:
        huber = name == "huber_loss"
        radius = scalar(args["delta"] if huber else args["beta"])
        need(math.isfinite(radius) and radius >= 0 and (not huber or radius > 0), "invalid Huber radius")
        absolute = ctx.emit("abs", difference)
        if radius == 0:
            if backward:
                positive = ctx.binary("gt", difference, 0.)
                negative = ctx.binary("lt", difference, 0.)
                value = ctx.sub(ctx.cast(positive, DType.FP32), ctx.cast(negative, DType.FP32))
            else:
                value = absolute
        elif backward:
            clipped = ctx.emit("clamp", difference, minimum=-radius, maximum=radius)
            value = clipped if huber else ctx.div(clipped, radius)
        else:
            inside = ctx.mul(ctx.mul(.5, difference), difference)
            outside = ctx.sub(absolute, radius / 2)
            if huber:
                outside = ctx.mul(radius, outside)
            else:
                inside = ctx.div(inside, radius)
            value = ctx.choose(ctx.binary("lt", absolute, radius), inside, outside)
    if backward:
        upstream = ctx.wide(args["grad_output"])
        if reduction == 1:
            upstream = ctx.div(upstream, difference.spec.numel)
        value = ctx.mul(value, upstream)
    else:
        value = _reduced(ctx, value, reduction)
    return ctx.cast(value, x.dtype)


def _log_sigmoid(ctx, source):
    # -log(1 + exp(-x)), with the exponential argument nonpositive.
    negative = ctx.binary("minimum", source, 0.)
    tail = ctx.emit("exp", ctx.emit("neg", ctx.emit("abs", source)))
    return ctx.sub(negative, ctx.emit("log1p", tail)), tail


def _binary(ctx, call):
    x, target, weight, pos_weight, reduction = call.args()
    need(x.shape == target.shape, "binary target and logits differ")
    logits = ctx.wide(x)
    labels = ctx.wide(target)
    positive, _ = _log_sigmoid(ctx, logits)
    negative, _ = _log_sigmoid(ctx, ctx.emit("neg", logits))
    pos = ctx.mul(labels, positive)
    if pos_weight is not None:
        pos = ctx.mul(pos, ctx.wide(pos_weight))
    neg = ctx.mul(ctx.sub(1., labels), negative)
    loss = ctx.emit("neg", ctx.add(pos, neg))
    if weight is not None:
        loss = ctx.mul(loss, ctx.wide(weight))
    need(loss.shape == target.shape, "binary weights expanded the result")
    return ctx.cast(_reduced(ctx, loss, reduction), target.dtype)


def _flatten(ctx, source):
    if source.rank == 1:
        return ctx.reshape(source, (1, -1))
    if source.rank == 2:
        return source
    need(source.rank == 4, "expected a vector, class matrix or NCHW tensor")
    order = (0, 2, 3, 1)
    return ctx.reshape(ctx.emit("transpose", source, axes=order), (-1, source.shape[1]))


def _restore(ctx, source, scores):
    if scores.rank != 4:
        return ctx.reshape(source, scores.shape)
    batch, width, rows, cols = scores.shape
    grouped = ctx.reshape(source, (batch, rows, cols, width))
    return ctx.emit("transpose", grouped, axes=(0, 3, 1, 2))


def _nll(ctx, call):
    call.args()
    args = call.values
    scores = floating(args["self"])
    labels = indices(args["target"])
    reduction = args["reduction"]
    ignore = args["ignore_index"]
    need(reduction in (0, 1, 2), "invalid negative log likelihood reduction")
    need(type(ignore) is int and DType.I32.bounds[0] <= ignore <= DType.I32.bounds[1],
         "ignore_index must be a signed i32")
    flat = _flatten(ctx, scores)
    rows, classes = flat.shape
    need(labels.spec.numel == rows, "expected one class per row")
    index = ctx.reshape(labels, (rows, 1))
    valid = ctx.binary("ne", index, ignore)
    chosen = ctx.choose(valid, index, 0)
    if args["weight"] is not None:
        weight = ctx.wide(args["weight"])
        need(weight.shape == (classes,), "expected one weight per class")
        picked = ctx.emit("gather", weight, chosen, axis=0)
        mass = ctx.choose(valid, picked, 0.)
    else:
        mass = ctx.cast(valid, DType.FP32)
    if "grad_output" in args:
        dy = ctx.wide(args["grad_output"])
        if reduction == 1:
            dy = ctx.div(dy, ctx.wide(args["total_weight"]))
        elif reduction == 0:
            dy = ctx.reshape(dy, (rows, 1))
        updates = ctx.choose(valid, ctx.emit("neg", ctx.mul(mass, dy)), 0.)
        zeros = ctx.emit("fill", shape=flat.shape, dtype="fp32", value=0.)
        grad = ctx.emit("scatter_add", zeros, chosen, updates, axis=1)
        return ctx.cast(_restore(ctx, grad, scores), scores.dtype)
    selected = ctx.emit("take_along_axis", ctx.wide(flat), chosen, axis=1)
    losses = ctx.choose(valid, ctx.emit("neg", ctx.mul(selected, mass)), 0.)
    total = ctx.reduce("sum", mass, None, keep=False)
    if reduction == 0:
        loss = ctx.reshape(losses, labels.shape)
        if scores.rank != 1:
            total = ctx.emit("fill", shape=(), dtype="fp32", value=0.)
    else:
        loss = ctx.reduce("sum", losses, None, keep=False)
        if reduction == 1:
            loss = ctx.div(loss, total)
    return ctx.cast(loss, scores.dtype), ctx.cast(total, scores.dtype)


def objective(ctx, call):
    if call.name in _NLL:
        return _nll(ctx, call)
    if call.name == "binary_cross_entropy_with_logits":
        return _binary(ctx, call)
    if call.name == "log_sigmoid_forward":
        x, = call.args()
        value, tail = _log_sigmoid(ctx, ctx.wide(x))
        return ctx.cast(value, x.dtype), ctx.cast(tail, x.dtype)
    if call.name == "log_sigmoid_backward":
        dy, x, _ = call.args()
        slope = ctx.emit("sigmoid", ctx.emit("neg", ctx.wide(x)))
        return ctx.cast(ctx.mul(ctx.wide(dy), slope), x.dtype)
    return _regression(ctx, call)
