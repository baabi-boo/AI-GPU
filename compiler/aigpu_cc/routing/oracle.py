# SPDX-License-Identifier: Apache-2.0
"""Independent slot-by-slot interpreter for checking packed route selection."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..adapters.lower import graph_work
from ..ir import Constant, Graph, Input, InvalidIR, Tensor
from ..ir.types import integer
from ..reference import evaluate, evaluate_node
from .layout import BASE
from .packing import _merged
from .request import Request


@dataclass(frozen=True, slots=True)
class Budget:
    """Charge every separate site evaluation including unselected rows in that slot."""

    max_evaluations: int = 4096
    max_work: int = 1_000_000_000

    def __post_init__(self):
        integer(self.max_evaluations, "oracle site evaluations", 1, 1 << 20)
        integer(self.max_work, "oracle work", 1, (1 << 63)-1)


def _cut(graph, site):
    """Stop the original adapter graph at this projection's activation and bias inputs.

    These boundaries may be intermediate tensors from earlier routed
    layers. Substituting them prevents other projections from taking
    the current slot's weights in the independent calculation.
    """
    boundary = {site.inputs[0], *site.inputs[2:]}
    seen = set()
    nodes = []
    constants = []
    inputs = []
    stack = [(site.name, False)]
    while stack:
        key, emit = stack.pop()
        value = graph.values[key]
        if emit:
            nodes.append(value)
            continue
        if key in seen:
            continue
        seen.add(key)
        if key in boundary or type(value) is Input:
            inputs.append(Input(key, value.type))
        elif type(value) is Constant:
            constants.append(value)
        else:
            stack.append((key, True))
            stack.extend((i, False) for i in reversed(value.inputs))
    return Graph("selected_projection", tuple(inputs), tuple(constants), tuple(nodes), (site.name,))


@dataclass(frozen=True, slots=True)
class Cost:
    evaluations: int
    work: int

    def describe(self):
        return {"evaluations": self.evaluations, "work": self.work}


def estimate(request, *, budget=Budget()):
    if type(request) is not Request or type(budget) is not Budget:
        raise InvalidIR("expected a checked routed request and interpreter budget")
    model = request.model
    plan = model.plan
    base = plan.original
    limits = plan.policy.limits
    projected = plan.site_table
    controls = plan.site_control
    evaluations = sum(len(request.counts[controls[k].name]) for k in controls)
    if evaluations > budget.max_evaluations:
        raise InvalidIR("oracle exceeds projection evaluation limit")
    work = 0
    for bank in model.banks.values():
        graph = _merged(bank, plan.tables)
        if graph is not None:
            work += graph_work(graph)
    live = base.reachable()
    for node in base.nodes:
        if node.name not in live:
            continue
        inputs = tuple(base.types[name] for name in node.inputs)
        single = limits.check_node(node, inputs)
        if node.name in projected:
            control = controls[node.name]
            for name in request.counts[control.name]:
                if name == BASE or projected[node.name].materialized:
                    work += single
                else:
                    graph = _cut(model.banks[name].plan.inference, node)
                    limits.check(graph)
                    work += graph_work(graph)
                work += node.type.numel+control.type.numel
        else:
            work += single
        if work > budget.max_work:
            raise InvalidIR("uncached adapter oracle exceeds work limit")
    return Cost(evaluations, work)


def _weights(model):
    """Recreate the updated filters from the original banks, independent of table packing."""
    tensors = {}
    for name, bank in model.banks.items():
        graph = _merged(bank, model.plan.tables)
        if graph is None:
            continue
        args = {p.name: bank.values[p.name] for p in graph.inputs}
        result = evaluate(graph, args, limits=model.plan.policy.limits)
        tensors[name] = {p.geometry.weight: result[p.merged] for p in bank.plan.layers if p.merged in result}
    return tensors


def _apply(request, node, table, control, slots, values, tensors):
    model = request.model
    limits = model.plan.policy.limits
    indices = request.routes[control.input].array()
    shape = (*indices.shape, *((1,)*(node.type.rank-indices.ndim)))
    result = np.empty(node.type.shape, dtype=np.float32)
    for name in request.counts[control.name]:
        if name == BASE or table.materialized:
            w = table.geometry.weight
            weight = values[w] if name == BASE else tensors[name][w]
            args = tuple(weight if k == w else values[k] for k in node.inputs)
            y = evaluate_node(node, args, limits=limits)
        else:
            bank = model.banks[name]
            fragment = _cut(bank.plan.inference, node)
            args = {p.name: bank.values[p.name] if p.name in bank.values else values[p.name]
                    for p in fragment.inputs}
            y = evaluate(fragment, args, limits=limits)[node.name]
        chosen = (indices == slots[name]).reshape(shape)
        np.copyto(result, y.array(), where=chosen)
    return Tensor.from_array(result, node.type)


def oracle(request, *, budget=Budget()):
    """Evaluate each requested original projection at full batch size, then select its rows."""
    estimate(request, budget=budget)
    model = request.model
    plan = model.plan
    graph = plan.original.slice(plan.original.outputs, keep_inputs=True)
    tables = plan.site_table
    controls = plan.site_control
    slots = {key: i for i, key in enumerate(plan.labels)}
    results = set(graph.outputs)
    remaining = {k: len(v) for k, v in graph.uses.items()}
    values = graph.bindings(request.arguments)
    weights = _weights(model)
    for node in graph.nodes:
        key = node.name
        if key in controls:
            value = _apply(request, node, tables[key], controls[key], slots, values, weights)
        else:
            args = tuple(values[name] for name in node.inputs)
            value = evaluate_node(node, args, limits=plan.policy.limits)
        values[key] = value
        for name in node.inputs:
            remaining[name] -= 1
            if not remaining[name] and name not in results:
                del values[name]
    return {key: values[key] for key in graph.outputs}
