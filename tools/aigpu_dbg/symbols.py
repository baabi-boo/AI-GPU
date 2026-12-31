# SPDX-License-Identifier: Apache-2.0
"""Symbolic breakpoints, source lookup and annotated hotspot reports."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from functools import cached_property, lru_cache
from pathlib import Path, PurePosixPath

from .binary import DebugError, read_bytes, require
from .elf import Image
from .line_table import Lines


@dataclass(frozen=True, slots=True)
class Frame:
    address: int
    symbol: str | None
    displacement: int | None
    section: str | None
    source: str | None
    line: int | None
    column: int | None
    discriminator: int | None

    def describe(self):
        site = self.symbol or f"0x{self.address:x}"
        if self.displacement:
            site += f"+0x{self.displacement:x}"
        if self.source:
            site += f" at {self.source}:{self.line}"
            if self.column:
                site += f":{self.column}"
        return site


@dataclass(frozen=True, slots=True)
class SourceLine:
    file: str
    number: int
    text: str
    current: bool


class SourceMap:
    """Read only explicitly mapped source trees, never an ELF-supplied absolute path."""

    def __init__(self, mappings):
        roots = []
        for original, local in mappings:
            require(original, "empty source prefix")
            path = Path(local).resolve(strict=True)
            require(path.is_dir(), f"source root is not a directory: {path}")
            roots.append((PurePosixPath(original), path))
        self.mappings = sorted(roots, key=lambda pair: -len(pair[0].parts))

    def translate(self, name):
        source = PurePosixPath(name)
        require(".." not in source.parts, "source path contains a parent component")
        for prefix, target in self.mappings:
            if source.is_relative_to(prefix):
                path = (target / source.relative_to(prefix)).resolve()
                require(path.is_relative_to(target), "resolved file is outside source root")
                require(path.is_file(), f"source file not found: {path}")
                return path
        raise DebugError(f"no source mapping for {name!r}")

    @lru_cache(maxsize=8)
    def _read(self, name):
        path = self.translate(name)
        return read_bytes(path, 4 << 20).decode("utf-8", "replace").splitlines()

    def excerpt(self, frame, *, context=3):
        require(0 <= context <= 100, "invalid context radius")
        require(frame.source and frame.line, "no line information for address")
        lines = self._read(frame.source)
        require(1 <= frame.line <= len(lines), "debug source line outside current file")
        for number in range(max(1, frame.line - context), min(len(lines), frame.line + context) + 1):
            yield SourceLine(frame.source, number, lines[number - 1], number == frame.line)


class Symbols:
    def __init__(self, image):
        self.image = image
        self._frames = {}

    @classmethod
    def open(cls, path, *, bias=0):
        return cls(Image.open(path, bias=bias))

    @cached_property
    def lines(self):
        return Lines(self.image)

    def frame(self, address):
        pc = self.image.resolve(address)
        if pc in self._frames:
            return self._frames[pc]
        symbol = self.image.locate(pc)
        section = min(self.image.section_map.at(pc), key=lambda s: s.size, default=None)
        position = self.lines.lookup(pc)
        result = Frame(pc, symbol.name if symbol else None, pc - symbol.address if symbol else None,
                       section.value.name if section else None, position.file if position else None,
                       position.line if position else None, position.column if position else None,
                       position.discriminator if position else None)
        if len(self._frames) < 1 << 18:
            self._frames[pc] = result
        return result

    def breakpoints(self, expression, *, statements_only=False):
        if isinstance(expression, str) and expression not in self.image.names:
            filename, colon, number = expression.rpartition(":")
            if colon and number.isdecimal():
                require(len(number) < 12, "line number too long")
                rows = self.lines.find(filename, int(number), statements_only=statements_only)
                addresses = sorted({row.start for row in rows})
                require(addresses, f"no executable lines at {expression}")
                return tuple(addresses)
        return (self.image.resolve(expression),)

    def describe(self):
        image = self.image
        return {"path": str(image.path) if image.path else None, "bits": image.bits,
                "entry": image.entry, "bias": image.bias, "flags": image.flags,
                "build_id": image.build_id, "sha256": image.digest,
                "functions": sum(s.function for s in image.symbols),
                "symbol_count": len(image.symbols), "section_count": len(image.sections),
                "load_segments": [{**asdict(s), "permissions": s.permissions} for s in image.loads],
                "line_units": [{"offset": u.offset, "version": u.version, "rows": u.row_count,
                                "files": len(u.files) - int(u.version < 5),
                                "low": u.low, "high": u.high} for u in self.lines.units]}

    def resolve_many(self, queries):
        for query in queries:
            for address in self.breakpoints(query):
                yield self.frame(address)

    def instructions(self, first, *, count=16):
        require(0 < count <= 65536, "instruction count is out of range")
        address = self.image.resolve(first)
        require(address % 2 == 0, "misaligned RISC-V program counter")
        executable = [it for it in self.image.section_map.at(address) if it.value.executable]
        has_code = any(section.allocated and section.executable for section in self.image.sections)
        require(not has_code or executable, "address is not in an executable section")
        stop = min((s.stop for s in executable), default=self.image.limit)
        for _ in range(count):
            if address >= stop:
                return
            if not self.image.executable.contains(address, 2):
                if _ == 0:
                    raise DebugError(f"no executable memory at 0x{address:x}")
                return
            half = int.from_bytes(self.image.read(address, 2, permissions=1), "little")
            width = 2 if half & 3 != 3 else 4
            require(half & 31 != 31, "RISC-V instructions longer than 32 bits are unsupported")
            require(address + width <= stop, "truncated instruction at section boundary")
            raw = self.image.read(address, width, permissions=1)
            yield {"frame": asdict(self.frame(address)), "width": width,
                   "code": int.from_bytes(raw, "little"), "bytes": raw.hex()}
            address += width


def hotspots(trace, symbols=None, *, group="pc"):
    require(group in ("pc", "line", "function"), "invalid hotspot grouping")
    require(symbols or group == "pc", "source grouping needs a kernel image")
    buckets = {}
    for item in trace.instructions:
        frame = symbols.frame(item.pc) if symbols else None
        key = f"0x{item.pc:x}"
        if group == "line" and frame.source:
            key = f"{frame.source}:{frame.line}"
        elif group == "function" and frame.symbol:
            key = frame.symbol
        if key not in buckets:
            buckets[key] = {
                "location": key,
                "frame": asdict(frame) if frame else None,
                "assembly": item.assembly if group == "pc" else None,
                "instructions": 0, "completed": 0, "active_lanes": 0,
                "lane_slots": 0, "sum_latency": 0, "max_latency": 0,
                "slowest": None, "memory_requests": 0,
            }
        bucket = buckets[key]
        bucket["instructions"] += 1
        bucket["active_lanes"] += item.mask.bit_count()
        bucket["lane_slots"] += item.width
        bucket["memory_requests"] += len(item.requests)
        latency = item.latency
        if latency is not None:
            bucket["completed"] += 1
            bucket["sum_latency"] += latency
            if latency > bucket["max_latency"] or bucket["slowest"] is None:
                bucket["max_latency"] = latency
                bucket["slowest"] = str(item.key)
    for entry in buckets.values():
        entry["mean_latency"] = (entry["sum_latency"] / entry["completed"]
                                 if entry["completed"] else None)
        entry["lane_utilization"] = entry["active_lanes"] / entry["lane_slots"]
    return sorted(buckets.values(), key=lambda obj: (-obj["sum_latency"], obj["location"]))


def stage_costs(trace):
    totals = defaultdict(Counter)
    worst = {}
    for item in trace.instructions:
        for start, end, latency in item.intervals():
            key = item.unit, start, end
            record = totals[key]
            record["occurrences"] += 1
            record["elapsed"] += latency
            if key not in worst or latency > worst[key][0]:
                worst[key] = latency, str(item.key)
    for (unit, start, end), record in sorted(totals.items()):
        latency, key = worst[unit, start, end]
        yield {"unit": unit, "from": start, "to": end,
               "mean": record["elapsed"] / record["occurrences"],
               "longest": latency, "example": key, **record}
