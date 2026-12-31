# SPDX-License-Identifier: Apache-2.0
"""Lane-wise register history from observable SimX writeback and operand samples."""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
import math
import re
import struct

from .binary import DebugError, require
from .simx import lanes

ABI_INTEGER = (
    "zero", "ra", "sp", "gp", "tp", "t0", "t1", "t2", "s0", "s1",
    "a0", "a1", "a2", "a3", "a4", "a5", "a6", "a7",
    "s2", "s3", "s4", "s5", "s6", "s7", "s8", "s9", "s10", "s11",
    "t3", "t4", "t5", "t6",
)
ABI_FLOAT = (
    "ft0", "ft1", "ft2", "ft3", "ft4", "ft5", "ft6", "ft7", "fs0", "fs1",
    "fa0", "fa1", "fa2", "fa3", "fa4", "fa5", "fa6", "fa7",
    "fs2", "fs3", "fs4", "fs5", "fs6", "fs7", "fs8", "fs9", "fs10", "fs11",
    "ft8", "ft9", "ft10", "ft11",
)
ALIASES = {name: f"x{i}" for i, name in enumerate(ABI_INTEGER)}
ALIASES.update({name: f"f{i}" for i, name in enumerate(ABI_FLOAT)})
ALIASES["fp"] = "x8"
REGISTER = re.compile(r"([xf])([0-9]{1,3})\Z")
NUMERIC = re.compile(r"([ui])(8|16|32|64)\Z")


def canonical(name):
    key = name.lower().lstrip("$")
    key = ALIASES.get(key, key)
    match = REGISTER.fullmatch(key)
    require(match, f"unknown register {name!r}")
    number = int(match[2])
    require(number <= 255, "register number exceeds 255")
    return f"{match[1]}{number}"


def abi_name(name):
    name = canonical(name)
    index = int(name[1:])
    group = ABI_INTEGER if name[0] == "x" else ABI_FLOAT
    return group[index] if index < len(group) else name


def float_bits(value, kind):
    if kind == "bf16":
        return struct.unpack("<f", struct.pack("<I", (value & 0xffff) << 16))[0]
    fmt = {"f16": "e", "f32": "f", "f64": "d"}.get(kind)
    require(fmt, f"invalid floating-point type {kind!r}")
    size = struct.calcsize(fmt)
    return struct.unpack("<" + fmt, (value & ((1 << (8 * size)) - 1)).to_bytes(size, "little"))[0]


def width_of(kind):
    if kind in ("bf16", "f16"):
        return 16
    if kind in ("f32", "f64"):
        return int(kind[1:])
    if match := NUMERIC.fullmatch(kind):
        return int(match[2])
    raise DebugError(f"unknown scalar interpretation {kind!r}")


def scalar(value, kind):
    width = width_of(kind)
    value &= (1 << width) - 1
    if kind[0] == "u":
        return value
    if kind[0] == "i":
        return value - (1 << width) if value >> (width - 1) else value
    return float_bits(value, kind)


def finite_text(value):
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "-Inf" if value < 0 else "+Inf"
    return value


def interpret(value, kind, *, bits=64):
    if value is None:
        return None
    require(bits in (8, 16, 32, 64), "invalid register width")
    if kind == "hex":
        return f"0x{value:0{bits // 4}x}"
    packed = kind.endswith("[]")
    base = kind[:-2] if packed else kind
    width = width_of(base)
    require(width <= bits, f"{kind} does not fit in {bits} bits")
    if not packed:
        return finite_text(scalar(value, base))
    return [finite_text(scalar(value >> pos, base)) for pos in range(0, bits, width)]


@dataclass(frozen=True, slots=True)
class Observation:
    line: int
    cycle: int | None
    value: int
    key: str
    uuid: int
    role: str
    pc: int


class History:
    def __init__(self, observations):
        self.samples = tuple(sorted(observations, key=lambda sample: sample.line))
        self.lines = tuple(sample.line for sample in self.samples)

    def at(self, line):
        pos = bisect_right(self.lines, line) - 1
        return self.samples[pos] if pos >= 0 else None

    def between(self, first, last):
        begin = bisect_right(self.lines, first - 1)
        end = bisect_right(self.lines, last)
        return self.samples[begin:end]

    def changes(self):
        previous = None
        for sample in self.samples:
            if sample.value != previous:
                yield sample
                previous = sample.value


