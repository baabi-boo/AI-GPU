# SPDX-License-Identifier: Apache-2.0
"""Convergent local-memory schedules for pipelined metadata and packed values."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterator

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import Role
from ..simt.workers import Group
from .storage import Storage


class Action(str, Enum):
    LEFT = "stage_a"
    RIGHT = "stage_b"
    FENCE = "syncthreads"
    ISSUE = "scaled_matrix"

    @property
    def role(self):
        if self is Action.LEFT:
            return Role.A
        if self is Action.RIGHT:
            return Role.B
        raise InvalidIR("only copy operations name an MX operand")


@dataclass(frozen=True, slots=True)
class Operation:
    action: Action
    group: Group
    ahead: bool = False

    def __post_init__(self):
        if type(self.action) is not Action or type(self.group) is not Group or type(self.ahead) is not bool:
            raise InvalidIR("expected a checked MX pipeline operation")
        if self.ahead and self.action not in (Action.LEFT, Action.RIGHT):
            raise InvalidIR("only a panel copy can target the next K tile")

    def describe(self):
        return {"op": self.action.value, "workers": self.group.describe(), "ahead": self.ahead}


@dataclass(frozen=True, slots=True)
class Event:
    ordinal: int
    step: int
    slot: int
    operation: Operation

    def describe(self):
        return {"ordinal": self.ordinal, "step": self.step, "slot": self.slot, **self.operation.describe()}


@dataclass(frozen=True, slots=True)
class Pipeline:
    storage: Storage
    begin: tuple[Operation, ...]
    loop: tuple[Operation, ...]

    @classmethod
    def create(cls, storage: Storage):
        if type(storage) is not Storage:
            raise InvalidIR("expected MX storage")
        workers = storage.workers
        fence = Operation(Action.FENCE, workers.participants)
        multiply = Operation(Action.ISSUE, workers.consumers)

        def copies(ahead=False):
            return tuple(Operation(op, workers.job(op.role).writers, ahead)
                         for op in (Action.LEFT, Action.RIGHT))

        if storage.slots == 1:
            return cls(storage, (), (*copies(), fence, multiply, fence))
        return cls(storage, (*copies(), fence), (*copies(True), multiply, fence))

    @property
    def steps(self):
        return self.storage.grid.depth.count

    @property
    def barriers(self):
        once = sum(op.action is Action.FENCE for op in self.begin)
        repeat = sum(op.action is Action.FENCE for op in self.loop)
        return once + self.steps * repeat

    def _events(self, steps: int, start: int, stop: int) -> Iterator[Event]:
        # Prologue is part of iteration zero. Only the final iteration
        # skips look-ahead copies. No linear scan to reach a late window.
        index = 0 if start == 0 else len(self.begin) + start*len(self.loop)
        for current in range(start, stop):
            sequence = (*self.begin, *self.loop) if current == 0 else self.loop
            for op in sequence:
                step = current + int(op.ahead)
                if step < steps:
                    yield Event(index, step, step % self.storage.slots, op)
                    index += 1

    def events(self, start: int = 0, count: int | None = None) -> Iterator[Event]:
        integer(start, "first MX pipeline step", 0, self.steps-1)
        if count is None:
            count = self.steps - start
        integer(count, "MX pipeline step count", 1, self.steps-start)
        return self._events(self.steps, start, start + count)

    def _replay(self, steps: int):
        # Every CTA fence retires the last slot consumed and publishes all
        # writes performed by the participating producer warps since then.
        writing = {}
        available = {}
        reading = set()
        completed = 0
        workers = self.storage.workers
        for event in self._events(steps, 0, steps):
            op = event.operation
            if op.action is Action.FENCE:
                if op.group != workers.participants:
                    raise InvalidIR("MX barrier must span every CTA warp")
                for key in reading:
                    del available[key]
                reading.clear()
                available.update(writing)
                writing.clear()
            elif op.action is Action.ISSUE:
                if op.group != workers.consumers or event.step != completed:
                    raise InvalidIR("MX consumption does not cover K in order")
                for role in (Role.A, Role.B):
                    key = role, event.slot
                    if key in reading or available.get(key) != event.step:
                        raise InvalidIR("MX operand consumed before its producer barrier")
                    reading.add(key)
                completed += 1
            else:
                role = op.action.role
                if op.group != workers.job(role).writers:
                    raise InvalidIR("MX panel assigned to inconsistent producers")
                key = role, event.slot
                if key in available or key in writing:
                    raise InvalidIR("MX operand slot overwritten before release")
                writing[key] = event.step
        if completed != steps or reading or writing or available:
            raise InvalidIR("MX pipeline leaves outstanding operations at tile boundary")

    def verify(self):
        if type(self.storage) is not Storage:
            raise InvalidIR("expected checked MX pipeline storage")
        for ops in (self.begin, self.loop):
            if type(ops) is not tuple or any(type(op) is not Operation for op in ops):
                raise InvalidIR("expected immutable MX pipeline sections")
        if any(op.ahead for op in self.begin):
            raise InvalidIR("MX prologue cannot prefetch past the first step")
        # With fixed one-step look-ahead and at most two slots, every
        # interior transition recurs after at most two iterations. Check
        # both epilogue parities and the single-step limit independently.
        for steps in range(1, 2*self.storage.slots+3):
            self._replay(steps)

    def describe(self):
        return {
            "prologue": [op.describe() for op in self.begin],
            "loop": [op.describe() for op in self.loop],
            "iterations": self.steps,
            "cta_barriers_per_tile": self.barriers,
        }
