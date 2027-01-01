# SPDX-License-Identifier: Apache-2.0
"""Compare SimX runs in warp issue order, without assuming global commit order."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from .binary import require
from .simx import STAGES, lanes


@dataclass(frozen=True, slots=True)
class Options:
    timing: bool = False
    compare_sources: bool = True
    compare_fetch: bool = True
    compare_memory: bool = True
    compare_uuid: bool = False
    compare_packets: bool = False
    compare_result: bool = True
    cycle_slack: int = 0
    resync: int = 16
    context: int = 2
    limit: int = 32
    left_bias: int = 0
    right_bias: int = 0

    def __post_init__(self):
        require(0 <= self.resync <= 256, "resync must be between 0 and 256 instructions")
        require(0 <= self.context <= 64, "context must be between 0 and 64 instructions")
        require(1 <= self.limit <= 10000, "difference limit out of range")
        require(self.cycle_slack >= 0, "negative timing tolerance")
        require(self.left_bias >= 0 and self.right_bias >= 0, "negative image bias")


@dataclass(frozen=True, slots=True)
class Delta:
    field: str
    left: Any
    right: Any
    lane: int | None = None
    register: str | None = None


@dataclass(frozen=True, slots=True)
class Spot:
    key: str
    line: int
    pc: int
    cycle: int
    assembly: str

    @classmethod
    def from_item(cls, item):
        if item is None:
            return None
        return cls(str(item.key), item.scheduled.line, item.pc, item.start, item.assembly)


@dataclass(frozen=True, slots=True)
class Difference:
    left: Spot | None
    right: Spot | None
    details: tuple[Delta, ...]
    before: tuple[Spot, ...]
    after: tuple[Spot, ...]

    @property
    def order(self):
        sides = [side for side in (self.left, self.right) if side]
        return min(((side.cycle, side.key, side.line) for side in sides),
                   default=(float("inf"), "", 0))


@dataclass(frozen=True, slots=True)
class Comparison:
    matched: int
    examined: int
    different: int
    differences: tuple[Difference, ...]
    results: tuple[Delta, ...]

    @property
    def same(self):
        return not self.different and not self.results

    @property
    def first(self):
        return self.differences[0] if self.differences else None

    def as_record(self):
        return {"same": self.same, "truncated": self.different > len(self.differences),
                **asdict(self)}


def _registers(item, sources):
    result = {}
    for entry in item.registers:
        if not entry.destination and not sources:
            continue
        for lane, value in enumerate(entry.values):
            if value is not None:
                key = entry.role, entry.name, lane
                result.setdefault(key, []).append(value)
    return result


def _accesses(item):
    per_lane = {}
    for request in item.requests:
        for lane in lanes(request.mask):
            per_lane.setdefault(lane, []).append((request.operation, request.addresses[lane]))
    return per_lane


def _stage_deltas(left, right, opts):
    a = left.moments()
    b = right.moments()
    for stage in STAGES:
        x, y = a.get(stage), b.get(stage)
        if x != y and (x is None or y is None or abs(x - y) > opts.cycle_slack):
            yield Delta("cycle." + stage, x, y)


def changes(left, right, opts):
    for name, a, b in (
        ("pc", left.pc - opts.left_bias, right.pc - opts.right_bias),
        ("cta", left.cta, right.cta),
        ("block", left.launch.block if left.launch else None, right.launch.block if right.launch else None),
        ("width", left.width, right.width),
        ("mask", left.mask, right.mask),
        ("commit_mask", left.committed_mask, right.committed_mask),
        ("complete", left.complete, right.complete),
        ("assembly", left.assembly, right.assembly),
        ("unit", left.unit, right.unit),
    ):
        if a != b:
            yield Delta(name, a, b)
    if opts.compare_fetch:
        a = left.fetch.code if left.fetch else None
        b = right.fetch.code if right.fetch else None
        if a != b:
            yield Delta("fetch", a, b)
    if opts.compare_uuid and left.uuid != right.uuid:
        yield Delta("uuid", left.uuid, right.uuid)
    if opts.compare_packets:
        def signature(item):
            return [(p.stage, p.mask, p.writes, p.destination, p.sources) for p in item.packets]
        a, b = signature(left), signature(right)
        if a != b:
            yield Delta("packets", a, b)
    if opts.compare_memory:
        a, b = _accesses(left), _accesses(right)
        for lane in sorted(a.keys() | b.keys()):
            if a.get(lane) != b.get(lane):
                yield Delta("memory", a.get(lane), b.get(lane), lane)
    a = _registers(left, opts.compare_sources)
    b = _registers(right, opts.compare_sources)
    for key in sorted(a.keys() | b.keys()):
        if a.get(key) != b.get(key):
            role, name, lane = key
            yield Delta(role, a.get(key), b.get(key), lane, name)
    if opts.timing:
        yield from _stage_deltas(left, right, opts)


def _anchor(item, bias):
    return item.pc - bias, item.mnemonic, item.cta


def _resync(left, right, i, j, opts):
    """Return the nearest common PC and opcode. Prefer short, balanced gaps."""
    end = min(len(right), j + opts.resync + 1)
    right_first = {}
    for k in range(j, end):
        right_first.setdefault(_anchor(right[k], opts.right_bias), k - j)
    candidates = []
    for k in range(i, min(len(left), i + opts.resync + 1)):
        b = right_first.get(_anchor(left[k], opts.left_bias))
        if b is None:
            continue
        a = k - i
        if a or b:
            candidates.append((a + b, abs(a - b), a, b))
    return min(candidates)[2:] if candidates else (1, 1)


def _pairs(left, right, opts):
    i = j = 0
    while i < len(left) or j < len(right):
        if i == len(left):
            yield None, right[j]
            j += 1
            continue
        if j == len(right):
            yield left[i], None
            i += 1
            continue
        a, b = left[i], right[j]
        if opts.resync and _anchor(a, opts.left_bias) != _anchor(b, opts.right_bias):
            skip_a, skip_b = _resync(left, right, i, j, opts)
            for offset in range(max(skip_a, skip_b)):
                yield (left[i + offset] if offset < skip_a else None,
                       right[j + offset] if offset < skip_b else None)
            i += skip_a
            j += skip_b
        else:
            yield a, b
            i += 1
            j += 1


def _context(stream, item, count):
    index = item.key.sequence
    before = stream[max(0, index - count):index]
    after = stream[index + 1:index + count + 1]
    return tuple(map(Spot.from_item, before)), tuple(map(Spot.from_item, after))


def _result_deltas(left, right, opts):
    if not opts.compare_result:
        return
    statuses = [[s.status for s in t.results if s.status != "perf"] for t in (left, right)]
    if statuses[0] != statuses[1]:
        yield Delta("status", *statuses)
    totals = [[s.instructions for s in t.results if s.status == "perf"] for t in (left, right)]
    if totals[0] != totals[1]:
        yield Delta("instructions", *totals)
    if opts.timing:
        cycles = [[s.cycles for s in t.results if s.status == "perf"] for t in (left, right)]
        if len(cycles[0]) != len(cycles[1]) or any(abs(a - b) > opts.cycle_slack for a, b in zip(*cycles)):
            yield Delta("cycles", *cycles)
    if left.issues or right.issues:
        yield Delta("unresolved_records", len(left.issues), len(right.issues))


def compare(left, right, opts=None):
    opts = opts or Options()
    retained = []
    matched = examined = different = 0
    for owner in sorted(left.warps.keys() | right.warps.keys()):
        base = left.warps.get(owner, ())
        candidate = right.warps.get(owner, ())
        for a, b in _pairs(base, candidate, opts):
            examined += 1
            if a is None or b is None:
                details = (Delta("instruction", a.assembly if a else None, b.assembly if b else None),)
            else:
                details = tuple(changes(a, b, opts))
            if not details:
                matched += 1
                continue
            different += 1
            before, after = _context(base if a else candidate, a or b, opts.context)
            difference = Difference(Spot.from_item(a), Spot.from_item(b), details, before, after)
            retained.append(difference)
            if len(retained) >= 2 * opts.limit:
                retained = sorted(retained, key=lambda d: d.order)[:opts.limit]
    retained.sort(key=lambda d: d.order)
    return Comparison(matched, examined, different, tuple(retained[:opts.limit]),
                      tuple(_result_deltas(left, right, opts)))
