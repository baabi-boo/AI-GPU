# SPDX-License-Identifier: Apache-2.0
"""Fixed-selection expert derivatives with explicit shared and remapped parameter updates."""

from __future__ import annotations

from ..ir import Node
from ..moe.signature import Problem, Router
from .algebra import activated
from .emit import Emitter
from .transformer import _probability_gradient


class _Routes:
    """Logical expert IDs select scores. Physical IDs select parameter rows."""

    def __init__(self, e, p):
        self.e = e
        self.problem = p
        keys = p.operation.inputs
        data = keys[p.first_route]
        self.ordinal = p.first_route+int(p.router == Router.EXTERNAL)
        self.probabilities = None
        if p.router == Router.EXTERNAL:
            self.logical = data
            self.weight = keys[self.ordinal]
        else:
            self.logical = e.op("topk_indices", data, axis=1, k=p.k, largest=True)
            if p.router == Router.SELECTED:
                chosen = e.op("take_along_axis", data, self.logical, axis=1)
                self.weight = e.op("softmax", chosen, axis=1)
            else:
                self.probabilities = e.op("softmax", data, axis=1)
                self.weight = e.op("take_along_axis", self.probabilities, self.logical, axis=1)
        if p.mapped:
            self.physical = e.op("gather", keys[p.mapping], self.logical, axis=0)
        else:
            self.physical = self.logical

    def pullback(self, g):
        e, p = self.e, self.problem
        if p.router == Router.EXTERNAL:
            return g
        base = e.fill(0., (p.tokens, p.experts))
        if p.router == Router.SELECTED:
            local = _probability_gradient(e, self.weight, g, 1)
            return e.op("scatter_add", base, self.logical, local, axis=1)
        expanded = e.op("scatter_add", base, self.logical, g, axis=1)
        return _probability_gradient(e, self.probabilities, expanded, 1)

    def gather(self, ordinal):
        key = self.problem.operation.inputs[ordinal]
        return self.e.op("gather", key, self.physical, axis=0)

    def combine(self, ordinal, updates):
        """Sum over all routes, including repeated experts in one token."""
        e, p = self.e, self.problem
        shape = p.inputs[ordinal].shape
        count = p.tokens*p.k
        span = (count, *shape[1:])
        ids = e.reshape(self.physical, (count, 1, 1))
        ids = e.broadcast(ids, span)
        base = e.fill(0., shape)
        return e.op("scatter_add", base, ids, e.reshape(updates, span), axis=0)


def _activation(e, mode, x):
    return x if mode == "none" else e.op(mode, x)


def _project(e, routes, inputs):
    p = routes.problem
    up = e.op("matmul", inputs, routes.gather(1))
    gate = e.op("matmul", inputs, routes.gather(3)) if p.gated else up
    basis = _activation(e, p.activation, gate)
    hidden = e.times(up, basis) if p.gated else basis
    stored = e.cast(hidden, p.inputs[2].dtype)
    return up, gate, basis, stored


def _input_projection(e, routes, result, active, inputs, ordinal, delta):
    p = routes.problem
    q = e.with_product_precision(delta, p.operation.inputs[ordinal])
    if active[ordinal]:
        x = e.with_product_precision(inputs, p.operation.inputs[0])
        raw = e.op("matmul", x, q, transpose_a=True)
        result[ordinal] = routes.combine(ordinal, raw)
    if active[0]:
        w = e.with_product_precision(routes.gather(ordinal), p.operation.inputs[ordinal])
        return e.op("matmul", q, w, transpose_b=True)
    return None


def experts(e: Emitter, node: Node, g, active):
    """Apply the product rule on each selected route, then reverse the dispatcher.

    Selection is discrete and top-k ties keep the forward order. FULL
    routing still differentiates softmax normalization on *all* logits.
    Individual expert contractions are ordinary TensorIR matmuls and
    can use a different reduction order from the fused forward operator.
    """
    p = Problem(node, tuple(map(e.type, node.inputs)))
    result = {}
    if p.residual and active[-1]:
        result[len(active)-1] = g
        if not any(active[:-1]):
            return result
    routes = _Routes(e, p)
    inputs = e.reshape(node.inputs[0], (p.tokens, 1, 1, p.width))
    up, gate, basis, hidden = _project(e, routes, inputs)
    expanded = e.reshape(g, (p.tokens, 1, 1, p.outputs))
    if active[routes.ordinal]:
        projected = e.op("matmul", hidden, routes.gather(2))
        dw = e.op("sum", e.times(projected, expanded), axes=(2, 3))
        result[routes.ordinal] = routes.pullback(dw)
    if not any(active[:p.first_route]):
        return result
    weights = e.reshape(routes.weight, (p.tokens, p.k, 1, 1))
    delta = e.with_product_precision(e.times(expanded, weights), node.inputs[2])
    if active[2]:
        h = e.with_product_precision(hidden, node.inputs[2])
        matrices = e.op("matmul", h, delta, transpose_a=True)
        result[2] = routes.combine(2, matrices)
    needs_gate = p.gated and (active[0] or active[3])
    needs_up = active[0] or active[1]
    if not needs_gate and not needs_up:
        return result
    down = e.with_product_precision(routes.gather(2), node.inputs[2])
    dh = e.op("matmul", delta, down, transpose_b=True)
    contributions = []
    if needs_up:
        du = e.times(dh, basis) if p.gated else activated(e, p.activation, up, dh)
        dx = _input_projection(e, routes, result, active, inputs, 1, du)
        if dx is not None:
            contributions.append(dx)
    if needs_gate:
        dg = activated(e, p.activation, gate, e.times(dh, up))
        dx = _input_projection(e, routes, result, active, inputs, 3, dg)
        if dx is not None:
            contributions.append(dx)
    if active[0]:
        result[0] = e.op("sum", e.total(contributions), axes=(1, 2))
    return result
