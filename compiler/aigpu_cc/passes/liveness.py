# SPDX-License-Identifier: Apache-2.0
"""Byte-preserving views and last-use analysis over a serial SSA schedule."""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..ir import Graph, InvalidIR, Layout, Node, TensorType
from ..ir.types import MAX_ADDRESS, integer


@dataclass(frozen=True, slots=True)
class StoragePolicy:
    alignment: int = 64
    max_bytes: int = MAX_ADDRESS
    alias_views: bool = True
    reuse_inputs: bool = True

    def __post_init__(self):
        integer(self.alignment, "storage alignment", 4, 1 << 20)
        if self.alignment & (self.alignment - 1):
            raise InvalidIR("storage alignment must be a power of two")
        integer(self.max_bytes, "storage budget", 1, MAX_ADDRESS)
        if type(self.alias_views) is not bool or type(self.reuse_inputs) is not bool:
            raise InvalidIR("expected boolean storage options")

    def round_up(self, size: int) -> int:
        return (size + self.alignment - 1) & -self.alignment


@dataclass(frozen=True, slots=True)
class Lifetime:
    name: str
    root: str
    displacement: int
    size: int
    start: int
    end: int

    @property
    def owns_storage(self) -> bool:
        return self.root == self.name


def _same_strides(shape: tuple[int, ...], source, target) -> bool:
    return all(d == 1 or a == b for d, a, b in zip(shape, source, target, strict=True))


def _contiguous(spec: TensorType) -> bool:
    return spec.layout == Layout.ROW or spec.shape[-1] == 1 or spec.shape[-2] == 1


def view_displacement(node: Node, source: TensorType) -> int | None:
    """Return the byte offset when the operation can be implemented by a pointer."""
    if len(node.inputs) != 1 or source.dtype != node.type.dtype:
        return None
    result = node.type
    if node.kind in ("copy", "cast"):
        return 0 if result == source else None
    if node.kind in ("reshape", "squeeze", "unsqueeze"):
        return 0 if _contiguous(source) else None
    if node.kind == "relayout":
        if _same_strides(result.shape, source.strides, result.strides):
            return 0
        return None
    if node.kind == "transpose":
        before = source.strides
        strides = tuple(before[i] for i in node.options["axes"])
        return 0 if _same_strides(result.shape, strides, result.strides) else None
    if node.kind == "broadcast":
        strides = source.broadcast_strides(result.shape)
        return 0 if _same_strides(result.shape, strides, result.strides) else None
    if node.kind == "slice":
        opts = node.options
        strides = tuple(a * b for a, b in zip(source.strides, opts["steps"]))
        if _same_strides(result.shape, strides, result.strides):
            return source.byte_offset(opts["starts"])
    return None


def lifetimes(graph: Graph, policy: StoragePolicy = StoragePolicy()) -> tuple[Lifetime, ...]:
    """Step zero packs arguments, step N+1 copies results out. Ends are inclusive."""
    finish = len(graph.nodes) + 1
    last = {name: 0 for name in graph.values}
    for step, node in enumerate(graph.nodes, start=1):
        last[node.name] = step
        for name in node.inputs:
            last[name] = step
    for output in graph.outputs:
        last[output] = finish
    table = {}
    for value in (*graph.inputs, *graph.constants):
        end = last[value.name] if policy.reuse_inputs else finish
        table[value.name] = Lifetime(value.name, value.name, 0, value.type.nbytes, 0, end)
    for step, node in enumerate(graph.nodes, start=1):
        root = node.name
        displacement = 0
        if policy.alias_views and len(node.inputs) == 1:
            source = node.inputs[0]
            delta = view_displacement(node, graph.types[source])
            if delta is not None and delta % policy.alignment == 0:
                parent = table[source]
                if delta + node.type.nbytes > parent.size:
                    raise InvalidIR(f"{node.name}: view passes end of parent")
                root = parent.root
                displacement = parent.displacement + delta
                origin = table[root]
                table[root] = replace(origin, end=max(origin.end, last[node.name]))
        table[node.name] = Lifetime(node.name, root, displacement, node.type.nbytes,
                                    step, last[node.name])
    return tuple(table.values())


@dataclass(frozen=True, slots=True)
class Pressure:
    start: int
    live: int
    aligned: int


def pressure(graph: Graph, policy: StoragePolicy = StoragePolicy()) -> tuple[Pressure, ...]:
    """Compute active logical bytes and padded storage at each program point."""
    deltas = [[0, 0] for _ in range(len(graph.nodes) + 3)]
    for life in lifetimes(graph, policy):
        if not life.owns_storage:
            continue
        capacity = policy.round_up(life.size)
        deltas[life.start][0] += life.size
        deltas[life.start][1] += capacity
        deltas[life.end + 1][0] -= life.size
        deltas[life.end + 1][1] -= capacity
    result = []
    live = aligned = 0
    for step, (size_delta, padded_delta) in enumerate(deltas[:-1]):
        live += size_delta
        aligned += padded_delta
        result.append(Pressure(step, live, aligned))
    return tuple(result)
