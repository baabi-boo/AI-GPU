# SPDX-License-Identifier: Apache-2.0
"""Streaming decoder for the native SimX text trace and debug records."""

from __future__ import annotations

from dataclasses import dataclass
import gzip
from pathlib import Path
import re
import zlib

from .binary import DebugError, require

MAX_LINE = 1 << 20
MAX_RECORDS = 4000000
MAX_INPUT = 2 << 30
UNSIGNED = re.compile(r"(?:0[xX][0-9a-fA-F]{1,16}|[0-9]{1,20})\Z")
TRACE = re.compile(r"TRACE\s+([0-9]+):\s+(\S+)\s+([a-zA-Z0-9_.@-]+):\s*(.*)")
UID = re.compile(r"^(.*?)\s+\(#([0-9]+)\)$")
REGISTER = re.compile(r"(Src[0-3]|Dest) Reg: ([xf]\d+)=\{(.*)\}")
WARP_UNIT = re.compile(r"(?:.*-)?core(\d+)$")
KEY = re.compile(r"[A-Za-z0-9_.-]+\Z")
PERF = re.compile(r"PERF: instrs=(\d+), cycles=(\d+), IPC=([0-9.]+)")
STAGES = ("schedule", "decode", "issue", "operands", "dispatch", "commit")


def integer(text, name="number", bits=64):
    require(UNSIGNED.fullmatch(text), f"invalid {name} {text!r}")
    value = int(text, 16 if text.lower().startswith("0x") else 10)
    require(value < 1 << bits, f"{name} exceeds {bits} bits")
    return value


def lane_mask(text):
    require(0 < len(text) <= 1024 and not set(text) - {"0", "1"}, "invalid thread mask")
    # BitVector and instr_trace_t print lane zero first.
    return int(text[::-1], 2)


def lanes(mask):
    require(type(mask) is int and mask >= 0, "invalid bit mask")
    while mask:
        low = mask & -mask
        yield low.bit_length() - 1
        mask ^= low


def vector(text):
    tokens = text.split(",")
    require(0 < len(tokens) <= 1024, "invalid vector size")
    return tuple(None if token.strip() in ("-", "", "x") else integer(token.strip(), "lane")
                 for token in tokens)


def split_fields(text):
    """Split at top-level commas while preserving empty addresses inside vectors."""
    start = 0
    closing = []
    pairs = {"{": "}", "[": "]", "(": ")"}
    for i, char in enumerate(text):
        if char in pairs:
            require(len(closing) < 16, "nested fields too deep")
            closing.append(pairs[char])
        elif char in ")]}":
            require(closing and closing.pop() == char, "unmatched delimiter")
        elif char == "," and not closing:
            yield text[start:i].strip()
            start = i + 1
    require(not closing, "unterminated vector")
    yield text[start:].strip()


def fields(text):
    result = {}
    for item in split_fields(text):
        key, delimiter, value = item.partition("=")
        key = key.strip()
        require(delimiter and KEY.fullmatch(key) and key not in result,
                f"invalid or duplicate field {key!r}")
        result[key] = value.strip()
        require(len(result) <= 128, "too many fields")
    return result


def need(values, *keys):
    for key in keys:
        require(key in values, f"missing {key}")


def tagged(text):
    match = UID.fullmatch(text)
    require(match is not None, "missing instruction UUID")
    return match[1], integer(match[2], "instruction UUID")


@dataclass(frozen=True, slots=True)
class Record:
    line: int
    cycle: int | None


@dataclass(frozen=True, slots=True)
class Packet(Record):
    uuid: int
    core: int
    warp: int
    cta: int
    pc: int
    stage: str
    mask: int
    width: int
    writes: bool
    destination: str | None
    sources: tuple[str, ...]
    unit: str

    @property
    def owner(self):
        return self.core, self.warp


@dataclass(frozen=True, slots=True)
class Fetch(Record):
    uuid: int
    pc: int
    code: int
    core: int
    warp: int
    mask: int


@dataclass(frozen=True, slots=True)
class InstructionText(Record):
    uuid: int
    assembly: str
    flags: tuple[str, ...]

    @property
    def mnemonic(self):
        return self.assembly.split(maxsplit=1)[0].upper()


@dataclass(frozen=True, slots=True)
class Register(Record):
    uuid: int
    role: str
    name: str
    values: tuple[int | None, ...]

    @property
    def mask(self):
        return sum(1 << i for i, value in enumerate(self.values) if value is not None)

    @property
    def destination(self):
        return self.role == "Dest"


@dataclass(frozen=True, slots=True)
class Memory(Record):
    uuid: int
    core: int
    operation: str
    mask: int
    addresses: tuple[int | None, ...]
    tag: int


@dataclass(frozen=True, slots=True)
class WarpState(Record):
    core: int
    warp: int
    stalled: bool | None
    mask: int | None


@dataclass(frozen=True, slots=True)
class Transfer(Record):
    unit: str
    action: str
    values: dict[str, int]


@dataclass(frozen=True, slots=True)
class Launch(Record):
    core: int
    warp: int
    cta: int
    rank: int
    count: int
    block: tuple[int, ...]
    pc: int
    mask: int
    argument: int | None


@dataclass(frozen=True, slots=True)
class Result(Record):
    status: str
    instructions: int | None = None
    cycles: int | None = None


def parse_pipeline(line, cycle, stage, text):
    body, uuid = tagged(text)
    values = fields(body)
    need(values, "cid", "wid", "PC", "tmask", "wb", "ex")
    require(values["wb"] in ("0", "1"), "invalid writeback bit")
    sources = tuple(values[f"rs{i}"] for i in range(4) if f"rs{i}" in values)
    return Packet(line, cycle, uuid, integer(values["cid"]), integer(values["wid"]),
                  integer(values.get("cta_id", "0")), integer(values["PC"]), stage,
                  lane_mask(values["tmask"]), len(values["tmask"]), values["wb"] == "1",
                  values.get("rd"), sources, values["ex"])


