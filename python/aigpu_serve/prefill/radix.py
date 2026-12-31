# SPDX-License-Identifier: Apache-2.0
"""Static compressed radix index over trusted prefix tickets."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType

from ..errors import Conflict, check, state
from .ticket import Ticket


@dataclass(slots=True)
class _Edge:
    segment: tuple[int, ...]
    value: Ticket | None
    children: dict = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _Vertex:
    segment: tuple[int, ...]
    value: Ticket | None
    children: MappingProxyType


@dataclass(frozen=True, slots=True)
class Shape:
    domains: int
    vertices: int
    entries: int
    positions: int
    depth: int


class Builder:
    """Insert in any order. Split edges only at a branch or a new terminal."""

    def __init__(self):
        self._roots = {}
        self._count = 0

    def add(self, ids, ticket):
        state(ticket.tokens == len(ids) and ids, "index ticket length mismatch")
        children = self._roots.setdefault(ticket.namespace, {})
        start = 0
        while True:
            first = ids[start]
            edge = children.get(first)
            if edge is None:
                children[first] = _Edge(ids[start:], ticket)
                break

            # The first token is already known from the edge label.
            common = 1
            stop = min(len(edge.segment), len(ids) - start)
            while common < stop and edge.segment[common] == ids[start + common]:
                common += 1
            if common < len(edge.segment):
                middle = _Edge(edge.segment[:common], None)
                edge.segment = edge.segment[common:]
                middle.children[edge.segment[0]] = edge
                children[first] = middle
                edge = middle

            start += common
            if start == len(ids):
                check(edge.value is None, "ambiguous prefix in the same scope", Conflict)
                edge.value = ticket
                break
            children = edge.children
        self._count += 1

    def freeze(self):
        """Flatten the tree without recursing on a chain of nested prompts."""
        pending = []
        linear = []

        def number(edges, length, level):
            indices = {}
            for label, edge in edges.items():
                state(edge.segment and edge.segment[0] == label, "bad prefix edge")
                index = len(linear)
                indices[label] = index
                linear.append(None)
                pending.append((index, edge, length + len(edge.segment), level))
            return MappingProxyType(indices)

        roots = {scope: number(edges, 0, 1) for scope, edges in self._roots.items()}
        positions = terminals = depth = 0
        while pending:
            index, edge, length, level = pending.pop()
            if edge.value is not None:
                state(edge.value.tokens == length, "incorrect prefix depth")
                terminals += 1
            else:
                state(len(edge.children) >= 2, "uncompressed prefix edge")
            positions += len(edge.segment)
            depth = max(depth, level)
            children = number(edge.children, length, level + 1)
            linear[index] = _Vertex(edge.segment, edge.value, children)
        state(terminals == self._count and len(linear) <= 2 * terminals, "bad prefix index size")
        shape = Shape(len(roots), len(linear), terminals, positions, depth)
        return Index(MappingProxyType(roots), tuple(linear), shape)


@dataclass(frozen=True, slots=True, eq=False)
class Index:
    roots: MappingProxyType
    vertices: tuple[_Vertex, ...]
    shape: Shape

    def longest(self, scope, ids, stop):
        """Find the deepest complete match ending no later than stop."""
        table = self.roots.get(scope)
        value = None
        cursor = 0
        while table and cursor < stop:
            index = table.get(ids[cursor])
            if index is None:
                break
            edge = self.vertices[index]
            end = cursor + len(edge.segment)
            if end > stop:
                break
            if ids[cursor:end] != edge.segment:
                break
            if edge.value is not None:
                value = edge.value
            table = edge.children
            cursor = end
        return value

    def tickets(self):
        for edge in self.vertices:
            if edge.value is not None:
                yield edge.value

    def lineage(self):
        """Yield each ticket and its nearest shorter ticket in stable preorder."""
        for scope, roots in sorted(self.roots.items()):
            stack = [(roots[first], None) for first in sorted(roots, reverse=True)]
            while stack:
                index, parent = stack.pop()
                edge = self.vertices[index]
                if edge.value is not None:
                    state(edge.value.namespace == scope, "prefix domain changed along a path")
                    yield edge.value, parent
                    parent = edge.value
                for label in sorted(edge.children, reverse=True):
                    stack.append((edge.children[label], parent))
