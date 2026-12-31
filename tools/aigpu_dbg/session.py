# SPDX-License-Identifier: Apache-2.0
"""An offline debugger cursor over observed schedule, issue and commit events."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import asdict, dataclass
from functools import lru_cache

from .access import classify, transactions
from .binary import DebugError, require
from .registers import Bank
from .selection import Selection, Test
from .simx import STAGES


@dataclass(frozen=True, slots=True)
class Breakpoint:
    number: int
    selection: Selection
    conditions: tuple[Test, ...] = ()
    ignore: int = 0
    temporary: bool = False

    def accepts(self, item):
        return self.selection.matches(item) and all(test.matches(item) for test in self.conditions)


@dataclass(frozen=True, slots=True)
class Stop:
    key: str
    reason: str
    stage: str
    line: int
    cycle: int
    breakpoint: int | None = None


def describe(item, symbols=None, *, detail=False):
    info = item.summary()
    if symbols:
        info["frame"] = asdict(symbols.frame(item.pc))
    if detail:
        info["registers"] = [asdict(event) for event in item.registers]
        info["packets"] = [asdict(event) for event in item.packets]
        info["requests"] = [asdict(event) for event in item.requests]
        if item.requests and classify(item) and all(len(r.addresses) == item.width for r in item.requests):
            info["transactions"] = list(transactions(item))
    return info


class Session:
    """Step forward/back in a warp or traverse all warps in scheduler order."""

    def __init__(self, trace, symbols=None):
        self.trace = trace
        self.symbols = symbols
        self.breakpoints = {}
        self.disabled = set()
        self.hits = {}
        self.last_number = 0
        self.index = {item.key: i for i, item in enumerate(trace.instructions)}
        self.cursor = 0
        self.stage = "schedule"
        self._orders = {}
        self.lane = 0
        self.bookmarks = {}
        self._dispatches = {}
        for event in trace.launches:
            owner = event.core, event.warp
            self._dispatches.setdefault(owner, []).append(event.line)

    @property
    def item(self):
        return self.trace.instructions[self.cursor]

    @property
    def packet(self):
        return self.item.stage(self.stage)[-1]

    @property
    def line(self):
        packet = self.packet
        end = packet.line
        if self.stage == "commit":
            for register in self.item.registers:
                if self.item.commit_for(register) is packet:
                    end = max(end, register.line)
        return end

    @property
    def cycle(self):
        return self.packet.cycle

    def _stop(self, reason, number=None):
        return Stop(str(self.item.key), reason, self.stage, self.line, self.cycle, number)

    def _go(self, target, stage, reason, number=None):
        require(stage in STAGES, "invalid pipeline stage")
        require(target.stage(stage), f"{target.key} has no {stage} packet")
        self.cursor = self.index[target.key]
        self.stage = stage
        if self.lane >= target.width:
            self.lane = 0
        return self._stop(reason, number)

    def seek(self, key, *, stage="schedule"):
        return self._go(self.trace.get(key), stage, "selected")

    def focus(self, core, warp, *, lane=0):
        stream = self.trace.warps.get((core, warp))
        require(stream and 0 <= lane < stream[0].width, "invalid warp focus")
        self.lane = lane
        candidate = min(stream, key=lambda item: (abs(item.start - self.cycle), item.start))
        return self._go(candidate, "schedule", "warp")

    def at_cycle(self, cycle, *, stage="schedule", before=False):
        require(cycle >= 0 and stage in STAGES, "invalid cycle selection")
        if stage not in self._orders:
            entries = sorted((packet.cycle, packet.line, index)
                             for index, item in enumerate(self.trace.instructions)
                             for packet in item.stage(stage)[-1:])
            self._orders[stage] = entries
        entries = self._orders[stage]
        position = (bisect_right(entries, (cycle, float("inf"))) - 1
                    if before else bisect_left(entries, (cycle,)))
        require(0 <= position < len(entries), "no event at or beyond requested cycle")
        return self._go(self.trace.instructions[entries[position][2]], stage, "cycle")

    def step(self, count=1, *, all_warps=False, stage="schedule", lane_only=False):
        require(stage in STAGES, "invalid stage")
        require(type(count) is int and count != 0, "nonzero step count required")
        stream = self.trace.instructions if all_warps else self.trace.warps[self.item.owner]
        here = self.cursor if all_warps else self.item.key.sequence
        direction = 1 if count > 0 else -1
        remaining = abs(count)
        while remaining:
            here += direction
            require(0 <= here < len(stream), "end of trace")
            entry = stream[here]
            if lane_only and not entry.mask & (1 << self.lane):
                continue
            if not entry.stage(stage):
                continue
            remaining -= 1
        return self._go(stream[here], stage, "step")

    def step_source(self, *, reverse=False, over=False):
        require(self.symbols, "source step requires an ELF image")
        base = self.symbols.frame(self.item.pc)
        require(base.source, "current instruction has no source line")
        stream = self.trace.warps[self.item.owner]
        delta = -1 if reverse else 1
        i = self.item.key.sequence + delta
        while 0 <= i < len(stream):
            entry = stream[i]
            frame = self.symbols.frame(entry.pc)
            i += delta
            if not frame.source or (over and frame.symbol != base.symbol):
                continue
            if (frame.source, frame.line) != (base.source, base.line):
                return self._go(entry, "schedule", "source")
        raise DebugError("no further mapped line in this warp")

    def bookmark(self, name):
        require(0 < len(name) <= 128, "invalid bookmark")
        self.bookmarks[name] = (self.item.key, self.stage, self.lane)

    def restore(self, name):
        require(name in self.bookmarks, "unknown bookmark")
        key, stage, lane = self.bookmarks[name]
        self.lane = lane
        return self.seek(key, stage=stage)

    def add(self, selection=None, *, location=None, conditions=(), ignore=0, temporary=False):
        require(type(ignore) is int and ignore >= 0, "invalid ignore count")
        require(len(self.breakpoints) < 1024, "breakpoint budget exceeded")
        if location is not None:
            if self.symbols:
                addresses = self.symbols.breakpoints(location)
            else:
                require(type(location) is int, "symbolic breakpoints require an image")
                addresses = (location,)
            require(selection is None, "supply selection or location")
            selection = Selection(pc=frozenset(addresses))
        require(isinstance(selection, Selection), "a selection is required")
        self.last_number += 1
        predicates = tuple(item if isinstance(item, Test) else Test.parse(item) for item in conditions)
        record = Breakpoint(self.last_number, selection, predicates, ignore, temporary)
        self.breakpoints[record.number] = record
        self.hits[record.number] = 0
        return record.number

    def remove(self, number):
        require(number in self.breakpoints, "unknown breakpoint")
        del self.breakpoints[number]
        del self.hits[number]
        self.disabled.discard(number)

    def enable(self, number, enabled=True):
        require(number in self.breakpoints, "unknown breakpoint")
        if enabled:
            self.disabled.discard(number)
        else:
            self.disabled.add(number)

    def resume(self, *, reverse=False, this_warp=False, include=False):
        points = [p for p in self.breakpoints.values() if p.number not in self.disabled]
        require(points, "no enabled breakpoints")
        direction = -1 if reverse else 1
        i = self.cursor if include else self.cursor + direction
        owner = self.item.owner
        while 0 <= i < len(self.trace.instructions):
            item = self.trace.instructions[i]
            i += direction
            if this_warp and owner != item.owner:
                continue
            hit = None
            for point in points:
                if point.accepts(item):
                    self.hits[point.number] += 1
                    if hit is None and self.hits[point.number] > point.ignore:
                        hit = point
            if hit:
                if hit.temporary:
                    self.remove(hit.number)
                stage = "commit" if hit.selection.writes and item.commits else "schedule"
                return self._go(item, stage, "breakpoint", hit.number)
        raise DebugError("no further breakpoint hit")

    @lru_cache(maxsize=8)
    def _bank(self, core, warp, dispatch):
        return Bank(self.trace, core, warp, dispatch=dispatch)

    @property
    def bank(self):
        launch = self.item.launch
        index = 0
        if launch:
            index = bisect_left(self._dispatches[self.item.owner], launch.line)
        return self._bank(*self.item.owner, index)

    def registers(self, names=None, *, all_lanes=False, kind="hex", bits=None):
        width = bits or (self.symbols.image.bits if self.symbols else 64)
        return self.bank.snapshot(names, mask=None if all_lanes else 1 << self.lane,
                                  line=self.line, kind=kind, bits=width)

    def context(self, radius=3):
        require(0 <= radius <= 128, "invalid listing radius")
        stream = self.trace.warps[self.item.owner]
        start = max(0, self.item.key.sequence - radius)
        stop = self.item.key.sequence + radius + 1
        for candidate in stream[start:stop]:
            yield {"selected": candidate is self.item, **describe(candidate, self.symbols)}

    def inspect(self):
        return {"cursor": asdict(self._stop("current")), "lane": self.lane,
                "instruction": describe(self.item, self.symbols, detail=True)}
