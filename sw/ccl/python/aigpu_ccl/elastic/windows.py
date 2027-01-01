# SPDX-License-Identifier: Apache-2.0
"""Minimum-round byte transfers under independent per-rank send and receive limits."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from ..request import Request


@dataclass(slots=True)
class _Arc:
    vertex: int
    reverse: int
    capacity: int


class _Circulation:
    """Integer feasibility for the fractional edges of a matrix split."""

    def __init__(self, count):
        self.start = count
        self.finish = count + 1
        self.graph = [[] for _ in range(count + 2)]
        self.excess = [0] * count

    def _edge(self, start, end, capacity):
        forward = _Arc(end, len(self.graph[end]), capacity)
        reverse = _Arc(start, len(self.graph[start]), 0)
        self.graph[start].append(forward)
        self.graph[end].append(reverse)
        return forward

    def bound(self, start, end, minimum, maximum):
        # Account for compulsory flow immediately. The residual graph
        # then only needs to restore conservation at the affected nodes.
        self.excess[start] -= minimum
        self.excess[end] += minimum
        if maximum != minimum:
            return self._edge(start, end, maximum - minimum)
        return None

    def _levels(self):
        levels = [-1] * len(self.graph)
        levels[self.start] = 0
        todo = deque((self.start,))
        while todo:
            node = todo.popleft()
            for edge in self.graph[node]:
                if edge.capacity and levels[edge.vertex] < 0:
                    levels[edge.vertex] = levels[node] + 1
                    todo.append(edge.vertex)
        return levels

    def _push(self, node, amount, levels, cursor):
        if node == self.finish:
            return amount
        while cursor[node] < len(self.graph[node]):
            edge = self.graph[node][cursor[node]]
            if edge.capacity and levels[edge.vertex] == levels[node] + 1:
                sent = self._push(edge.vertex, min(amount, edge.capacity), levels, cursor)
                if sent:
                    edge.capacity -= sent
                    self.graph[edge.vertex][edge.reverse].capacity += sent
                    return sent
            cursor[node] += 1
        return 0

    def solve(self):
        pending = 0
        for index, value in enumerate(self.excess):
            if value > 0:
                self._edge(self.start, index, value)
                pending += value
            elif value < 0:
                self._edge(index, self.finish, -value)
        while pending:
            levels = self._levels()
            if levels[self.finish] == -1:
                raise RuntimeError("cannot round a feasible transfer matrix")
            cursor = [0] * len(levels)
            while pending:
                progress = self._push(self.start, pending, levels, cursor)
                if not progress:
                    break
                pending -= progress


def _interval(numerator, denominator):
    minimum, extra = divmod(numerator, denominator)
    return minimum, minimum + bool(extra)


def _split(matrix, part, total):
    """Round a fractional transfer while preserving both sets of marginal bounds.

    Senders and receivers are two disjoint sets of vertices even on
    the same worker. The fractional solution itself satisfies every
    edge bound. Integral capacities give an integer circulation.
    """
    size = len(matrix)
    source = 2 * size
    sink = source + 1
    network = _Circulation(sink + 1)
    network.bound(sink, source, 0, size * size)
    base = [[0] * size for _ in range(size)]
    inbound = [0] * size
    rounding = []
    for i, row in enumerate(matrix):
        outbound = 0
        for j, value in enumerate(row):
            quotient, remainder = divmod(value * part, total)
            base[i][j] = quotient
            if remainder:
                outbound += remainder
                inbound[j] += remainder
                rounding.append((i, j, network.bound(i, size + j, 0, 1)))
        network.bound(source, i, *_interval(outbound, total))
    for j, amount in enumerate(inbound):
        network.bound(size + j, sink, *_interval(amount, total))
    network.solve()
    for i, j, edge in rounding:
        base[i][j] += 1 - edge.capacity
    first = tuple(tuple(row) for row in base)
    second = tuple(tuple(value - low for value, low in zip(row, lower))
                   for row, lower in zip(matrix, first))
    return first, second


def _partition(matrix, rounds):
    if rounds == 1:
        yield matrix
    else:
        left = rounds // 2
        first, second = _split(matrix, left, rounds)
        yield from _partition(first, left)
        yield from _partition(second, rounds - left)


def _bound(matrix):
    send = max(map(sum, matrix))
    receive = max(map(sum, zip(*matrix)))
    return max(send, receive)


@dataclass(frozen=True, slots=True)
class Segment:
    """A contiguous byte range of the field intersections of one ordered worker pair."""

    sender: int
    receiver: int
    start: int
    size: int
    packed: int
    received: int

    @property
    def stop(self):
        return self.start + self.size


@dataclass(frozen=True, slots=True)
class Window:
    """One all-to-all call. No local worker-to-self contributions are encoded."""

    counts: tuple[tuple[int, ...], ...]
    sends: tuple[tuple[Segment, ...], ...]
    receives: tuple[tuple[Segment, ...], ...]
    input_bytes: tuple[int, ...]
    output_bytes: tuple[int, ...]

    def request(self):
        return Request("all_to_all", np.int8, (0,), lengths=self.counts)


def _window(matrix, offsets, width):
    size = len(matrix)
    sends = [[] for _ in range(size)]
    receives = [[] for _ in range(size)]
    packed = [0] * size
    received = [0] * size
    for i, row in enumerate(matrix):
        for j, length in enumerate(row):
            if not length:
                continue
            if length < 0 or i == j:
                raise RuntimeError("unexpected transfer between workers")
            segment = Segment(i, j, offsets[i][j], length, packed[i], received[j])
            sends[i].append(segment)
            receives[j].append(segment)
            offsets[i][j] += length
            packed[i] += length
            received[j] += length
    if max(packed) > width or max(received) > width or not any(packed):
        raise RuntimeError("invalid transfer window")
    return Window(matrix, tuple(map(tuple, sends)), tuple(map(tuple, receives)),
                  tuple(packed), tuple(received))


def plan(matrix, limits):
    """Schedule exactly the lower bound given by the busiest rank and direction."""
    size = len(matrix)
    rounds = (_bound(matrix) + limits.window - 1) // limits.window
    if rounds > limits.rounds:
        raise ValueError("handoff requires too many transport rounds")
    if size * size * rounds > limits.cells:
        raise ValueError("window matrix budget exceeded")
    if not rounds:
        return ()
    offsets = [[0] * size for _ in range(size)]
    result = tuple(_window(part, offsets, limits.window) for part in _partition(matrix, rounds))
    if tuple(map(tuple, offsets)) != matrix:
        raise RuntimeError("window schedule did not cover all peer streams")
    return result