def parse_debug(line, text):
    if text.startswith("*** dispatch CTA warp: "):
        values = fields(text.removeprefix("*** dispatch CTA warp: "))
        need(values, "cid", "wid", "cta_id", "rank", "PC", "tmask", "blockIdx")
        rank, sep, count = values["rank"].partition("/")
        require(sep and integer(rank) < integer(count), "invalid CTA rank")
        block = values["blockIdx"]
        require(block.startswith("(") and block.endswith(")"), "invalid CTA block")
        dimensions = tuple(integer(component.strip()) for component in block[1:-1].split(","))
        require(1 <= len(dimensions) <= 3, "invalid block dimension")
        return Launch(line, None, integer(values["cid"]), integer(values["wid"]),
                      integer(values["cta_id"]), integer(rank), integer(count), dimensions,
                      integer(values["PC"]), lane_mask(values["tmask"]),
                      integer(values["mscratch"]) if "mscratch" in values else None)
    if text.startswith("Fetch: "):
        body, uuid = tagged(text[7:])
        values = fields(body)
        need(values, "PC", "code", "cid", "wid", "tmask")
        return Fetch(line, None, uuid, integer(values["PC"]), integer(values["code"]),
                     integer(values["cid"]), integer(values["wid"]), lane_mask(values["tmask"]))
    if text.startswith("Instr: "):
        body, uuid = tagged(text[7:])
        assembly, sep, flags = body.partition(" [")
        require(assembly.strip() and (not sep or flags.endswith("]")), "invalid instruction")
        return InstructionText(line, None, uuid, assembly.strip(),
                               tuple(f.strip() for f in flags[:-1].split(",") if f) if sep else ())
    if text.startswith(("Dest Reg:", "Src0 Reg:", "Src1 Reg:", "Src2 Reg:", "Src3 Reg:")):
        body, uuid = tagged(text)
        match = REGISTER.fullmatch(body)
        require(match is not None, "invalid register record")
        return Register(line, None, uuid, match[1], match[2], vector(match[3]))
    return None


def parse_trace(line, cycle, unit, action, text):
    if unit.endswith("-pipeline") and action in STAGES:
        return parse_pipeline(line, cycle, action, text)
    if unit.endswith("-lsu") and action == "mem-req":
        body, uuid = tagged(text)
        values = fields(body)
        need(values, "op", "mask", "addr", "tag", "cid")
        addresses = values["addr"]
        require(addresses.startswith("{") and addresses.endswith("}"), "invalid address vector")
        addresses = vector(addresses[1:-1])
        mask = lane_mask(values["mask"])
        require(len(addresses) == len(values["mask"]), "address/mask width mismatch")
        require(all(addresses[lane] is not None for lane in lanes(mask)), "active lane missing address")
        return Memory(line, cycle, uuid, integer(values["cid"]), values["op"], mask, addresses,
                      integer(values["tag"]))
    if action == "warp-state" and (match := WARP_UNIT.fullmatch(unit)):
        values = fields(text)
        need(values, "wid")
        stalled = values.get("stalled")
        require(stalled in (None, "true", "false", "1", "0"), "invalid stall state")
        mask = lane_mask(values["tmask"]) if "tmask" in values else None
        return WarpState(line, cycle, integer(match[1]), integer(values["wid"]),
                         None if stalled is None else stalled in ("true", "1"), mask)
    if "dxa-core[" in unit and action in ("start", "complete"):
        values = fields(text)
        need(values, "core")
        return Transfer(line, cycle, unit, action, {k: integer(v) for k, v in values.items()})
    return None


def parse_line(line_number, text):
    text = text.strip()
    if text.startswith("TRACE "):
        match = TRACE.fullmatch(text)
        if match:
            return parse_trace(line_number, integer(match[1]), match[2], match[3], match[4])
        require("-pipeline " not in text, "malformed pipeline trace")
    elif text.startswith("DEBUG "):
        return parse_debug(line_number, text[6:])
    elif text in ("PASSED", "FAILED"):
        return Result(line_number, None, text)
    elif text.startswith("PERF: instrs="):
        match = PERF.fullmatch(text)
        require(match is not None, "invalid PERF trailer")
        return Result(line_number, None, "perf", integer(match[1]), integer(match[2]))
    return None


def records(lines, *, limit=MAX_RECORDS):
    total = count = 0
    for number, text in enumerate(lines, 1):
        try:
            require(len(text) <= MAX_LINE, "trace line too long")
            total += len(text)
            require(total <= MAX_INPUT, "trace input budget exceeded")
            if isinstance(text, bytes):
                text = text.decode("utf-8", "replace")
            item = parse_line(number, text)
            if item is not None:
                count += 1
                require(count <= limit, "trace record budget exceeded")
                yield item
        except DebugError as exc:
            raise DebugError(f"trace line {number}: {exc}") from exc


def read_trace(path, *, limit=MAX_RECORDS):
    source = Path(path)
    require(source.is_file(), f"{source} must be a regular file")
    try:
        with source.open("rb") as probe:
            compressed = probe.read(2) == b"\x1f\x8b"
        opener = gzip.open if compressed else open
        with opener(source, "rb") as stream:
            yield from records(iter(lambda: stream.readline(MAX_LINE + 1), b""), limit=limit)
    except (OSError, EOFError, zlib.error) as exc:
        raise DebugError(f"reading {path}: {exc}") from exc
