# SPDX-License-Identifier: Apache-2.0
"""Pullbacks for scalar primitives, comparisons used as gates and reductions."""

from __future__ import annotations

import math

from ..ir import DType, InvalidIR, Node
from ..ir.infer import FLOAT_UNARY, NUMERIC_UNARY
from .emit import Emitter


UNARY = FLOAT_UNARY | NUMERIC_UNARY | {"cast"}
BINARY = frozenset({"add", "sub", "mul", "div", "minimum", "maximum", "where", "swiglu", "geglu"})
REDUCTIONS = frozenset({"sum", "mean", "variance", "logsumexp", "min", "max", "cumsum", "segmented_sum"})


def _sigmoid(e, x):
    return e.op("sigmoid", x), e.op("sigmoid", e.op("neg", x))


def _gelu(e, x):
    scaled = e.times(x, e.fill(math.sqrt(.5)))
    cdf = e.times(e.fill(.5), e.op("add", e.fill(1.), e.op("erf", scaled)))
    exponent = e.times(e.op("square", x), e.fill(-.5))
    density = e.times(e.op("exp", exponent), e.fill(1/math.sqrt(2*math.pi)))
    return e.op("add", cdf, e.times(x, density))


def activated(e: Emitter, mode: str, x: str, g: str):
    """The derivative of a standalone or fused activation at its preactivation."""
    if mode == "none":
        return g
    if mode == "relu":
        zero = e.fill(0.)
        return e.op("where", e.op("gt", x, zero), g, zero)
    if mode == "gelu":
        return e.times(g, _gelu(e, x))
    if mode == "silu":
        pos, neg = _sigmoid(e, x)
        return e.times(g, pos, e.op("add", e.fill(1.), e.times(x, neg)))
    raise InvalidIR(f"unsupported activation derivative {mode}")


def _absolute(e, x, g):
    zero = e.fill(0.)
    neg = e.op("where", e.op("lt", x, zero), e.op("neg", g), zero)
    return e.op("where", e.op("gt", x, zero), g, neg)


def _clamp(e, x, g, options):
    low = e.op("ge", x, e.fill(options["minimum"]))
    high = e.op("le", x, e.fill(options["maximum"]))
    return e.op("where", e.op("logical_and", low, high), g, e.fill(0.))


def unary(e: Emitter, node: Node, g, active):
    op = node.kind
    x = e.wide(node.inputs[0])
    if op in ("floor", "ceil", "round"):
        result = e.fill(0., node.type.shape)
    elif op == "cast":
        # Real-to-real storage conversion has an identity tangent.
        result = g
    elif op == "abs":
        result = _absolute(e, x, g)
    elif op == "neg":
        result = e.op("neg", g)
    elif op == "clamp":
        result = _clamp(e, x, g, node.options)
    elif op == "square":
        result = e.times(g, x, e.fill(2.))
    elif op == "reciprocal":
        result = e.op("neg", e.op("div", e.op("div", g, x), x))
    elif op in ("sqrt", "rsqrt"):
        dx = e.times(g, e.fill(.5), e.op("rsqrt", x))
        result = dx if op == "sqrt" else e.op("neg", e.op("div", dx, x))
    elif op in ("exp", "expm1"):
        y = node.name if op == "exp" and node.type.dtype is DType.FP32 else e.op("exp", x)
        result = e.times(g, y)
    elif op in ("log", "log1p"):
        d = x if op == "log" else e.op("add", x, e.fill(1.))
        result = e.op("div", g, d)
    elif op == "sin":
        result = e.times(g, e.op("cos", x))
    elif op == "cos":
        result = e.op("neg", e.times(g, e.op("sin", x)))
    elif op == "tanh":
        a, b = _sigmoid(e, e.times(x, e.fill(2.)))
        result = e.times(g, a, b, e.fill(4.))
    elif op == "sigmoid":
        result = e.times(g, *_sigmoid(e, x))
    elif op == "erf":
        density = e.op("exp", e.op("neg", e.op("square", x)))
        result = e.times(g, density, e.fill(2/math.sqrt(math.pi)))
    else:
        result = activated(e, op, x, g)
    return {0: result}


def _extreme(e, kind, x, y, g):
    wins = e.op("lt" if kind == "minimum" else "gt", x, y)
    tied = e.op("eq", x, y)
    tie = e.op("where", tied, e.times(g, e.fill(.5)), e.fill(0.))
    return e.op("where", wins, g, tie)


