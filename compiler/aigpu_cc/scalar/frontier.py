# SPDX-License-Identifier: Apache-2.0
"""Explore physical register budgets for one selected scalar map."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace

from ..ir import InvalidIR
from ..ir.types import integer
from ..passes import CapacityError
from .policy import FREGS
from .program import Program


@dataclass(frozen=True, slots=True)
class Point:
    registers: int
    used: int
    instructions: int
    global_bytes: int
    local_bytes: int
    frame: int
    algorithm: str
    order: str

    @classmethod
    def observe(cls, program):
        choice = program.search.candidates[program.search.selected]
        allocation = choice.allocation
        return cls(allocation.registers, allocation.cost.registers_used, len(program.words),
                   program.global_traffic, program.local_traffic, program.local_bytes,
                   allocation.algorithm, choice.order)

    @property
    def axes(self):
        """Minimize static resource pressure and dynamic lane transfers simultaneously."""
        return self.used, self.instructions, self.global_bytes, self.local_bytes, self.frame

    def better(self, other):
        return all(a <= b for a, b in zip(self.axes, other.axes)) and self.axes != other.axes


@dataclass(frozen=True, slots=True)
class Frontier:
    measurements: tuple[Point, ...]
    rejected: tuple[tuple[int, str], ...]
    distinct: tuple[Point, ...]

    def under(self, *, registers=len(FREGS), frame=16 << 10):
        """Choose the lowest-traffic retained program under two hard resource ceilings."""
        integer(registers, "maximum used registers", 1, len(FREGS))
        integer(frame, "scratch ceiling", 0, 16 << 10)
        legal = [p for p in self.distinct if p.used <= registers and p.frame <= frame]
        if not legal:
            raise CapacityError("no measured register program meets the resource ceilings")
        return min(legal, key=lambda p: (p.instructions, p.global_bytes, p.frame, p.used, p.registers))

    def describe(self):
        return {
            "measured": [asdict(point) for point in self.measurements],
            "rejected": [{"registers": n, "reason": reason} for n, reason in self.rejected],
            "pareto_budgets": [point.registers for point in self.distinct],
            "lowest_traffic": self.under().registers,
        }


def sweep(program, registers=None):
    """Evaluate every requested register ceiling with the same domain, rewrites and LMEM cap."""
    if type(program) is not Program:
        raise InvalidIR("expected a scalar register program")
    if registers is None:
        registers = tuple(range(2, len(FREGS)+1))
    if type(registers) not in (tuple, list) or not 1 <= len(registers) <= len(FREGS)-1:
        raise InvalidIR("expected a bounded list of register counts")
    for count in registers:
        integer(count, "register budget", 2, len(FREGS))
    if len(set(registers)) != len(registers):
        raise InvalidIR("repeated register budget")
    results = []
    failed = []
    for count in sorted(registers):
        try:
            policy = replace(program.policy, registers=count)
            selected = replace(program, policy=policy)
        except CapacityError as exc:
            failed.append((count, str(exc)))
        else:
            results.append(Point.observe(selected))
    if not results:
        raise CapacityError("every tested register ceiling exceeds the local scratch budget")
    frontier = {}
    for point in results:
        if not any(other.better(point) for other in results):
            frontier.setdefault(point.axes, point)
    return Frontier(tuple(results), tuple(failed), tuple(frontier.values()))
