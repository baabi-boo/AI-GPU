# SPDX-License-Identifier: Apache-2.0
"""Differentiation at fixed 2:4 masks, including short K groups and transposed outputs."""

from __future__ import annotations

from ..ir import DType, Node
from ..ir.types import broadcast_shape
from .emit import Emitter
from .products import _delta


def _positions(e, values, masks):
    """Dense K location for each packed logical value.

    The low mask bit determines whether the pair starts at lane zero.
    The only legal pair starting at lane two is 1100. The larger lane
    is the position of the highest set bit. A singleton tail never
    requests an upper lane. The primal checks mask legality.
    """
    def index(n):
        return e.fill(n, dtype=DType.I32)

    packed = e.op("arange", stop=e.shape(values)[-1])
    group = e.op("floor_div", packed, index(2))
    raw = e.cast(e.op("gather", masks, group, axis=-1), DType.I32)
    start = e.op("eq", e.op("mod", raw, index(2)), index(1))
    high_pair = e.op("eq", raw, index(12))
    lower = e.op("where", start, index(0), e.op("where", high_pair, index(2), index(1)))
    large = e.op("ge", raw, index(8))
    upper = e.op("where", large, index(3), e.op("where", e.op("ge", raw, index(4)), index(2), index(1)))
    second = e.op("eq", e.op("mod", packed, index(2)), index(1))
    local = e.op("where", second, upper, lower)
    return e.op("add", e.times(group, index(4)), local)


def sparse(e: Emitter, node: Node, g, active):
    """Only the selected values receive updates. Masks and omitted lanes stay fixed."""
    a, mask, b = node.inputs[:3]
    result = {}
    g = _delta(e, node, g)
    if len(active) == 4 and active[3]:
        result[3] = g
    if not active[0] and not active[2]:
        return result
    tb = node.options["transpose_b"]
    length = e.shape(b)[-1 if tb else -2]
    indices = _positions(e, a, mask)
    if node.options["transpose_out"]:
        g = e.transpose_matrix(g)
    q = e.with_product_precision(g, a)
    if active[0]:
        full = e.op("matmul", q, e.with_product_precision(b, b), transpose_b=not tb)
        # Each occurrence of a broadcast compressed matrix uses its
        # own mask before the outer batch reduction into that operand.
        shape = broadcast_shape(e.shape(a), (*e.shape(full)[:-1], 1))
        result[0] = e.op("take_along_axis", full, e.broadcast(indices, shape), axis=-1)
    if active[2]:
        base = e.fill(0., (*e.shape(a)[:-1], length))
        dense = e.op("scatter_add", base, indices, e.wide(a), axis=-1)
        db = e.op("matmul", e.with_product_precision(dense, a), q, transpose_a=True)
        result[2] = e.transpose_matrix(db) if tb else db
    return result
