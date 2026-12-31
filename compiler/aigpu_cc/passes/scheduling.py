# SPDX-License-Identifier: Apache-2.0
"""Dependency scheduling with measured interval placement for each candidate."""

from __future__ import annotations

from dataclasses import dataclass, replace
import heapq

from ..ir import Graph, InvalidIR, Node
from .liveness import StoragePolicy, view_displacement
from .memory import CapacityError, MemoryPlan, plan_memory


@dataclass(frozen=True, slots=True)
class ScheduleTrial:
    strategy: str
    arena: int | None
    peak: int | None
    failure: str | None


@dataclass(frozen=True, slots=True)
class Scheduled:
    plan: MemoryPlan
    strategy: str
    trials: tuple[ScheduleTrial, ...]


def depth_first(graph: Graph) -> Graph:
    """Finish each result branch before touching its independent siblings."""
    visited = set()
    order = []
    roots = (*graph.outputs, *(n.name for n in graph.nodes))
    for result in roots:
        stack = [(result, False)]
        while stack:
            name, finish = stack.pop()
            value = graph.values[name]
            if name in visited or not isinstance(value, Node):
                continue
            if finish:
                order.append(value)
                visited.add(name)
            else:
                stack.append((name, True))
                stack.extend((x, False) for x in reversed(value.inputs) if x not in visited)
    return replace(graph, nodes=tuple(order))


def _distance(graph: Graph) -> dict[str, int]:
    weights = {}
    for node in reversed(graph.nodes):
        weights[node.name] = 1 + max((weights[n] for n in graph.uses[node.name]), default=0)
    return weights


def greedy(graph: Graph, policy: StoragePolicy) -> Graph:
    """Favor readers that can release entire input ranges on this step."""
    index = {node.name: i for i, node in enumerate(graph.nodes)}
    weights = _distance(graph)
    remaining = {name: set(users) for name, users in graph.uses.items()}
    operands = {node.name: tuple(dict.fromkeys(node.inputs)) for node in graph.nodes}
    needed = {name: sum(s in index for s in inputs) for name, inputs in operands.items()}
    pinned = set(graph.outputs)
    if not policy.reuse_inputs:
        pinned.update(v.name for v in (*graph.inputs, *graph.constants))
    extent = {name: policy.round_up(t.nbytes) for name, t in graph.types.items()}
    for node in graph.nodes:
        if policy.alias_views and len(node.inputs) == 1:
            source = node.inputs[0]
            delta = view_displacement(node, graph.types[source])
            if delta is not None and delta % policy.alignment == 0:
                # Alias lifetimes are decided after ordering. Defer any credit for the root.
                extent[node.name] = 0
                pinned.add(source)

    releases = dict.fromkeys(index, 0)
    queue = []

    def enqueue(name):
        net_bytes = extent[name] - releases[name]
        heapq.heappush(queue, (net_bytes, -weights[name], index[name]))

    def final_reader(source):
        users = remaining[source]
        if len(users) == 1 and source not in pinned:
            consumer = next(iter(users))
            releases[consumer] += extent[source]
            if needed[consumer] == 0:
                enqueue(consumer)

    for name in remaining:
        final_reader(name)
    for name, count in needed.items():
        if count == 0:
            enqueue(name)
    result = []
    while queue:
        net, _, i = heapq.heappop(queue)
        node = graph.nodes[i]
        name = node.name
        if needed[name] != 0 or net != extent[name] - releases[name]:
            continue
        needed[name] = -1
        result.append(node)
        for source in operands[name]:
            remaining[source].remove(name)
            final_reader(source)
        for consumer in remaining[name]:
            needed[consumer] -= 1
            if needed[consumer] == 0:
                enqueue(consumer)
    if len(result) != len(graph.nodes):
        raise InvalidIR("scheduler failed to visit all definitions")
    return replace(graph, nodes=tuple(result))


def schedule(graph: Graph, policy: StoragePolicy = StoragePolicy(), *,
             strategies: tuple[str, ...] = ("source", "depth_first", "greedy")) -> Scheduled:
    if not isinstance(strategies, tuple) or not strategies or len(set(strategies)) != len(strategies):
        raise InvalidIR("expected unique schedule strategies")
    plans = []
    trials = []
    for name in strategies:
        if name == "source":
            ordered = graph
        elif name == "depth_first":
            ordered = depth_first(graph)
        elif name == "greedy":
            ordered = greedy(graph, policy)
        else:
            raise InvalidIR(f"unknown schedule {name!r}")
        try:
            plan = plan_memory(ordered, policy)
        except CapacityError as exc:
            trials.append(ScheduleTrial(name, None, None, str(exc)))
        else:
            trials.append(ScheduleTrial(name, plan.nbytes, plan.live_peak, None))
            plans.append((plan.nbytes, plan.live_peak, len(trials), name, plan))
    if not plans:
        failures = ", ".join(f"{t.strategy}: {t.failure}" for t in trials)
        raise CapacityError(f"no schedule met the storage budget ({failures})")
    _, _, _, winner, best = min(plans)
    return Scheduled(best, winner, tuple(trials))
