# SPDX-License-Identifier: Apache-2.0
"""Correlate trace records into dynamic instructions without counting split commits twice."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import cached_property
from statistics import median

from .binary import DebugError, require
from .simx import (
    Fetch, InstructionText, Launch, Memory, Packet, Register, Result, STAGES,
    Transfer, WarpState, lanes, read_trace, records,
)


@dataclass(frozen=True, order=True, slots=True)
class Key:
    core: int
    warp: int
    sequence: int

    def __str__(self):
        return f"{self.core}/{self.warp}/{self.sequence}"


@dataclass(frozen=True, slots=True)
class Issue:
    line: int
    reason: str
    uuid: int | None = None


@dataclass(slots=True)
class Instruction:
    key: Key
    launch: Launch | None
    scheduled: Packet
    fetch: Fetch | None = None
    text: list[InstructionText] = field(default_factory=list)
    packets: list[Packet] = field(default_factory=list)
    registers: list[Register] = field(default_factory=list)
    requests: list[Memory] = field(default_factory=list)

    @property
    def uuid(self):
        return self.scheduled.uuid

    @property
    def pc(self):
        return self.scheduled.pc

    @property
    def mask(self):
        return self.scheduled.mask

    @property
    def width(self):
        return self.scheduled.width

    @property
    def assembly(self):
        if not self.text:
            return ""
        return " | ".join(t.assembly for t in self.text)

    @property
    def mnemonic(self):
        return self.text[0].mnemonic if self.text else "?"

    @property
    def core(self):
        return self.key.core

    @property
    def warp(self):
        return self.key.warp

    @property
    def cta(self):
        return self.scheduled.cta

    @property
    def owner(self):
        return self.scheduled.owner

    @property
    def start(self):
        return self.scheduled.cycle

    def stage(self, stage):
        return tuple(p for p in self.packets if p.stage == stage)

    @property
    def commits(self):
        return self.stage("commit")

    @property
    def committed_mask(self):
        mask = 0
        for packet in self.commits:
            mask |= packet.mask
        return mask

    @property
    def complete(self):
        if self.mnemonic == "WGATHER" and self.fetch:
            # Every non-source lane in the group of four is written, even
            # for partial warps. The source value is preserved in place.
            source = self.fetch.code >> 25 & 3
            target = sum(1 << lane for lane in range(self.width) if lane % 4 != source)
            return bool(self.commits) and self.committed_mask == target
        return bool(self.commits) and self.committed_mask & self.mask == self.mask

    @property
    def finish(self):
        return max((p.cycle for p in self.commits), default=None)

    @property
    def latency(self):
        return self.finish - self.start if self.complete else None

    @property
    def unit(self):
        return next((p.unit for p in reversed(self.packets) if p.stage != "schedule"), "?")

    @property
    def destination_names(self):
        return tuple(dict.fromkeys(r.name for r in self.registers if r.destination))

    @property
    def source_names(self):
        return tuple(dict.fromkeys(r.name for r in self.registers if not r.destination))

    def moments(self):
        by_stage = {}
        for packet in self.packets:
            old = by_stage.get(packet.stage)
            if old is None or (packet.cycle > old if packet.stage == "commit" else packet.cycle < old):
                by_stage[packet.stage] = packet.cycle
        return by_stage

    def intervals(self):
        moments = self.moments()
        previous = None
        for stage in STAGES:
            if stage in moments:
                if previous is not None:
                    yield previous, stage, moments[stage] - moments[previous]
                previous = stage

    def value(self, name, lane, *, write=True):
        require(0 <= lane < self.width, "lane outside warp")
        for event in reversed(self.registers):
            if event.name == name and event.destination == write:
                value = event.values[lane]
                if value is not None:
                    return value
        return None

    def commit_for(self, register):
        if not register.destination:
            return None
        for packet in reversed(self.packets):
            if (packet.stage == "commit" and packet.line < register.line
                    and packet.destination == register.name and packet.mask == register.mask):
                return packet
        return None

    def summary(self):
        return {
            "key": str(self.key), "uuid": self.uuid, "pc": self.pc, "cta": self.cta,
            "block": self.launch.block if self.launch else None, "width": self.width,
            "active": self.mask, "committed": self.committed_mask,
            "complete": self.complete, "assembly": self.assembly, "unit": self.unit,
            "code": self.fetch.code if self.fetch else None, "latency": self.latency,
            "stages": self.moments(), "packets": len(self.commits),
            "trace_line": self.scheduled.line,
        }


@dataclass(frozen=True, slots=True)
class Summary:
    count: int
    completed: int
    active_lanes: int
    slots: int
    first_cycle: int
    last_cycle: int
    mean_latency: float | None
    median_latency: float | None
    maximum_latency: int | None

    @property
    def occupancy(self):
        return self.active_lanes / self.slots if self.slots else None

    @classmethod
    def collect(cls, instructions):
        first = last = None
        count = active = slots = 0
        latency = []
        for instruction in instructions:
            count += 1
            active += instruction.mask.bit_count()
            slots += instruction.width
            first = instruction.start if first is None else min(first, instruction.start)
            stop = instruction.packets[-1].cycle
            last = stop if last is None else max(last, stop)
            duration = instruction.latency
            if duration is not None:
                latency.append(duration)
        return cls(count, len(latency), active, slots, first or 0, last or 0,
                   sum(latency) / len(latency) if latency else None,
                   median(latency) if latency else None, max(latency, default=None))


class Trace:
    """One launch sequence. Event lines, cycles and warp ordinals are separate axes."""

    def __init__(self, events, *, strict=False):
        self.instructions = []
        self.warps = defaultdict(list)
        self.by_uuid = defaultdict(list)
        self.issues = []
        self.transfers = []
        self.results = []
        self.states = []
        self.launches = []
        self.strict = strict
        self.first_cycle = self.last_cycle = None
        latest = {}
        current = {}
        for event in events:
            if event.cycle is not None:
                if self.first_cycle is None:
                    self.first_cycle = event.cycle
                self.last_cycle = max(self.last_cycle or 0, event.cycle)
            if isinstance(event, Launch):
                self.launches.append(event)
                current[event.core, event.warp] = event
            elif isinstance(event, WarpState):
                self.states.append(event)
            elif isinstance(event, Transfer):
                self.transfers.append(event)
            elif isinstance(event, Result):
                self.results.append(event)
            elif isinstance(event, Packet) and event.stage == "schedule":
                old = latest.get(event.uuid)
                if old and not old.complete:
                    self._warn(event, "reused UUID before previous commit")
                stream = self.warps[event.owner]
                key = Key(event.core, event.warp, len(stream))
                launch = current.get(event.owner)
                if launch and launch.cta != event.cta:
                    self._warn(event, "scheduled CTA differs from dispatch")
                    launch = None
                item = Instruction(key, launch, event, packets=[event])
                stream.append(item)
                self.by_uuid[event.uuid].append(item)
                self.instructions.append(item)
                latest[event.uuid] = item
            else:
                item = latest.get(event.uuid)
                if item is None:
                    self._warn(event, f"orphan {type(event).__name__}")
                    continue
                self._attach(item, event)
        require(self.instructions, "no scheduled instructions, capture with SimX --debug=3")
        self.instructions = tuple(self.instructions)
        self.warps = {owner: tuple(stream) for owner, stream in self.warps.items()}
        self.by_uuid = {uuid: tuple(occurrences) for uuid, occurrences in self.by_uuid.items()}

    @classmethod
    def open(cls, path, **kwargs):
        return cls(read_trace(path), **kwargs)

    @classmethod
    def parse(cls, text, **kwargs):
        return cls(records(text.splitlines()), **kwargs)

    def _warn(self, event, reason):
        if self.strict:
            raise DebugError(f"trace line {event.line}: {reason}")
        self.issues.append(Issue(event.line, reason, getattr(event, "uuid", None)))

    def _attach(self, item, event):
        if isinstance(event, (Packet, Fetch)):
            if event.pc != item.pc or (event.core, event.warp) != item.owner:
                self._warn(event, "instruction identity changed after schedule")
                return
            if event.mask & ~item.mask and item.mnemonic != "WGATHER":
                self._warn(event, "packet activates unscheduled lanes")
        if isinstance(event, Packet):
            if event.cycle < item.start:
                self._warn(event, "packet precedes schedule")
            if event.width != item.width:
                self._warn(event, "thread width changed")
            item.packets.append(event)
        elif isinstance(event, Fetch):
            if item.fetch and item.fetch.code != event.code:
                self._warn(event, "conflicting fetch words")
            item.fetch = event
        elif isinstance(event, InstructionText):
            item.text.append(event)
        elif isinstance(event, Register):
            if len(event.values) != item.width:
                self._warn(event, "register width differs from warp")
                return
            if event.destination and item.commit_for(event) is None:
                self._warn(event, "destination has no matching commit")
                return
            item.registers.append(event)
        elif isinstance(event, Memory):
            if event.core != item.core:
                self._warn(event, "memory request from a different core")
                return
            item.requests.append(event)

    def get(self, key):
        if isinstance(key, str):
            parts = key.split("/")
            require(len(parts) == 3 and all(x.isdecimal() and len(x) <= 20 for x in parts),
                    "instruction key must be core/warp/sequence")
            key = Key(*(int(x) for x in parts))
        stream = self.warps.get((key.core, key.warp), ())
        require(0 <= key.sequence < len(stream), f"no instruction {key}")
        return stream[key.sequence]

    def unique(self, uuid):
        candidates = self.by_uuid.get(uuid, ())
        require(len(candidates) == 1, f"unknown or ambiguous UUID {uuid}")
        return candidates[0]

    @cached_property
    def by_pc(self):
        lookup = defaultdict(list)
        for item in self.instructions:
            lookup[item.pc].append(item)
        return dict(lookup)

    @cached_property
    def summary(self):
        return Summary.collect(self.instructions)

    @cached_property
    def counts(self):
        return Counter(item.mnemonic for item in self.instructions)

    @property
    def passed(self):
        status = [entry.status for entry in self.results if entry.status != "perf"]
        return None if not status else all(s == "PASSED" for s in status)

    def stalled(self, limit=10):
        require(limit > 0, "stall limit must be positive")
        active = (item for item in self.instructions if not item.complete)
        return sorted(active, key=lambda item: (item.packets[-1].cycle, item.key))[:limit]

    def validate_image(self, image, *, strict=False):
        """Compare fetch words to executable bytes, independent of source debug information."""
        discrepancies = []
        checked = set()
        for item in self.instructions:
            if item.fetch is None:
                continue
            pair = item.pc, item.fetch.code
            if pair in checked:
                continue
            checked.add(pair)
            try:
                half = int.from_bytes(image.read(item.pc, 2, permissions=1), "little")
                size = 2 if half & 3 != 3 else 4
                word = int.from_bytes(image.read(item.pc, size, permissions=1), "little")
                if word != item.fetch.code & ((1 << (size * 8)) - 1):
                    raise DebugError(f"expected 0x{word:x}, fetched 0x{item.fetch.code:x}")
            except DebugError as exc:
                discrepancies.append(Issue(item.fetch.line, f"0x{item.pc:x}: {exc}", item.uuid))
        if strict:
            require(checked, "trace contains no fetch words")
            if discrepancies:
                raise DebugError(discrepancies[0].reason)
        return len(checked), tuple(discrepancies)

    def memory(self, start, stop):
        require(0 <= start < stop, "invalid address range")
        for item in self.instructions:
            for request in item.requests:
                hits = tuple(i for i in lanes(request.mask) if start <= request.addresses[i] < stop)
                if hits:
                    yield item, request, hits

    def group(self, mode):
        selectors = {
            "pc": lambda item: f"0x{item.pc:x}",
            "core": lambda item: str(item.core),
            "warp": lambda item: f"{item.core}/{item.warp}",
            "operation": lambda item: item.mnemonic,
            "unit": lambda item: item.unit,
            "cta": lambda item: f"{item.core}/{item.cta}",
        }
        require(mode in selectors, f"unknown group {mode!r}")
        groups = defaultdict(list)
        for item in self.instructions:
            groups[selectors[mode](item)].append(item)
        return {key: Summary.collect(group) for key, group in groups.items()}
