# SPDX-License-Identifier: Apache-2.0
"""Translate observed SimX LSU transactions into typed lane accesses."""

from __future__ import annotations

from dataclasses import dataclass

from .binary import require
from .races import Actor
from .simx import lanes

LOAD = {
    "LB": 1, "LBU": 1, "LH": 2, "LHU": 2, "LW": 4, "LWU": 4, "LD": 8,
    "FLH": 2, "FLW": 4, "FLD": 8,
}
STORE = {"SB": 1, "SH": 2, "SW": 4, "SD": 8, "FSH": 2, "FSW": 4, "FSD": 8}
ATOMIC = {"LR", "SC", "AMOSWAP", "AMOADD", "AMOXOR", "AMOAND", "AMOOR", "AMOMIN",
          "AMOMAX", "AMOMINU", "AMOMAXU", "AMOCAS"}


@dataclass(frozen=True, slots=True)
class Operation:
    name: str
    width: int
    read: bool
    write: bool
    atomic: bool = False


def operation(mnemonic):
    name = mnemonic.upper()
    if name.startswith("C."):
        name = name[2:].removesuffix("SP")
    if name in LOAD:
        return Operation(name, LOAD[name], True, False)
    if name in STORE:
        return Operation(name, STORE[name], False, True)
    parts = name.replace("_", ".").split(".")
    if len(parts) >= 2 and parts[0] in ATOMIC:
        size = {"B": 1, "H": 2, "W": 4, "D": 8, "Q": 16}.get(parts[1])
        if size is not None:
            return Operation(name, size, parts[0] != "SC", parts[0] != "LR", True)
    return None


def decode_access(code):
    if code is None or code & 3 != 3:
        return None
    opcode = code & 127
    width = code >> 12 & 7
    if opcode == 0x03 and width < 7:
        return operation(("LB", "LH", "LW", "LD", "LBU", "LHU", "LWU")[width])
    if opcode == 0x23 and width < 4:
        return operation(("SB", "SH", "SW", "SD")[width])
    if opcode in (0x07, 0x27) and width in (1, 2, 3):
        return operation(("FL" if opcode == 0x07 else "FS") + ("H", "W", "D")[width - 1])
    if opcode == 0x2f and width in (2, 3):
        func = code >> 27 & 31
        name = {0: "AMOADD", 1: "AMOSWAP", 2: "LR", 3: "SC", 4: "AMOXOR",
                5: "AMOCAS", 8: "AMOOR", 12: "AMOAND", 16: "AMOMIN", 20: "AMOMAX",
                24: "AMOMINU", 28: "AMOMAXU"}.get(func)
        if name is not None:
            return operation(name + (".W" if width == 2 else ".D"))
    return None


@dataclass(frozen=True, slots=True)
class LaneAccess:
    actor: Actor
    key: str
    line: int
    cycle: int
    pc: int
    address: int
    operation: Operation
    cta: int


def classify(item):
    op = operation(item.mnemonic)
    if op is None and item.fetch is not None:
        op = decode_access(item.fetch.code)
    return op


def lane_accesses(item):
    op = classify(item)
    require(op is not None, f"cannot infer width of {item.mnemonic}")
    instance = item.launch.line if item.launch else 0
    for request in item.requests:
        require(len(request.addresses) == item.width,
                f"{item.key}: LSU packet width differs from logical warp width")
        for lane in lanes(request.mask):
            yield LaneAccess(Actor(item.core, item.warp, lane, instance), str(item.key),
                             request.line, request.cycle, item.pc, request.addresses[lane],
                             op, item.cta)


def transactions(item, *, line_bytes=64):
    require(line_bytes >= 1 and line_bytes & (line_bytes - 1) == 0,
            "invalid cache line width")
    grouped = {}
    for event in lane_accesses(item):
        start = event.address
        end = start + event.operation.width
        while start < end:
            base = start & -line_bytes
            count = min(end - start, base + line_bytes - start)
            record = grouped.setdefault(base, {"line": base, "logical_bytes": 0, "mask": 0,
                                              "lanes": set()})
            record["logical_bytes"] += count
            record["mask"] |= ((1 << count) - 1) << (start - base)
            record["lanes"].add(event.actor.lane)
            start += count
    for base in sorted(grouped):
        record = grouped[base]
        record["lanes"] = sorted(record["lanes"])
        record["distinct_bytes"] = record.pop("mask").bit_count()
        record["utilization"] = record["distinct_bytes"] / line_bytes
        yield record
