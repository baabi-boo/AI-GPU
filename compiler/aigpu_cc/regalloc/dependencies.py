# SPDX-License-Identifier: Apache-2.0
"""Exact flow, output and anti-dependencies in a checked register stream."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..ir import InvalidIR
from ..ir.types import integer
from .events import Allocation


@dataclass(frozen=True, slots=True)
class Edge:
    """Instruction indices and the reusable storage cell that orders them."""

    source: int
    target: int
    hazard: str
    space: str
    number: int


def _access(action):
    reg = ("register", action.register)
    slot = ("slot", action.slot)
    if action.kind == "eval":
        reads = tuple(("register", value) for value in dict.fromkeys(action.sources))
        return reads, reg
    if action.kind == "load":
        return (), reg
    if action.kind == "spill":
        return (reg,), slot
    if action.kind == "reload":
        return (slot,), reg
    return (reg,), None


def _edges(actions):
    last = {}
    users = {}
    for i, action in enumerate(actions):
        reads, write = _access(action)
        for cell in reads:
            if cell not in last:
                raise InvalidIR("missing defining instruction")
            yield Edge(last[cell], i, "RAW", *cell)
        if write is not None:
            if write in last:
                yield Edge(last[write], i, "WAW", *write)
                for earlier in users[write]:
                    yield Edge(earlier, i, "WAR", *write)
            users[write] = []
            last[write] = i
        # A destructive instruction consumes the prior definition.
        # Its own read does not constrain future writes to that cell.
        for cell in reads:
            if cell != write:
                users[cell].append(i)


def _levels(n, edges, *, flow_only):
    levels = [0]*n
    for edge in edges:
        if not flow_only or edge.hazard == "RAW":
            levels[edge.target] = max(levels[edge.target], 1+levels[edge.source])
    return tuple(levels)


@dataclass(frozen=True, slots=True, init=False)
class Dependencies:
    """Instruction depth in dependency edges, independent of any machine timing model."""

    edges: tuple[Edge, ...]
    flow: tuple[int, ...]
    physical: tuple[int, ...]

    def __init__(self, allocation):
        if type(allocation) is not Allocation:
            raise InvalidIR("expected a checked register allocation")
        count = len(allocation.actions)
        edges = tuple(_edges(allocation.actions))
        object.__setattr__(self, "edges", edges)
        object.__setattr__(self, "flow", _levels(count, edges, flow_only=True))
        object.__setattr__(self, "physical", _levels(count, edges, flow_only=False))

    def arrivals(self, index):
        integer(index, "instruction index", 0, len(self.physical)-1)
        return tuple(item for item in self.edges if item.target == index)

    def chain(self, index=None, *, flow_only=False):
        """Recover a longest dependency path ending at a selected instruction."""
        if type(flow_only) is not bool:
            raise InvalidIR("expected a flow-only switch")
        depths = self.flow if flow_only else self.physical
        current = len(depths)-1 if index is None else integer(index, "instruction index", 0, len(depths)-1)
        entering = [None]*len(depths)
        for edge in self.edges:
            if flow_only and edge.hazard != "RAW":
                continue
            if depths[edge.source]+1 == depths[edge.target]:
                entering[edge.target] = edge
        result = []
        while entering[current] is not None:
            result.append(entering[current])
            current = result[-1].source
        return tuple(reversed(result))

    def describe(self):
        return {
            "flow_depth": self.flow, "physical_depth": self.physical,
            "edges": [asdict(e) for e in self.edges],
            "return_chain": [asdict(e) for e in self.chain()],
        }