class Bank:
    """Track one dispatch lifetime. Values are samples, not reconstructed missing writes."""

    def __init__(self, trace, core, warp, *, dispatch=-1):
        self.owner = core, warp
        self.stream = trace.warps.get(self.owner, ())
        require(self.stream, f"warp {core}/{warp} absent")
        starts = [event for event in trace.launches if (event.core, event.warp) == self.owner]
        if starts:
            if dispatch < 0:
                dispatch += len(starts)
            require(0 <= dispatch < len(starts), "dispatch index out of range")
            lo = starts[dispatch].line
            hi = starts[dispatch + 1].line if dispatch + 1 < len(starts) else 1 << 64
            self.stream = tuple(item for item in self.stream if lo <= item.scheduled.line < hi)
            self.dispatch = starts[dispatch]
        else:
            require(dispatch in (-1, 0), "no dispatch identities in trace")
            self.dispatch = None
        require(self.stream, "no instructions in dispatch")
        self.width = self.stream[0].width
        writes = defaultdict(list)
        reads = defaultdict(list)
        timeline = []
        for item in self.stream:
            require(item.width == self.width, "warp width changed within dispatch")
            for packet in item.packets:
                timeline.append((packet.cycle, packet.line))
            for event in item.registers:
                commit = item.commit_for(event)
                cycle = commit.cycle if commit else None
                if cycle is not None:
                    timeline.append((cycle, event.line))
                table = writes if event.destination else reads
                for lane, value in enumerate(event.values):
                    if value is None:
                        continue
                    if event.name == "x0":
                        require(value == 0 or event.destination, "nonzero architectural x0 source")
                        continue
                    observation = Observation(event.line, cycle, value, str(item.key), event.uuid,
                                              event.role, item.pc)
                    table[event.name, lane].append(observation)
        timeline.sort()
        self.cycles = tuple(t for t, _ in timeline)
        self.lines = tuple(line for _, line in timeline)
        self.writes = {k: History(v) for k, v in writes.items()}
        self.reads = {k: History(v) for k, v in reads.items()}

    @property
    def names(self):
        keys = self.writes.keys() | self.reads.keys()
        return sorted({name for name, _ in keys} | {"x0"}, key=lambda n: (n[0], int(n[1:])))

    def line_at(self, cycle):
        require(cycle >= 0, "negative cycle")
        i = bisect_right(self.cycles, cycle)
        return self.lines[i - 1] if i else 0

    def history(self, name, lane, *, writes=True):
        require(0 <= lane < self.width, "invalid lane")
        table = self.writes if writes else self.reads
        return table.get((canonical(name), lane)) or History(())

    def sample(self, name, lane, *, line=None, cycle=None, include_reads=False):
        require(line is None or cycle is None, "choose line or cycle")
        require(0 <= lane < self.width, "lane outside warp")
        if cycle is not None:
            line = self.line_at(cycle)
        if line is None:
            line = 1 << 64
        name = canonical(name)
        if name == "x0":
            return Observation(0, 0, 0, "constant", 0, "constant", 0)
        key = name, lane
        entry = self.writes[key].at(line) if key in self.writes else None
        if include_reads and key in self.reads:
            read = self.reads[key].at(line)
            if read and (not entry or entry.line < read.line):
                entry = read
        return entry

    def snapshot(self, names=None, *, mask=None, kind="hex", bits=64, **position):
        if names is None:
            names = self.names
        if mask is None:
            mask = (1 << self.width) - 1
        require(0 < mask < 1 << self.width, "invalid lane selection")
        rows = []
        for selected in names:
            name = canonical(selected)
            values = []
            for lane in lanes(mask):
                observation = self.sample(name, lane, **position)
                values.append({
                    "lane": lane, "value": interpret(observation.value, kind, bits=bits)
                    if observation else None,
                    "writer": observation.key if observation else None,
                    "role": observation.role if observation else None,
                    "line": observation.line if observation else None,
                })
            rows.append({"register": name, "abi": abi_name(name), "values": values})
        return rows

    def watch(self, name, *, mask=None, first=0, last=None):
        name = canonical(name)
        last = last if last is not None else 1 << 64
        require(0 <= first <= last, "invalid watch range")
        if mask is None:
            mask = (1 << self.width) - 1
        require(0 < mask < 1 << self.width, "invalid watch lanes")
        events = []
        for lane in lanes(mask):
            history = self.history(name, lane)
            previous = history.at(first - 1)
            for entry in history.between(first, last):
                if previous is None or entry.value != previous.value:
                    events.append((entry.line, lane, previous, entry))
                previous = entry
        return sorted(events, key=lambda row: row[:2])

    def dependencies(self, item, lane, *, max_depth=8, max_edges=512):
        """Backward slice through observed same-lane register values, stopping at loads."""
        require(item.owner == self.owner and 0 <= lane < self.width, "wrong bank or lane")
        require(0 <= max_depth <= 64 and 1 <= max_edges <= 65536, "slice limit out of range")
        lookup = {str(i.key): i for i in self.stream}
        require(str(item.key) in lookup, "item outside bank dispatch")
        pending = [(item, lane, 0)]
        seen = set()
        count = 0
        while pending and count < max_edges:
            current, current_lane, depth = pending.pop()
            if (current.key, current_lane) in seen or depth >= max_depth:
                continue
            seen.add((current.key, current_lane))
            for event in current.registers:
                if event.destination:
                    continue
                source_lane = current_lane
                if current.mnemonic == "WGATHER" and current.fetch is not None:
                    slot = current.fetch.code >> 25 & 3
                    wanted = (current_lane - slot) % 4
                    if not wanted or event.role != f"Src{wanted - 1}":
                        continue
                    source_lane = current_lane & ~3 | slot
                    if not current.mask & (1 << source_lane):
                        source_lane = current.mask.bit_length() - 1
                if not 0 <= source_lane < self.width:
                    continue
                value = event.values[source_lane]
                if value is None:
                    continue
                source = self.sample(event.name, source_lane, line=event.line - 1)
                verified = source is not None and source.value == value
                yield {"target": str(current.key), "lane": current_lane, "register": event.name,
                       "source_lane": source_lane, "observed": value, "depth": depth,
                       "writer": source.key if verified else None,
                       "matches_last_write": verified}
                count += 1
                if count >= max_edges:
                    return
                if verified and source.key in lookup:
                    pending.append((lookup[source.key], source_lane, depth + 1))
