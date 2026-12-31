# SPDX-License-Identifier: Apache-2.0
"""Schedule publication and reuse fences for cooperative one- and two-slot reduction loops."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Iterator

from ..ir import InvalidIR
from ..ir.types import MAX_DIM, integer
from .ir import Program


class Action(str, Enum):
    COPY = "copy_pair"
    FENCE = "cta_fence"
    COMPUTE = "outer_product"


@dataclass(frozen=True, slots=True)
class Command:
    action: Action
    ahead: int = 0

    def __post_init__(self):
        integer(self.ahead, "pipeline lookahead", 0, 1)
        if type(self.action) is not Action or (self.ahead and self.action != Action.COPY):
            raise InvalidIR("only cooperative copies may run ahead")


@dataclass(frozen=True, slots=True)
class Tick:
    iteration: int
    action: Action
    step: int
    slot: int | None


class _State(str, Enum):
    EMPTY = "empty"
    LOADED = "loaded"
    READY = "ready"
    READ = "read"


class _Hazards:
    """Symbolic CTA state at a uniform program point."""

    def __init__(self, slots: int):
        self._buffers = [(_State.EMPTY, None)] * slots
        self.copied = 0
        self.consumed = 0
        self.fences = 0

    def apply(self, tick: Tick):
        if tick.action is Action.FENCE:
            changed = False
            for i, (state, owner) in enumerate(self._buffers):
                if state is _State.LOADED:
                    self._buffers[i] = (_State.READY, owner)
                    changed = True
                if state is _State.READ:
                    self._buffers[i] = (_State.EMPTY, None)
                    changed = True
            if not changed:
                raise InvalidIR("redundant CTA synchronization")
            self.fences += 1
            return
        state, owner = self._buffers[tick.slot]
        if tick.action is Action.COPY:
            if state != _State.EMPTY:
                raise InvalidIR(f"local slot {tick.slot} overwritten before every reader retired")
            if tick.step != self.copied:
                raise InvalidIR("copies do not partition the reduction axis in order")
            self._buffers[tick.slot] = (_State.LOADED, tick.step)
            self.copied += 1
            return
        if state != _State.READY or owner != tick.step:
            raise InvalidIR(f"local slot {tick.slot} consumed before publication")
        if self.consumed != tick.step:
            raise InvalidIR("reduction terms are missing, repeated or reordered")
        self._buffers[tick.slot] = (_State.READ, tick.step)
        self.consumed += 1

    def signature(self, iteration: int):
        saved = tuple((s, None if i is None else i - iteration) for s, i in self._buffers)
        return (iteration % len(saved), self.copied - iteration, self.consumed - iteration, saved)

    def advance(self, distance: int, fences: int):
        self._buffers = [(s, None if i is None else i + distance) for s, i in self._buffers]
        self.copied += distance
        self.consumed += distance
        self.fences += fences

    def check_exit(self, steps: int, expected_fences: int):
        if self.copied != steps or self.consumed != steps:
            raise InvalidIR("pipeline did not cover every reduction step")
        if any(state != _State.EMPTY for state, _ in self._buffers):
            raise InvalidIR("pipeline leaves local memory live across output tiles")
        if self.fences != expected_fences:
            raise InvalidIR("pipeline fence count differs from static estimate")


@dataclass(frozen=True, slots=True)
class Pipeline:
    steps: int
    slots: int
    prologue: tuple[Command, ...]
    body: tuple[Command, ...]

    def __post_init__(self):
        integer(self.steps, "reduction steps", 1, MAX_DIM)
        integer(self.slots, "pipeline ring slots", 1, 2)
        for commands in (self.prologue, self.body):
            if (type(commands) is not tuple or len(commands) > 8
                    or any(type(c) is not Command for c in commands)):
                raise InvalidIR("malformed software pipeline")
        if not self.body or any(c.ahead or c.action == Action.COMPUTE for c in self.prologue):
            raise InvalidIR("invalid pipeline prologue or empty body")
        self.verify()

    @property
    def fences(self) -> int:
        return 2 * self.steps if self.slots == 1 else self.steps + 1

    def at(self, iteration: int, *, initial: bool = False) -> Iterator[Tick]:
        integer(iteration, "pipeline iteration", 0, self.steps - 1)
        if initial and iteration != 0:
            raise InvalidIR("pipeline prologue runs only at the beginning")
        for cmd in self.prologue if initial else self.body:
            step = iteration + cmd.ahead
            if step < self.steps:
                slot = None if cmd.action == Action.FENCE else step % self.slots
                yield Tick(iteration, cmd.action, step, slot)

    def trace(self, *, limit: int = 1024) -> Iterator[Tick]:
        integer(limit, "pipeline trace limit", 1, MAX_DIM)
        if self.steps > limit:
            raise InvalidIR("reduction exceeds pipeline trace limit")
        yield from self.at(0, initial=True)
        for index in range(self.steps):
            yield from self.at(index)

    def verify(self):
        """Prove periodic steady-state reuse, then explicitly execute the last transition."""
        state = _Hazards(self.slots)
        for tick in self.at(0, initial=True):
            state.apply(tick)
        history = {}
        index = 0
        while index < self.steps:
            signature = state.signature(index)
            prior = history.get(signature)
            if prior is not None and index + 1 < self.steps:
                start, count = prior
                period = index - start
                repetitions = (self.steps - 1 - index) // period
                if repetitions:
                    distance = repetitions * period
                    state.advance(distance, repetitions * (state.fences - count))
                    index += distance
                    continue
            history[signature] = (index, state.fences)
            for tick in self.at(index):
                state.apply(tick)
            index += 1
        state.check_exit(self.steps, self.fences)

    def describe(self) -> dict:
        return {
            "steps": self.steps,
            "slots": self.slots,
            "fences_per_output_tile": self.fences,
            "prologue": [asdict(c) for c in self.prologue],
            "body": [asdict(c) for c in self.body],
        }


def make_pipeline(steps: int, slots: int) -> Pipeline:
    load = Command(Action.COPY)
    fence = Command(Action.FENCE)
    compute = Command(Action.COMPUTE)
    if slots == 1:
        return Pipeline(steps, slots, (), (load, fence, compute, fence))
    # The next pair occupies a distinct local slot. A single CTA fence both
    # publishes that pair and releases the current one for future writers.
    return Pipeline(steps, slots, (load, fence), (Command(Action.COPY, 1), compute, fence))


def schedule(program: Program) -> Pipeline:
    candidate = program.candidate
    pipeline = make_pipeline(candidate.grid.depth.count, candidate.shared.slots)
    if pipeline.fences * candidate.grid.tiles != candidate.geometry.barriers:
        raise InvalidIR("scheduled barriers disagree with the selected tile estimate")
    return pipeline
