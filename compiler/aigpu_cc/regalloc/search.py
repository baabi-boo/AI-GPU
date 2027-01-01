# SPDX-License-Identifier: Apache-2.0
"""Bounded allocation search across instruction orders and register placement algorithms."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..ir import InvalidIR
from ..ir.types import integer
from ..passes import CapacityError
from .color import color
from .events import ALLOCATORS, Allocation
from .linear import linear
from .liveness import Block, Liveness, ORDERS


@dataclass(frozen=True, slots=True)
class Candidate:
    order: str
    allocation: Allocation = field(repr=False)

    @property
    def score(self):
        """Favor fewer transfers, then fewer entries to global memory and smaller local frames."""
        cost = self.allocation.cost
        return cost.traffic, cost.loads, cost.slots, self.allocation.live.peak, cost.registers_used

    def describe(self):
        result = self.allocation
        return {
            "order": self.order, "algorithm": result.algorithm,
            "peak": result.live.peak, "cost": result.cost.describe(), "score": self.score,
        }


@dataclass(frozen=True, slots=True, init=False)
class Search:
    """Evaluate deterministic choices and retain the cheapest valid machine stream."""

    block: Block
    registers: int
    max_slots: int
    candidates: tuple[Candidate, ...]
    selected: int

    def __init__(self, block, registers, *, max_slots=256, algorithm="auto", order="auto"):
        if type(block) is not Block:
            raise InvalidIR("expected a virtual register block")
        integer(registers, "available registers", 2, 32)
        integer(max_slots, "spill storage slots", 0, 256)
        if type(algorithm) is not str or algorithm not in (*ALLOCATORS, "auto"):
            raise InvalidIR("select linear, color or auto register allocation")
        if type(order) is not str or order not in (*ORDERS, "auto"):
            raise InvalidIR("select source, depth, pressure or auto instruction order")
        methods = {"linear": linear, "color": color}
        trials = []
        visited = set()
        for variant in ORDERS if order == "auto" else (order,):
            live = Liveness.analyze(block, variant)
            if live.sequence in visited:
                continue
            visited.add(live.sequence)
            for name in ALLOCATORS if algorithm == "auto" else (algorithm,):
                trials.append(Candidate(variant, methods[name](live, registers)))
        legal = [i for i, choice in enumerate(trials) if choice.allocation.cost.slots <= max_slots]
        if not legal:
            needed = min(c.allocation.cost.slots for c in trials)
            raise CapacityError(f"allocation requires at least {needed} spill slots among tested choices")
        selected = min(legal, key=lambda i: trials[i].score)
        object.__setattr__(self, "block", block)
        object.__setattr__(self, "registers", registers)
        object.__setattr__(self, "max_slots", max_slots)
        object.__setattr__(self, "candidates", tuple(trials))
        object.__setattr__(self, "selected", selected)

    @property
    def best(self):
        return self.candidates[self.selected].allocation

    def describe(self):
        return {
            "registers": self.registers, "max_slots": self.max_slots, "selected": self.selected,
            "choices": [item.describe() for item in self.candidates],
        }
