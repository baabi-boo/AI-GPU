# SPDX-License-Identifier: Apache-2.0
"""Warp-visible publication and reuse of online-attention panels."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum

from ..ir import InvalidIR
from ..ir.types import MAX_DIM, integer
from .storage import MAX_SLOTS


class Action(str, Enum):
    COPY = "copy"
    CONSUME = "consume"
    FENCE = "fence"


@dataclass(frozen=True, slots=True)
class Command:
    action: Action
    step: int | None
    slot: int | None

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Epoch:
    """Commands issued before the next CTA-wide barrier."""

    writes: tuple[int, ...]
    read: int | None


@dataclass(frozen=True, slots=True)
class Pipeline:
    """A finite stream. A slot is writable only after all prior readers have fenced.

    Single-buffer mode has a separate publication epoch. Multi-buffer
    mode preloads up to slots-1 panels. While reading step i the CTA
    also publishes step i+slots-1, when present. It retires the last
    reader before the next persistent tile is allowed to begin.
    """

    count: int
    slots: int

    def __post_init__(self):
        integer(self.count, "attention panel count", 1, MAX_DIM)
        integer(self.slots, "attention ring slots", 1, MAX_SLOTS)

    @property
    def preload(self):
        return min(self.count, self.slots-1)

    @property
    def fences(self):
        return self.count*2 if self.slots == 1 else self.count+1

    def epoch(self, index: int):
        integer(index, "attention epoch", 0, self.fences-1)
        if self.slots == 1:
            step = index//2
            return Epoch((), step) if index & 1 else Epoch((step,), None)
        if index == 0:
            return Epoch(tuple(range(self.preload)), None)
        upcoming = index+self.slots-2
        return Epoch((upcoming,) if upcoming < self.count else (), index-1)

    def writer(self, step: int):
        integer(step, "attention producer step", 0, self.count-1)
        return step*2 if self.slots == 1 else max(0, step-self.slots+2)

    def reader(self, step: int):
        integer(step, "attention consumer step", 0, self.count-1)
        return step*2+1 if self.slots == 1 else step+1

    def issue(self, index: int):
        epoch = self.epoch(index)
        for step in epoch.writes:
            yield Command(Action.COPY, step, step%self.slots)
        if epoch.read is not None:
            yield Command(Action.CONSUME, epoch.read, epoch.read%self.slots)
        yield Command(Action.FENCE, None, None)

    def commands(self):
        for index in range(self.fences):
            yield from self.issue(index)

    def verify(self):
        """Cover every phase of the modulo schedule and both stream boundaries."""
        cycle = 2*self.slots+2
        samples = set(range(min(self.count, cycle)))
        samples.update(range(max(0, self.count-cycle), self.count))
        for step in samples:
            before, after = self.writer(step), self.reader(step)
            if before >= after or step not in self.epoch(before).writes or self.epoch(after).read != step:
                raise InvalidIR("attention reader can run before its panel is published")
            if step >= self.slots and self.reader(step-self.slots) >= before:
                raise InvalidIR("attention ring wraps before the previous reader has retired")
            if step and self.reader(step-1) >= after:
                raise InvalidIR("online attention panel order is not strictly increasing")
        if self.reader(self.count-1) != self.fences-1:
            raise InvalidIR("attention pipeline does not end in a retirement barrier")

    def describe(self):
        return {
            "steps": self.count,
            "slots": self.slots,
            "preload": self.preload,
            "fences_per_tile": self.fences,
            "copy_epochs_with_consumers": self.count-self.preload if self.slots > 1 else 0,
            "first_epoch": [command.describe() for command in self.issue(0)],
            "last_epoch": [command.describe() for command in self.issue(self.fences-1)],
        }


class Ring:
    """Track ready and in-flight copies for schedule replay and fault diagnostics."""

    def __init__(self, program: Pipeline):
        if type(program) is not Pipeline:
            raise InvalidIR("expected an attention publication schedule")
        self.program = program
        self.written = self.retired = self.epoch = 0
        self.ready = [None]*program.slots
        self.pending = [None]*program.slots
        self.active = None

    def execute(self, command: Command):
        if type(command) is not Command or type(command.action) is not Action:
            raise InvalidIR("expected an attention ring command")
        if self.epoch >= self.program.fences:
            raise InvalidIR("attention ring command after completion")
        if command.action is Action.FENCE:
            if command.slot is not None or command.step is not None:
                raise InvalidIR("CTA fences must have no predicate")
            self._publish()
            return
        step = integer(command.step, "ring step", 0, self.program.count-1)
        slot = integer(command.slot, "ring slot", 0, self.program.slots-1)
        if step%self.program.slots != slot:
            raise InvalidIR("attention command uses a different slot than scheduled")
        if command.action is Action.COPY:
            if self.ready[slot] is not None or self.pending[slot] is not None:
                raise InvalidIR("attention ring overwrites a pending panel")
            if step != self.written or self.program.writer(step) != self.epoch:
                raise InvalidIR("attention panel copied out of sequence")
            self.pending[slot] = step
            self.written += 1
        else:
            if self.ready[slot] != step:
                raise InvalidIR("attention ring reads unpublished data")
            if self.active is not None or self.program.reader(step) != self.epoch or step != self.retired:
                raise InvalidIR("attention panel consumption out of sequence")
            self.active = step

    def _publish(self):
        expected = self.program.epoch(self.epoch)
        pending = sorted(step for step in self.pending if step is not None)
        if self.active != expected.read or tuple(pending) != expected.writes:
            raise InvalidIR("CTA fence reached with incomplete attention work")
        if self.active is not None:
            self.ready[self.active%self.program.slots] = None
            self.retired += 1
            self.active = None
        for slot, step in enumerate(self.pending):
            if step is not None:
                self.ready[slot] = step
                self.pending[slot] = None
        self.epoch += 1

    def finish(self):
        if self.written != self.program.count or self.retired != self.program.count:
            raise InvalidIR("incomplete attention pipeline")
        if self.epoch != self.program.fences or any(x is not None for x in self.ready):
            raise InvalidIR("attention ring has outstanding commands")
