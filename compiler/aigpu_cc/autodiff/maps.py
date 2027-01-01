# SPDX-License-Identifier: Apache-2.0
"""Differentiate an explicit single-result FP32 map in its local SSA value space."""

from __future__ import annotations

from ..ir import InvalidIR, Node
from ..ir.maps import Formula, UNARY
from . import algebra


def adjoint(emitter, node, gradient, active):
    """Reuse pointwise rules without opening the local graph's names in global SSA.

    The forward tensors required for a derivative are explicit recomputations.
    These go through the normal emitter, including common subexpressions, work
    limits and the final live-value slice. Each local input occurrence receives
    a separate contribution, even if two point to the same outer operand.
    """
    formula = Formula.from_node(node)
    values = list(node.inputs)
    depends = list(active)
    nodes = []
    for i, step in enumerate(formula.steps):
        inputs = tuple(values[v] for v in step.sources)
        if i+1 == len(formula.steps):
            output = node.name
        else:
            output = emitter.op(step.op, *inputs)
        nodes.append(Node(output, step.op, inputs, emitter.type(output)))
        depends.append(any(depends[v] for v in step.sources))
        values.append(output)

    pending = [[] for _ in values]
    pending[-1].append(gradient)
    for i in reversed(range(len(nodes))):
        index = formula.arity+i
        if not depends[index]:
            continue
        if not pending[index]:
            raise InvalidIR("missing local map cotangent")
        incoming = emitter.total(pending[index])
        step = formula.steps[i]
        selected = tuple(depends[v] for v in step.sources)
        rule = algebra.unary if step.op in UNARY else algebra.binary
        contributions = rule(emitter, nodes[i], incoming, selected)
        for j, value in enumerate(step.sources):
            if selected[j]:
                term = emitter.reduce_to(contributions[j], emitter.shape(values[value]))
                pending[value].append(term)
    return {i: emitter.total(pending[i]) for i, live in enumerate(active) if live}
