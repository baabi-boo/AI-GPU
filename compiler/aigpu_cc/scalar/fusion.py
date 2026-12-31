# SPDX-License-Identifier: Apache-2.0
"""Discover same-domain FP32 regions backward from live consumers."""

from __future__ import annotations

from dataclasses import replace

from ..ir import DType, Graph, InvalidIR, Node
from ..ir.maps import Formula, OPERATIONS, Scalar
from ..passes import Optimized
from ..passes.optimize import _compare
from .policy import Policy


def _region(graph, root, eligible, index, limit):
    # A source operand can occur through multiple paths in the DAG.
    # Examine consumers before producers and include a producer only
    # after all its uses are internal. Inputs of a different shape stay
    # outside the region so that fusion never replicates computations.
    boundary = set(root.inputs)
    selected = {root.name}
    candidates = set(boundary)
    while candidates and len(selected) < limit.max_ops:
        name = max(candidates, key=index.__getitem__)
        candidates.remove(name)
        if name not in eligible:
            continue
        node = graph.values[name]
        uses = graph.uses[name]
        if node.type.shape != root.type.shape or len(uses) > 2*len(selected):
            continue
        if not all(user in selected for user in uses):
            continue
        front = boundary.difference((name,)).union(node.inputs)
        if len(front) > limit.max_inputs:
            continue
        boundary = front
        selected.add(name)
        candidates.update(node.inputs)
    if len(selected) < limit.min_ops or len(boundary) > limit.max_inputs:
        return None
    inputs = tuple(sorted(boundary, key=index.__getitem__))
    numbers = {name: i for i, name in enumerate(inputs)}
    code = []
    for name in sorted(selected, key=index.__getitem__):
        node = graph.values[name]
        code.append(Scalar(node.kind, tuple(numbers[x] for x in node.inputs)))
        numbers[name] = len(numbers)
    formula = Formula(len(inputs), tuple(code))
    fused = Node(root.name, "scalar_map", inputs, root.type, formula.attributes)
    return fused, selected-{root.name}


def fuse(graph, policy=Policy()):
    """Replace disjoint single-output regions, preserving public names and shared producers."""
    if type(graph) is not Graph or type(policy) is not Policy:
        raise InvalidIR("expected a TensorIR graph and scalar map policy")
    if not policy.fusion:
        return graph
    index = {name: i for i, name in enumerate(graph.values)}
    candidates = {
        n.name for n in graph.nodes
        if n.kind in OPERATIONS and n.type.dtype == DType.FP32
        and not n.attrs and all(graph.types[x].dtype == DType.FP32 for x in n.inputs)
    }
    eligible = candidates.difference(graph.outputs)
    rewritten = []
    removed = set()
    for node in reversed(graph.nodes):
        if node.name in removed:
            continue
        if node.name in candidates:
            match = _region(graph, node, eligible, index, policy)
            if match is not None:
                node, internal = match
                removed.update(internal)
        rewritten.append(node)
    nodes = tuple(reversed(rewritten))
    return graph if nodes == graph.nodes else replace(graph, nodes=nodes)


def optimize(previous, policy):
    """Append one checked rewrite to the RV64 graph optimization log."""
    if type(previous) is not Optimized:
        raise InvalidIR("expected an optimized program")
    current = fuse(previous.graph, policy)
    if current is previous.graph:
        return previous
    change = _compare(previous.graph, current, "fuse_scalar_maps", 1)
    return Optimized(current, previous.changes + (change,))
