# SPDX-License-Identifier: Apache-2.0
"""Budgeted Thompson construction and demand-driven byte determinization."""

from __future__ import annotations

from dataclasses import dataclass, fields

from ..errors import ResourceLimit, check, integer, state
from . import expressions as ex


@dataclass(frozen=True, slots=True)
class CompileLimits:
    """Hard bounds on expanded graphs and prefix/intersection work."""

    expression_depth: int = 96
    nfa_states: int = 16384
    nfa_arcs: int = 65536
    byte_states: int = 8192
    byte_arcs: int = 262144
    subset_items: int = 262144
    token_states: int = 4096
    token_arcs: int = 262144
    vocab: int = 262144
    vocab_bytes: int = 8 << 20
    viability_items: int = 262144
    work: int = 8 << 20

    def __post_init__(self):
        maxima = dict(expression_depth=192, token_states=65536, token_arcs=1 << 20)
        for item in fields(self):
            value = integer(getattr(self, item.name), item.name, 1, maxima.get(item.name, 1 << 30))
            object.__setattr__(self, item.name, value)


class Budget:
    def __init__(self, limits):
        check(isinstance(limits, CompileLimits), "expected grammar compilation limits")
        self.limits = limits
        self.used = 0

    def consume(self, count=1):
        self.used += count
        if self.used > self.limits.work:
            raise ResourceLimit("grammar compilation work limit exceeded")


class Nfa:
    def __init__(self, expression, budget):
        self.budget = budget
        self.empty = []
        self.edges = []
        self.arcs = 0
        self.start = self._node()
        self.end = self._node()
        self._connect(ex._expression(expression), self.start, self.end, 0)

    def _node(self):
        index = len(self.empty)
        check(index < self.budget.limits.nfa_states, "grammar NFA state limit", ResourceLimit)
        self.empty.append([])
        self.edges.append([])
        return index

    def _arc(self, src, dst, interval=None):
        self.arcs += 1
        check(self.arcs <= self.budget.limits.nfa_arcs, "grammar NFA edge limit", ResourceLimit)
        if interval is None:
            self.empty[src].append(dst)
        else:
            self.edges[src].append((*interval, dst))

    def _path(self, first, last, intervals):
        if not intervals:
            self._arc(first, last)
            return
        src = first
        for index, interval in enumerate(intervals, 1):
            dst = last if index == len(intervals) else self._node()
            self._arc(src, dst, interval)
            src = dst

    def _connect(self, expr, first, last, depth):
        self.budget.consume()
        check(depth < self.budget.limits.expression_depth, "grammar nesting limit", ResourceLimit)
        if isinstance(expr, ex.Literal):
            check(len(expr.data) <= self.budget.limits.nfa_arcs - self.arcs,
                  "literal exceeds grammar edge limit", ResourceLimit)
            self._path(first, last, tuple((byte, byte) for byte in expr.data))
        elif isinstance(expr, ex.Scalar):
            for path in ex.utf8_paths(expr):
                self._path(first, last, path)
        elif isinstance(expr, ex.Sequence):
            src = first
            for index, part in enumerate(expr.parts, 1):
                dst = last if index == len(expr.parts) else self._node()
                self._connect(part, src, dst, depth + 1)
                src = dst
        elif isinstance(expr, ex.Alternative):
            for part in expr.parts:
                self._connect(part, first, last, depth + 1)
        elif isinstance(expr, ex.Repeat):
            self._repeat(expr, first, last, depth)
        else:
            raise TypeError("unsupported grammar expression")

    def _repeat(self, expr, first, last, depth):
        # Keep loopback edges private to this branch. A shared entry
        # or exit may also be the boundary of an unrelated alternative.
        cursor = first
        for _ in range(expr.minimum):
            dst = self._node()
            self._connect(expr.part, cursor, dst, depth + 1)
            cursor = dst
        if expr.maximum is None:
            entry = self._node()
            back = self._node()
            self._arc(cursor, entry)
            self._connect(expr.part, entry, back, depth + 1)
            self._arc(back, entry)
            self._arc(entry, last)
        else:
            for _ in range(expr.minimum, expr.maximum):
                self._arc(cursor, last)
                dst = self._node()
                self._connect(expr.part, cursor, dst, depth + 1)
                cursor = dst
            self._arc(cursor, last)

    def closure(self, nodes):
        pending = list(nodes)
        while pending:
            src = pending.pop()
            self.budget.consume(1 + len(self.empty[src]))
            for dst in self.empty[src]:
                if dst not in nodes:
                    nodes.add(dst)
                    pending.append(dst)
        return frozenset(nodes)


class ByteMachine:
    """Intern reachable NFA subsets only as vocabulary traversal needs them."""

    def __init__(self, expression, budget):
        self.nfa = Nfa(expression, budget)
        self.budget = budget
        self.index = {}
        self.subsets = []
        self.alphabets = []
        self.rows = []
        self.items = self.arcs = 0
        self.start = self._intern({self.nfa.start})

    def _intern(self, nodes):
        subset = self.nfa.closure(nodes)
        if subset in self.index:
            return self.index[subset]
        i = len(self.rows)
        check(i < self.budget.limits.byte_states, "grammar byte state limit", ResourceLimit)
        self.items += len(subset)
        check(self.items <= self.budget.limits.subset_items, "grammar subset limit", ResourceLimit)
        self.index[subset] = i
        self.subsets.append(subset)
        alphabet = 0
        for src in subset:
            edges = self.nfa.edges[src]
            self.budget.consume(1 + len(edges))
            for low, high, _ in edges:
                alphabet |= (1 << (high + 1)) - (1 << low)
        self.alphabets.append(alphabet)
        self.rows.append({})
        return i

    def first_byte(self, node, minimum):
        """First possible outgoing label at or above the requested byte."""
        mask = self.alphabets[node] >> minimum
        return minimum + (mask & -mask).bit_length() - 1 if mask else None

    def step(self, node, byte):
        state(0 <= byte < 256, "invalid grammar byte")
        row = self.rows[node]
        if byte in row:
            return row[byte]
        self.arcs += 1
        check(self.arcs <= self.budget.limits.byte_arcs, "grammar byte edge limit", ResourceLimit)
        destinations = set()
        for src in self.subsets[node]:
            edges = self.nfa.edges[src]
            self.budget.consume(1 + len(edges))
            for low, high, target in edges:
                if low <= byte <= high:
                    destinations.add(target)
        value = self._intern(destinations) if destinations else None
        row[byte] = value
        return value

    def accepting(self, node):
        return self.nfa.end in self.subsets[node]
