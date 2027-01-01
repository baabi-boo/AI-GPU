# SPDX-License-Identifier: Apache-2.0
"""Instruction-by-instruction allocation with immutable reloads and lazy first eviction saves."""

from __future__ import annotations

from collections import deque

from ..ir import InvalidIR
from ..ir.types import integer
from .events import Action, Allocation, Slots
from .liveness import Liveness


class _Scan:
    def __init__(self, live, registers):
        self.live = live
        self.pool = tuple(range(registers))
        self.owner = {}
        self.where = {}
        self.visits = tuple(deque(span.uses) for span in live.intervals)
        self.saved = Slots()
        self.actions = []

    def _eviction(self, reg):
        virtual = self.owner[reg]
        next_uses = self.visits[virtual]
        # Prefer a dead value, then the most distant next use. Saving
        # a new slot costs more than discarding a reconstructible value.
        if not next_uses:
            return (0, 0, 0, reg)
        stored = virtual in self.saved.locations or virtual < self.live.block.arity
        return (1, -next_uses[0], int(not stored), reg)

    def _reserve(self, value, protect):
        available = next((reg for reg in self.pool if reg not in self.owner), None)
        if available is None:
            choices = (r for r in self.pool if self.owner[r] not in protect)
            available = min(choices, key=self._eviction)
            old = self.owner[available]
            del self.where[old]
            if (self.visits[old] and old >= self.live.block.arity and old not in self.saved.locations):
                slot = self.saved.assign(old)
                self.actions.append(Action("spill", old, available, slot=slot))
        self.where[value] = available
        self.owner[available] = value
        return available

    def _operand(self, value, protect):
        if value not in self.where:
            reg = self._reserve(value, protect)
            if value < self.live.block.arity:
                self.actions.append(Action("load", value, reg))
            else:
                if value not in self.saved.locations:
                    raise InvalidIR("live temporary is missing its spill home")
                slot = self.saved.locations[value]
                self.actions.append(Action("reload", value, reg, slot=slot))
        return self.where[value]

    def issue(self, step, dest):
        args = self.live.block.args(dest)
        current = set(args)
        operands = tuple(self._operand(x, current) for x in args)
        # Read before write allows reuse of a dying operand. Any save
        # of a still-live operand must precede the destructive evaluation.
        for src in current:
            queue = self.visits[src]
            if queue.popleft() != step:
                raise InvalidIR("inconsistent read position")
            if not queue:
                self.saved.release(src)
                del self.owner[self.where.pop(src)]
        reg = self._reserve(dest, ())
        self.actions.append(Action("eval", dest, reg, operands))

    def allocate(self):
        for step, dest in enumerate(self.live.sequence):
            self.issue(step, dest)
        output = self.live.block.result
        reg = self._operand(output, {output})
        self.actions.append(Action("write", output, reg))
        return Allocation(self.live, "linear", len(self.pool), self.actions)


def linear(live, registers):
    """Reload consumed inputs directly. Only evicted temporaries need writable storage."""
    if type(live) is not Liveness:
        raise InvalidIR("expected a liveness analysis")
    integer(registers, "available registers", 2, 32)
    return _Scan(live, registers).allocate()
