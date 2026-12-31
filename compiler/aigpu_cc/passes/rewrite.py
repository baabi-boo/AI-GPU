# SPDX-License-Identifier: Apache-2.0
"""Local, order-preserving rewrites with explicit preservation of result names."""

from __future__ import annotations

from dataclasses import replace
from typing import Callable

from ..ir import Graph, InvalidIR, Layout, Node, TensorType, infer
from ..ir.codec import encode_json
from ..ir.graph import MAX_USES


def rebuild(node: Node, inputs: tuple[str, ...], types: dict[str, TensorType],
            *, kind: str | None = None, attrs=None) -> Node:
    op = node.kind if kind is None else kind
    output, normalized = infer(op, tuple(types[s] for s in inputs),
                               node.attrs if attrs is None else attrs)
    if output != node.type:
        raise InvalidIR(f"rewrite of {node.name} changes type from {node.type} to {output}")
    return Node(node.name, op, inputs, output, normalized)


class Rewriter:
    def __init__(self, graph: Graph):
        self.graph = graph
        self.types = dict(graph.types)
        self.emitted: dict[str, Node] = {}
        self.substitutions: dict[str, str] = {}
        self.returned = set(graph.outputs)

    def resolve(self, name: str) -> str:
        return self.substitutions.get(name, name)

    def alias(self, node: Node, source: str):
        source = self.resolve(source)
        if self.types[source] != node.type:
            raise InvalidIR(f"replacement changes the type of {node.name}")
        self.substitutions[node.name] = source
        if node.name in self.returned:
            self.emitted[node.name] = Node(node.name, "copy", (source,), node.type)

    def apply(self, visit: Callable[[Node], Node | str]) -> Graph:
        # The intermediate graph is verified before dead producers are removed.
        # Keep enough capacity for the original operands of every unvisited node.
        remaining = MAX_USES - sum(len(n.inputs) for n in self.graph.nodes)
        for original in self.graph.nodes:
            operands = tuple(self.resolve(source) for source in original.inputs)
            node = replace(original, inputs=operands)
            result = visit(node)
            if isinstance(result, str):
                cost = int(node.name in self.returned)
            else:
                cost = len(result.inputs)
            delta = cost - len(operands)
            if delta > remaining:
                self.emitted[node.name] = node
                continue
            remaining -= delta
            if isinstance(result, str):
                self.alias(node, result)
            else:
                if result.name != original.name or result.type != original.type:
                    raise InvalidIR(f"rewrite changed the identity of {node.name}")
                self.emitted[node.name] = result
        graph = replace(self.graph, nodes=tuple(self.emitted.values()))
        return graph.slice(graph.outputs, keep_inputs=True)


def eliminate_dead(graph: Graph) -> Graph:
    return graph.slice(graph.outputs, keep_inputs=True)


def common_subexpressions(graph: Graph) -> Graph:
    state = Rewriter(graph)
    seen = {}

    def visit(node):
        if node.kind == "copy":
            return node.inputs[0]
        # Structural equality of Python floats conflates signed zeros.
        key = (node.kind, node.inputs, node.type, encode_json(node.attrs))
        if key in seen:
            return seen[key]
        seen[key] = node.name
        return node

    return state.apply(visit)


def _identity(node: Node, source: TensorType) -> bool:
    if node.type != source:
        return False
    if node.kind in ("copy", "reshape", "squeeze", "cast", "relayout", "broadcast", "pad",
                     "repeat", "concat"):
        return True
    attrs = node.options
    if node.kind == "transpose":
        return attrs["axes"] == tuple(range(source.rank))
    if node.kind == "reverse":
        return all(source.shape[i] == 1 for i in attrs["axes"])
    if node.kind == "slice":
        return all(index == 0 for index in attrs["starts"])
    return False


def _merge_slices(state: Rewriter, node: Node, previous: Node) -> Node:
    source = state.types[previous.inputs[0]]
    first, second = previous.options, node.options
    starts = []
    ends = []
    steps = []
    for i, size in enumerate(node.type.shape):
        offset = first["starts"][i] + first["steps"][i] * second["starts"][i]
        step = first["steps"][i] * second["steps"][i] if size > 1 else 1
        end = offset + (size - 1) * step + 1
        if end > source.shape[i]:
            raise InvalidIR("composed slice exceeds input")
        starts.append(offset)
        ends.append(end)
        steps.append(step)
    return rebuild(node, previous.inputs, state.types,
                   attrs={"starts": starts, "ends": ends, "steps": steps})


