# SPDX-License-Identifier: Apache-2.0
"""Adjoints of dense contractions, implicit convolution and their transposes."""

from __future__ import annotations

from ..ir import Node
from .algebra import activated
from .emit import Emitter


def _delta(e, node, g):
    """Fused activations need the biased preactivation, even when y has been saved."""
    mode = node.options["activation"]
    if mode == "none":
        return g
    pre = e.op(node.kind, *node.inputs, **{**node.options, "activation": "none"})
    return activated(e, mode, pre, g)


def matmul(e: Emitter, node: Node, g, active):
    a, b = node.inputs[:2]
    ta = node.options["transpose_a"]
    tb = node.options["transpose_b"]
    dx = {}
    g = _delta(e, node, g)
    if active[0] or active[1]:
        q = e.with_product_precision(g, a)
        if active[0]:
            # Return the logical, untransposed dA. Broadcast batch axes
            # are collapsed by the same reduction used for pointwise ops.
            product = e.op("matmul", q, e.with_product_precision(b, b), transpose_b=not tb)
            dx[0] = e.transpose_matrix(product) if ta else product
        if active[1]:
            product = e.op("matmul", e.with_product_precision(a, a), q, transpose_a=not ta)
            dx[1] = e.transpose_matrix(product) if tb else product
    if len(active) == 3 and active[2]:
        dx[2] = g
    return dx


def _geometry(node):
    return {k: v for k, v in node.options.items() if k in ("groups", "stride", "dilation", "padding")}


def convolution(e: Emitter, node: Node, g, active):
    a, b = node.inputs[:2]
    kwargs = _geometry(node)
    result = {}
    if node.kind == "conv2d":
        g = _delta(e, node, g)
        # FP32 dy can combine with a low precision primal without
        # explicitly materializing a widened source or filter.
        if active[0] or active[1]:
            q = e.with_product_precision(g, a)
            if active[0]:
                result[0] = e.op("conv2d_dx", q, b, input_shape=e.shape(a), **kwargs)
            if active[1]:
                result[1] = e.op("conv2d_dw", a, q, filter_shape=e.shape(b), **kwargs)
        if len(active) == 3 and active[2]:
            result[2] = e.op("sum", g, axes=(0, 2, 3))
    elif node.kind == "conv2d_dx":
        # X-gradient(q, w) is linear in each argument separately.
        if active[0]:
            result[0] = e.op("conv2d", e.with_product_precision(g, b),
                             e.with_product_precision(b, b), **kwargs)
        if active[1]:
            result[1] = e.op("conv2d_dw", e.with_product_precision(g, a), e.with_product_precision(a, a),
                             filter_shape=e.shape(b), **kwargs)
    else:
        # Filter-gradient(x, q) has the same trilinear form.
        if active[0]:
            result[0] = e.op("conv2d_dx", e.with_product_precision(b, b), e.with_product_precision(g, b),
                             input_shape=e.shape(a), **kwargs)
        if active[1]:
            result[1] = e.op("conv2d", e.with_product_precision(a, a),
                             e.with_product_precision(g, a), **kwargs)
    return result
