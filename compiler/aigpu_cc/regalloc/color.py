# SPDX-License-Identifier: Apache-2.0
"""Interference graph coloring with protected scratch registers for spilled edges."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from ..ir import InvalidIR
from ..ir.types import integer
from .events import Action, Allocation, Slots
from .liveness import Liveness


@dataclass(frozen=True, slots=True)
class Coloring:
    """Permanent colors for hot live ranges. Uncolored terms share the scratch pool."""

    colors: tuple[int | None, ...]
    scratch: tuple[int, ...]
    candidates: tuple[int, ...]

    @property
    def spilled(self):
        return tuple(i for i, reg in enumerate(self.colors) if reg is None)

    def verify(self, live, registers):
        if len(self.colors) != live.block.count:
            raise InvalidIR("incomplete register coloring")
        available = set(range(registers))
        if self.scratch not in ((), (registers-2, registers-1)):
            raise InvalidIR("inconsistent scratch register pool")
        available.difference_update(self.scratch)
        for value, reg in enumerate(self.colors):
            if reg is None:
                if not self.scratch:
                    raise InvalidIR("spilled term requires scratch registers")
                continue
            if type(reg) is not int or reg not in available:
                raise InvalidIR("invalid physical color")
            if any(self.colors[j] == reg for j in live.conflicts[value]):
                raise InvalidIR(f"live value {value} shares its color with an interfering value")


def _simplify(live, k):
    graph = {i: set(neighbors) for i, neighbors in enumerate(live.conflicts)}
    stack = []
    candidates = []

    def score(index):
        span = live.intervals[index]
        # Reloading a spilled computed term also requires one store.
        weight = len(span.uses)+int(index >= live.block.arity)
        return (Fraction(weight, max(1, len(graph[index]))), index)

    while graph:
        low = [key for key, adjacent in graph.items() if len(adjacent) < k]
        if low:
            victim = min(low, key=lambda i: (len(graph[i]), i))
        else:
            # A candidate can still get a register if its neighbors
            # later select fewer than k distinct physical colors.
            victim = min(graph, key=score)
            candidates.append(victim)
        for other in graph.pop(victim):
            graph[other].remove(victim)
        stack.append(victim)
    return stack, tuple(candidates)


def assign(live, registers):
    """Color a straight-line interference graph. Reserve scratch only when pressure requires it."""
    if type(live) is not Liveness:
        raise InvalidIR("expected a liveness analysis")
    integer(registers, "available registers", 2, 32)
    k = registers if live.peak <= registers else registers-2
    scratch = tuple(range(k, registers))
    stack, candidates = _simplify(live, k)
    colors = [None]*live.block.count
    for key in reversed(stack):
        busy = {colors[v] for v in live.conflicts[key]}
        colors[key] = next((r for r in range(k) if r not in busy), None)
    result = Coloring(tuple(colors), scratch, candidates)
    result.verify(live, registers)
    return result


def _stream(live, coloring):
    slots = Slots()
    filled = set()
    result_reg = None
    for position, dest in enumerate(live.sequence):
        operands = {}
        scratch = iter(coloring.scratch)
        for value in dict.fromkeys(live.block.args(dest)):
            assigned = coloring.colors[value]
            if assigned is None:
                reg = next(scratch)
                if value < live.block.arity:
                    yield Action("load", value, reg)
                else:
                    yield Action("reload", value, reg, slot=slots.locations[value])
            else:
                reg = assigned
                if value < live.block.arity and value not in filled:
                    yield Action("load", value, reg)
                    filled.add(value)
            operands[value] = reg
        inputs = tuple(operands[key] for key in live.block.args(dest))
        assigned = coloring.colors[dest]
        result_reg = assigned if assigned is not None else coloring.scratch[0]
        yield Action("eval", dest, result_reg, inputs)
        for value in operands:
            if live.intervals[value].uses[-1] == position:
                slots.release(value)
        if assigned is None and dest != live.block.result:
            yield Action("spill", dest, result_reg, slot=slots.assign(dest))
    if result_reg is None:
        # Peephole elimination may leave only an unchanged input.
        result_reg = coloring.colors[live.block.result]
        yield Action("load", live.block.result, result_reg)
    yield Action("write", live.block.result, result_reg)


def color(live, registers):
    """Emit the checked load, evaluation and spill stream for the selected coloring."""
    coloring = assign(live, registers)
    return Allocation(live, "color", registers, tuple(_stream(live, coloring)))