def _simplify_unary(state: Rewriter, node: Node) -> Node | str:
    source = node.inputs[0]
    if _identity(node, state.types[source]):
        return source
    producer = state.emitted.get(source)
    if producer is None:
        return node
    if node.kind == "transpose" and producer.kind == "transpose":
        first = producer.options["axes"]
        order = tuple(first[i] for i in node.options["axes"])
        node = rebuild(node, producer.inputs, state.types, attrs={"axes": order})
    elif node.kind == "reverse" and producer.kind == "reverse":
        remaining = set(node.options["axes"]) ^ set(producer.options["axes"])
        if not remaining:
            return producer.inputs[0]
        node = rebuild(node, producer.inputs, state.types, attrs={"axes": sorted(remaining)})
    elif node.kind == "slice" and producer.kind == "slice":
        node = _merge_slices(state, node, producer)
    elif node.kind == producer.kind and node.kind in ("broadcast", "relayout"):
        node = rebuild(node, producer.inputs, state.types)
    elif (node.kind in ("reshape", "squeeze", "unsqueeze")
          and producer.kind in ("reshape", "squeeze", "unsqueeze")):
        node = rebuild(node, producer.inputs, state.types, kind="reshape", attrs={"shape": node.type.shape})
    return node.inputs[0] if _identity(node, state.types[node.inputs[0]]) else node


def canonicalize(graph: Graph) -> Graph:
    state = Rewriter(graph)

    def visit(node):
        if len(node.inputs) == 1:
            return _simplify_unary(state, node)
        if node.kind == "concat":
            operands = []
            for value in node.inputs:
                producer = state.emitted.get(value)
                if (producer and producer.kind == "concat"
                        and value not in state.returned
                        and graph.uses[value] == (node.name,)
                        and producer.options["axis"] == node.options["axis"]):
                    operands.extend(producer.inputs)
                else:
                    operands.append(value)
                if len(operands) > 1024:
                    return node
            if tuple(operands) != node.inputs:
                return rebuild(node, tuple(operands), state.types)
        return node

    return state.apply(visit)


def fold_transposes(graph: Graph) -> Graph:
    """Absorb input matrix-axis swaps into signed or unsigned integer matmul."""
    state = Rewriter(graph)

    def visit(node):
        if node.kind != "matmul" or not node.type.dtype.integral:
            return node
        opts = node.options
        operands = list(node.inputs)
        for i, key in enumerate(("transpose_a", "transpose_b")):
            prev = state.emitted.get(operands[i])
            if prev is None or prev.kind != "transpose":
                continue
            order = list(range(prev.type.rank))
            order[-2:] = order[-2:][::-1]
            if prev.options["axes"] == tuple(order):
                opts[key] = not opts[key]
                operands[i] = prev.inputs[0]
        return rebuild(node, tuple(operands), state.types, attrs=opts)

    return state.apply(visit)


def fuse_epilogues(graph: Graph) -> Graph:
    """Fuse one-use matmul/bias/activation chains without crossing a rounding step."""
    state = Rewriter(graph)

    def visit(node):
        if node.kind not in ("add", "relu", "silu", "gelu"):
            return node
        # Preserve operand order on floating adds, including NaN selection.
        candidates = (0, 1) if node.kind == "add" and node.type.dtype.integral else (0,)
        for index in candidates:
            previous = state.emitted.get(node.inputs[index])
            if previous is None or previous.kind != "matmul":
                continue
            if previous.name in state.returned or len(graph.uses[previous.name]) != 1:
                continue
            if previous.type != node.type:
                continue
            opts = previous.options
            if opts["activation"] != "none":
                continue
            operands = previous.inputs
            if node.kind == "add":
                if len(operands) != 2:
                    continue
                operands += (node.inputs[1 - index],)
            else:
                opts["activation"] = node.kind
            return rebuild(node, operands, state.types, kind="matmul", attrs=opts)
        return node

    return state.apply(visit)
