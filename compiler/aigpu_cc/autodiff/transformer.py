# SPDX-License-Identifier: Apache-2.0
"""FP32 normalization and rotary pullbacks, grouped and masked attention."""

from __future__ import annotations

from ..ir import DType, InvalidIR, Node
from .emit import Emitter
from .movement import unrepeat


def normalize(e: Emitter, node: Node, g, active):
    result = {}
    if len(active) == 3 and active[2]:
        result[2] = g
    if not any(active[:2]):
        return result
    x = e.wide(node.inputs[0])
    axis = node.options["axis"]
    axes = tuple(range(axis, e.type(x).rank))

    def mean(key):
        return e.op("mean", key, axes=axes, keepdims=True)

    centered = node.kind == "layer_norm"
    if centered:
        x = e.op("sub", x, mean(x))
    power = mean(e.op("square", x))
    inv = e.op("rsqrt", e.op("add", power, e.fill(node.options["epsilon"])))
    norm = e.times(x, inv)
    if len(active) >= 2 and active[1]:
        result[1] = e.times(g, norm)
    if active[0]:
        upstream = e.times(g, e.wide(node.inputs[1])) if len(active) >= 2 else g
        radial = e.times(norm, mean(e.times(upstream, norm)))
        if centered:
            upstream = e.op("sub", upstream, mean(upstream))
        result[0] = e.times(inv, e.op("sub", upstream, radial))
    return result


def _parts(e, key, width, interleaved):
    axis = e.type(key).rank-1
    if interleaved:
        return e.cut(key, axis, 0, width, 2), e.cut(key, axis, 1, width, 2)
    return e.cut(key, axis, 0, width//2), e.cut(key, axis, width//2, width)


def rotary(e: Emitter, node: Node, g, active):
    x, cosine, sine = node.inputs
    result = {}
    if active[0]:
        result[0] = e.op("rope", g, e.wide(cosine), e.op("neg", e.wide(sine)), **node.options)
    if active[1] or active[2]:
        u, v = _parts(e, e.wide(x), **node.options)
        a, b = _parts(e, g, **node.options)
        if active[1]:
            result[1] = e.op("add", e.times(u, a), e.times(v, b))
        if active[2]:
            result[2] = e.op("sub", e.times(u, b), e.times(v, a))
    return result


def _probability_gradient(e, p, g, axis, *, log=False):
    """Choose one reference element per row to preserve tiny dominant-class derivatives.

    For softmax, subtracting one constant from every upstream component
    leaves J^T g unchanged. Center at the mode before the mean. For
    log-softmax, reconstruct one derivative from translation invariance.
    Neither branch requires subtracting a probability rounded to one.
    """
    mode = e.op("argmax", p, axis=axis, keepdims=True)

    def total(key):
        return e.op("sum", key, axes=(axis,), keepdims=True)

    if log:
        raw = e.op("sub", g, e.times(p, total(g)))
        locations = e.axis(e.shape(p)[axis], e.type(p).rank, axis)
        peak = e.op("eq", locations, mode)
        others = e.op("where", peak, e.fill(0.), raw)
        return e.op("where", peak, e.op("neg", total(others)), raw)
    anchor = e.op("take_along_axis", g, mode, axis=axis)
    shift = e.op("sub", g, anchor)
    weighted = e.times(p, shift)
    return e.op("sub", weighted, e.times(p, total(weighted)))


def softmax(e: Emitter, node: Node, g, active):
    axis = node.options["axis"]
    if node.kind == "softmax" and node.type.dtype is DType.FP32:
        p = node.name
    else:
        p = e.op("softmax", e.wide(node.inputs[0]), axis=axis)
    return {0: _probability_gradient(e, p, g, axis, log=node.kind == "log_softmax")}


def _visibility(e, rows, columns, args):
    """Relative key coordinates in the bottom-right aligned query frame."""
    right = 0 if args["causal"] else args["window_right"]
    left = args["window_left"]
    if left < 0 and right < 0:
        return None

    def index(value):
        return e.fill(value, dtype=DType.I32)

    query = e.op("add", e.axis(rows, 2, 0), index(columns-rows))
    delta = e.op("sub", e.axis(columns, 2, 1), query)
    valid = None
    if left >= 0:
        valid = e.op("ge", delta, index(-left))
    if right >= 0:
        high = e.op("le", delta, index(right))
        valid = high if valid is None else e.op("logical_and", valid, high)
    return valid


def _probabilities(e, node, q, k):
    args = node.options
    scores = e.times(e.op("matmul", q, k, transpose_b=True), e.fill(args["scale"]))
    allowed = _visibility(e, *e.shape(scores)[2:], args)
    if len(node.inputs) == 4:
        mask = node.inputs[3]
        if e.type(mask).dtype is DType.FP32:
            scores = e.op("add", scores, mask)
        else:
            allowed = mask if allowed is None else e.op("logical_and", allowed, mask)
    if allowed is not None:
        scores = e.op("where", allowed, scores, e.negative_infinity())
    if args.get("empty", "zero") == "nan":
        return e.op("softmax", scores, axis=3)
    peak = e.op("max", scores, axes=(3,), keepdims=True)
    empty = e.op("eq", peak, e.negative_infinity())
    zero = e.fill(0.)
    safe = e.op("where", empty, zero, scores)
    weights = e.op("softmax", safe, axis=3)
    return e.op("where", empty, zero, weights)


def attention(e: Emitter, node: Node, g, active):
    """Expand one attention adjoint within the explicit batched score budget.

    K/V heads repeat in consecutive groups. Their gradients reduce over
    exactly those groups, not every query head or every batch.
    """
    q, k, v = node.inputs[:3]
    batch, heads, rows, _ = e.shape(q)
    groups, columns = e.shape(k)[1:3]
    if batch*heads*rows*columns > e.policy.max_scores:
        raise InvalidIR("attention adjoint exceeds expanded score limit")
    repeat = heads//groups

    def expand(key):
        data = e.wide(key)
        return data if repeat == 1 else e.op("repeat", data, axis=1, count=repeat)

    query, keys = e.wide(q), expand(k)
    p = _probabilities(e, node, query, keys)
    result = {}
    if active[2]:
        dv = e.op("matmul", p, g, transpose_a=True)
        result[2] = unrepeat(e, dv, e.shape(v), 1, repeat)
    if active[0] or active[1] or (len(active) == 4 and active[3]):
        dp = e.op("matmul", g, expand(v), transpose_b=True)
        ds = _probability_gradient(e, p, dp, 3)
        if len(active) == 4 and active[3]:
            result[3] = ds
        if active[0] or active[1]:
            product = e.times(ds, e.fill(node.options["scale"]))
            if active[0]:
                result[0] = e.op("matmul", product, keys)
            if active[1]:
                dk = e.op("matmul", product, query, transpose_a=True)
                result[1] = unrepeat(e, dk, e.shape(k), 1, repeat)
    return result


def fused(e: Emitter, node: Node, g, active):
    """Differentiate a floating normalize_apply at its rounded residual sum."""
    args = node.options
    residual = args["residual"]
    start = 1+int(residual)
    source = e.op("add", *node.inputs[:2]) if residual else node.inputs[0]
    local = Node(node.name, args["mode"], (source, *node.inputs[start:]), node.type,
                 (("axis", args["axis"]), ("epsilon", args["epsilon"])))
    selected = (any(active[:start]), *active[start:])
    dx = normalize(e, local, g, selected)
    return {i: dx[0 if i < start else i-start+1] for i, wanted in enumerate(active) if wanted}