def binary(e: Emitter, node: Node, g, active):
    kind = node.kind
    contributions = {}
    if kind == "where":
        predicate = node.inputs[0]
        zero = e.fill(0.)
        if active[1]:
            contributions[1] = e.op("where", predicate, g, zero)
        if active[2]:
            contributions[2] = e.op("where", predicate, zero, g)
        return contributions
    if kind in ("add", "sub"):
        if active[0]:
            contributions[0] = g
        if active[1]:
            contributions[1] = g if kind == "add" else e.op("neg", g)
        return contributions
    a, b = node.inputs
    if kind == "mul":
        if active[0]:
            contributions[0] = e.times(g, e.wide(b))
        if active[1]:
            contributions[1] = e.times(g, e.wide(a))
    elif kind == "div":
        y = e.wide(b)
        if active[0]:
            contributions[0] = e.op("div", g, y)
        if active[1]:
            ratio = e.op("div", e.wide(a), y)
            contributions[1] = e.op("neg", e.times(e.op("div", g, y), ratio))
    elif kind in ("minimum", "maximum"):
        x, y = e.wide(a), e.wide(b)
        if active[0]:
            contributions[0] = _extreme(e, kind, x, y, g)
        if active[1]:
            contributions[1] = _extreme(e, kind, y, x, g)
    elif kind in ("swiglu", "geglu"):
        mode = "silu" if kind == "swiglu" else "gelu"
        x = e.wide(a)
        if active[0]:
            contributions[0] = activated(e, mode, x, e.times(g, e.wide(b)))
        if active[1]:
            contributions[1] = e.times(g, e.op(mode, x))
    else:
        raise InvalidIR(f"unsupported pointwise derivative {kind}")
    return contributions


def _partition(e, x, axes):
    """Normalize shifted exponentials, avoiding subtraction of a rounded log partition."""
    high = e.op("max", x, axes=axes, keepdims=True)
    raw = e.op("exp", e.op("sub", x, high))
    total = e.op("sum", raw, axes=axes, keepdims=True)
    return e.op("div", raw, total)


def _segmented(e: Emitter, node: Node, g, active):
    """Transpose each lower triangular block, including an optional broadcast carry."""
    opts = node.options
    axis, reverse = opts["axis"], opts["reverse"]
    shape = e.shape(g)
    width = shape[axis]
    head = e.broadcast(node.inputs[1], shape)
    result = {}
    if active[0]:
        # A head is a cut immediately before the corresponding forward
        # sample. The inverse traversal cuts one sample farther along.
        edge = e.fill(False, shape[:axis]+(1,)+shape[axis+1:], dtype=DType.BOOL)
        if width == 1:
            tails = edge
        elif reverse:
            tails = e.op("concat", edge, e.cut(head, axis, 0, width-1), axis=axis)
        else:
            tails = e.op("concat", e.cut(head, axis, 1, width), edge, axis=axis)
        result[0] = e.op("segmented_sum", g, tails, axis=axis, reverse=not reverse,
                         exclusive=opts["exclusive"])
    if len(active) == 3 and active[2]:
        counts = e.op("cumsum", e.cast(head, DType.I32), axis=axis, reverse=reverse)
        initial = e.op("eq", counts, e.fill(0, dtype=DType.I32))
        live = e.op("where", initial, g, e.fill(0.))
        result[2] = e.op("sum", live, axes=(axis,))
    return result


def reduction(e: Emitter, node: Node, g, active):
    if node.kind == "segmented_sum":
        return _segmented(e, node, g, active)
    key, = node.inputs
    shape = e.shape(key)
    kind = node.kind
    opts = node.options
    if kind == "cumsum":
        return {0: e.op("cumsum", g, axis=opts["axis"], reverse=not opts["reverse"],
                        exclusive=opts["exclusive"])}
    axes = opts["axes"]
    count = math.prod(shape[i] for i in axes)
    delta = e.expand_reduced(g, shape, axes)
    if kind == "sum":
        result = delta
    elif kind == "mean":
        result = e.op("div", delta, e.fill(float(count)))
    elif kind == "variance":
        x = e.wide(key)
        centered = e.op("sub", x, e.op("mean", x, axes=axes, keepdims=True))
        result = e.times(centered, e.fill(2./(count-opts["correction"])), delta)
    elif kind == "logsumexp":
        result = e.times(delta, _partition(e, e.wide(key), axes))
    elif kind in ("min", "max"):
        high = e.expand_reduced(e.wide(node.name), shape, axes)
        tied = e.op("eq", e.wide(key), high)
        mass = e.op("sum", e.cast(tied, DType.FP32), axes=axes, keepdims=True)
        result = e.op("where", tied, e.op("div", delta, mass), e.fill(0.))
    else:
        raise InvalidIR(f"unsupported reduction derivative {kind}")
    return {0: result}


def dequantize(e: Emitter, node: Node, g, active):
    """Codes and zero points are discrete. A real scale has an ordinary derivative."""
    centered = e.cast(node.inputs[0], DType.FP32)
    if len(node.inputs) == 3:
        centered = e.op("sub", centered, e.cast(node.inputs[2], DType.FP32))
    return {1: e.times(g, centered)}
