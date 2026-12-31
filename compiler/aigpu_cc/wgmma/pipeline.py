# SPDX-License-Identifier: Apache-2.0
"""Whole-warp producer and consumer schedules with up to four rotating local slots."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import Role
from ..simt.workers import Group
from .storage import Storage


class Action(str, Enum):
    LEFT = "pack_a"
    RIGHT = "pack_b"
    FENCE = "cta_fence"
    ISSUE = "wgmma"

    @property
    def role(self):
        if self is Action.LEFT:
            return Role.A
        if self is Action.RIGHT:
            return Role.B
        raise InvalidIR("expected a WGMMA copy action")

    @property
    def copy(self):
        return self is Action.LEFT or self is Action.RIGHT


@dataclass(frozen=True, slots=True)
class Operation:
    action: Action
    team: Group
    ahead: int = 0

    def __post_init__(self):
        if type(self.action) is not Action or type(self.team) is not Group:
            raise InvalidIR("expected a WGMMA schedule operation and warp team")
        integer(self.ahead, "WGMMA prefetch distance", 0, 3 if self.action.copy else 0)

    def describe(self):
        return {"action": self.action.value, "team": self.team.describe(), "ahead": self.ahead}


@dataclass(frozen=True, slots=True)
class Event:
    ordinal: int
    iteration: int
    step: int
    slot: int | None
    operation: Operation

    def describe(self):
        return {
            "ordinal": self.ordinal,
            "iteration": self.iteration,
            "step": self.step,
            "slot": self.slot,
            **self.operation.describe(),
        }


@dataclass(frozen=True, slots=True)
class Pipeline:
    storage: Storage
    initial: tuple[Operation, ...]
    loop: tuple[Operation, ...]

    @classmethod
    def create(cls, storage: Storage):
        if type(storage) is not Storage:
            raise InvalidIR("expected WGMMA storage")
        workers = storage.workers

        def copies(distance):
            return tuple(
                Operation(Action.LEFT if job.role is Role.A else Action.RIGHT, job.writers, distance)
                for job in workers.copies
            )

        issue = Operation(Action.ISSUE, workers.consumers)
        fence = Operation(Action.FENCE, workers.participants)
        if storage.slots == 1:
            return cls(storage, (), (*copies(0), fence, issue, fence))
        # Deposit the prologue in one contiguous batch. One fence releases
        # all initial panels. In the steady state each loop packs the free
        # ring slot, consumes the oldest, and publishes and recycles together.
        distance = storage.slots-1
        available = min(distance, storage.grid.depth.count)
        initial = tuple(command for i in range(available) for command in copies(i))
        return cls(storage, (*initial, fence), (*copies(distance), issue, fence))

    @property
    def steps(self):
        return self.storage.grid.depth.count

    @property
    def barriers(self):
        return 2*self.steps if self.storage.slots == 1 else 1+self.steps

    def _before(self, iteration: int):
        """Number of unmasked commands before the requested loop iteration."""
        count = len(self.initial)
        for op in self.loop:
            count += min(iteration, max(0, self.steps-op.ahead))
        return count

    def events(self, first: int = 0, count: int | None = None):
        """Expand a contiguous interval, including the prologue only at iteration zero."""
        integer(first, "first WGMMA iteration", 0, self.steps-1)
        if count is None:
            count = self.steps-first
        integer(count, "WGMMA interval", 1, self.steps-first)
        ordinal = 0 if not first else self._before(first)
        if first == 0:
            for op in self.initial:
                slot = None if op.action is Action.FENCE else op.ahead % self.storage.slots
                yield Event(ordinal, -1, op.ahead, slot, op)
                ordinal += 1
        for iteration in range(first, first+count):
            for op in self.loop:
                step = iteration+op.ahead
                if step >= self.steps:
                    continue
                slot = None if op.action is Action.FENCE else step % self.storage.slots
                yield Event(ordinal, iteration, step, slot, op)
                ordinal += 1

    def verify(self):
        """Check role masks, complete fences, lifetime, wraparound and drain.

        The wrap period is the ring size. Exercise two steady-state
        periods plus the final partial period, independent of input K.
        """
        if type(self.storage) is not Storage or type(self.initial) is not tuple or type(self.loop) is not tuple:
            raise InvalidIR("expected a WGMMA pipeline")
        workers = self.storage.workers
        for operation in (*self.initial, *self.loop):
            if type(operation) is not Operation:
                raise InvalidIR("invalid WGMMA schedule member")
            action = operation.action
            expected = (workers.job(action.role).writers if action.copy else
                        workers.consumers if action is Action.ISSUE else workers.participants)
            if operation.team != expected:
                raise InvalidIR(f"incorrect warp mask for {action.value}")
        # The pipeline is an emission contract. Only admit canonical, fully
        # converged schedules, including when K has just one iteration.
        if self != Pipeline.create(self.storage):
            raise InvalidIR("unexpected WGMMA scheduling order")
        slots = self.storage.slots
        count = min(self.steps, slots*3)
        pending = {}
        ready = {}
        used = set()
        issues = barriers = 0
        for expected, event in enumerate(self.events(0, count)):
            if event.ordinal != expected:
                raise InvalidIR("WGMMA command order has a gap")
            action = event.operation.action
            if action.copy:
                if event.step >= count:
                    continue
                key = (event.slot, action.role)
                if key in pending or key in ready:
                    raise InvalidIR("WGMMA overwrites an occupied slot")
                pending[key] = event.step
            elif action is Action.ISSUE:
                if event.step != issues:
                    raise InvalidIR("WGMMA steps must issue in ascending K order")
                for panel in self.storage.staged:
                    key = (event.slot, panel.role)
                    if key in used or ready.get(key) != event.step:
                        raise InvalidIR("WGMMA reads an unpublished or stale slot")
                    used.add(key)
                issues += 1
            else:
                for key in used:
                    del ready[key]
                used.clear()
                ready.update(pending)
                pending.clear()
                barriers += 1
        if used or ready or pending or issues != count:
            raise InvalidIR("WGMMA ring did not drain cleanly")
        if barriers != (1+count if slots > 1 else 2*count):
            raise InvalidIR("unexpected WGMMA CTA barrier count")
        if self._before(self.steps) != self.steps*(1+len(self.storage.staged)) + self.barriers:
            raise InvalidIR("WGMMA prefetch accounting is inconsistent")

    def describe(self):
        return {
            "steps": self.steps,
            "initial": [op.describe() for op in self.initial],
            "loop": [op.describe() for op in self.loop],
            "barriers": self.barriers,
            "expanded_commands": self._before(self.steps),
        }
