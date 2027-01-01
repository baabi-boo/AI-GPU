# SPDX-License-Identifier: Apache-2.0
"""Happens-before analysis for lane memory events and explicit synchronization."""

from __future__ import annotations

from dataclasses import dataclass

from .address_space import label, span
from .binary import require


@dataclass(frozen=True, slots=True)
class Actor:
    core: int
    warp: int
    lane: int
    instance: int = 0

    def __post_init__(self):
        for value in (self.core, self.warp, self.lane, self.instance):
            require(type(value) is int and 0 <= value < 1 << 32, "invalid actor identity")

    def __str__(self):
        return f"{self.core}/{self.warp}/{self.lane}@{self.instance}"

    @classmethod
    def parse(cls, text):
        label(text, "actor")
        prefix, _, instance = text.partition("@")
        values = prefix.split("/")
        if "@" in text:
            require(instance.isdecimal(), "invalid actor generation")
        require(len(values) == 3 and all(x.isdecimal() for x in values),
                "expected actor core/warp/lane[@generation]")
        return cls(*map(int, values), int(instance or 0))


@dataclass(frozen=True, slots=True)
class Access:
    actor: Actor
    step: int
    line: int
    pc: int | None
    address: int
    size: int
    read: bool
    write: bool
    atomic: bool

    @property
    def operation(self):
        prefix = "atomic-" if self.atomic else ""
        return prefix + ("update" if self.write and self.read else "store" if self.write else "load")


@dataclass(frozen=True, slots=True)
class Race:
    earlier: Access
    later: Access
    address: int
    size: int

    @property
    def category(self):
        if self.earlier.atomic != self.later.atomic:
            return "mixed-atomic"
        if self.earlier.write and self.later.write:
            return "write-write"
        return "read-write"

    def as_record(self):
        def describe(access):
            return {"actor": str(access.actor), "pc": access.pc, "line": access.line,
                    "operation": access.operation, "address": access.address, "size": access.size}
        return {"code": self.category, "address": self.address, "size": self.size,
                "earlier": describe(self.earlier), "later": describe(self.later)}


class Clocks:
    def __init__(self, *, max_actors=32768, max_components=4000000):
        self.max_actors = max_actors
        self.max_components = max_components
        self.current = {}
        self.signals = {}
        self.components = 0

    def _allow(self, amount):
        require(self.components + amount <= self.max_components,
                "synchronization clock budget exhausted")
        self.components += amount

    def clock(self, actor):
        if actor not in self.current:
            require(len(self.current) < self.max_actors, "actor budget exhausted")
            self._allow(1)
            self.current[actor] = {actor: 0}
        return self.current[actor]

    def advance(self, actor):
        clock = self.clock(actor)
        clock[actor] += 1
        return clock[actor]

    def _join(self, destination, source):
        for actor, step in source.items():
            if actor not in destination:
                self._allow(1)
            destination[actor] = max(step, destination.get(actor, 0))

    def signal(self, actor, token):
        label(token, "synchronization token")
        require(token not in self.signals, "token already recorded, use a new generation")
        self.advance(actor)
        source = self.current[actor]
        self._allow(len(source))
        self.signals[token] = source.copy()

    def wait(self, actor, token):
        label(token, "synchronization token")
        require(token in self.signals, "unknown synchronization token")
        self._join(self.clock(actor), self.signals[token])
        self.advance(actor)

    def retire(self, token):
        require(token in self.signals, "token not recorded")
        self.components -= len(self.signals.pop(token))

    def barrier(self, participants):
        actors = tuple(participants)
        require(actors and len(set(actors)) == len(actors), "empty or duplicate barrier members")
        aggregate = {}
        for actor in actors:
            self.advance(actor)
            for dependency, step in self.current[actor].items():
                aggregate[dependency] = max(step, aggregate.get(dependency, 0))
        missing = len(aggregate) * len(actors) - sum(len(self.current[a]) for a in actors)
        require(missing <= self.max_components - self.components, "barrier clock budget exhausted")
        for actor in actors:
            self._join(self.current[actor], aggregate)
            self.advance(actor)

    def ordered(self, earlier, later):
        return self.clock(later).get(earlier.actor, 0) >= earlier.step


class Detector:
    """Keep a read and write frontier per byte, actor and atomicity class.

    In particular, a concurrent read does not obscure the last store.
    A load ordered after a write also cannot erase that write for a
    third thread that did not participate in the synchronization.
    """

    def __init__(self, *, byte_budget=1 << 20, history_budget=4000000, clocks=None):
        self.clocks = clocks or Clocks()
        self.byte_budget = byte_budget
        self.history_budget = history_budget
        self.bytes = 0
        self.samples = 0
        self.shadow = {}
        self.touched = 0
        self.accesses = 0

    def discard(self, domain):
        removed = self.shadow.pop(domain, {})
        self.bytes -= len(removed)
        self.samples -= sum(len(history) for history in removed.values())

    def _conflict(self, earlier, later):
        if earlier.actor == later.actor:
            return False
        if not (earlier.write or later.write):
            return False
        if earlier.atomic and later.atomic:
            return False
        return not self.clocks.ordered(earlier, later.actor)

    def access(self, actor, address, size, *, read, write, atomic=False, line=0, pc=None,
               domain="global"):
        start, stop = span(address, size)
        require(read or write, "access must read or write")
        require(size <= 4096, "split large race checks into smaller accesses")
        step = self.clocks.advance(actor)
        event = Access(actor, step, line, pc, address, size, read, write, atomic)
        shadow = self.shadow.setdefault(domain, {})
        prior = {}
        self.touched += size
        self.accesses += 1
        for byte in range(start, stop):
            if byte not in shadow:
                require(self.bytes < self.byte_budget, "race shadow byte budget exhausted")
                shadow[byte] = {}
                self.bytes += 1
            history = shadow[byte]
            for key, previous in tuple(history.items()):
                if self._conflict(previous, event):
                    prior[previous] = None
                if write and self.clocks.ordered(previous, actor) and previous.atomic == atomic:
                    del history[key]
                    self.samples -= 1
            key = (actor, bool(write), bool(atomic))
            if key not in history:
                require(self.samples < self.history_budget, "race history budget exhausted")
                self.samples += 1
            history[key] = event
        races = []
        for previous in prior:
            lo = max(previous.address, address)
            hi = min(previous.address + previous.size, stop)
            races.append(Race(previous, event, lo, hi - lo))
        return tuple(races)
