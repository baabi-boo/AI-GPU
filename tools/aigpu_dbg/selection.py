# SPDX-License-Identifier: Apache-2.0
"""Deterministic filters for trace queries and breakpoints."""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatchcase
import re

from .binary import require
from .registers import canonical
from .simx import integer


@dataclass(frozen=True, slots=True)
class Selection:
    core: int | None = None
    warp: int | None = None
    cta: int | None = None
    lane: int | None = None
    unit: str | None = None
    operation: str | None = None
    pc: frozenset[int] | None = None
    start: int | None = None
    stop: int | None = None
    reads: str | None = None
    writes: str | None = None
    partial: bool = False
    pending: bool = False
    minimum_latency: int | None = None

    def __post_init__(self):
        for field in ("core", "warp", "cta", "lane", "start", "stop", "minimum_latency"):
            value = getattr(self, field)
            require(value is None or type(value) is int and value >= 0, f"invalid {field}")
        if self.start is not None and self.stop is not None:
            require(self.start <= self.stop, "cycle range is reversed")
        for name in ("reads", "writes"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, canonical(value))

    def matches(self, item):
        if self.core is not None and item.core != self.core:
            return False
        if self.warp is not None and item.warp != self.warp:
            return False
        if self.cta is not None and item.cta != self.cta:
            return False
        if self.lane is not None and (self.lane >= item.width or not item.mask >> self.lane & 1):
            return False
        if self.pc is not None and item.pc not in self.pc:
            return False
        if self.unit and not fnmatchcase(item.unit.upper(), self.unit.upper()):
            return False
        if self.operation and not fnmatchcase(item.mnemonic, self.operation.upper()):
            return False
        if self.start is not None and item.start < self.start:
            return False
        if self.stop is not None and item.start > self.stop:
            return False
        if self.partial and item.mask.bit_count() == item.width:
            return False
        if self.pending and item.complete:
            return False
        if self.minimum_latency is not None:
            if item.latency is None or item.latency < self.minimum_latency:
                return False
        if self.reads and self.reads not in item.source_names:
            return False
        if self.writes and self.writes not in item.destination_names:
            return False
        if self.lane is not None and self.writes:
            if item.value(self.writes, self.lane) is None:
                return False
        if self.lane is not None and self.reads:
            if item.value(self.reads, self.lane, write=False) is None:
                return False
        return True

    def select(self, trace):
        source = trace.instructions
        if self.warp is not None and self.core is not None:
            source = trace.warps.get((self.core, self.warp), ())
        elif self.pc is not None and len(self.pc) == 1:
            source = trace.by_pc.get(next(iter(self.pc)), ())
        return (item for item in source if self.matches(item))


@dataclass(frozen=True, slots=True)
class Test:
    register: str
    relation: str
    value: int
    lane: int | None = None
    bits: int | None = None
    signed: bool = False
    source: bool = False

    @classmethod
    def parse(cls, expression):
        match = re.fullmatch(
            r"(?:(src|dst):)?([a-zA-Z0-9$]+)(?:\[(\d{1,4})\])?"
            r"(?::([iu])(8|16|32|64))?\s*(==|!=|>=|<=|>|<|&)\s*(-?(?:0[xX][\da-fA-F]+|\d+))",
            expression.strip())
        require(match is not None, "expected [src:]register[lane][:i32] operator value")
        target = match[7]
        number = integer(target.removeprefix("-"))
        if target.startswith("-"):
            number = -number
        signed = match[4] == "i"
        width = int(match[5] or 64)
        require(-(1 << (width - 1)) <= number < (1 << (width - 1)) if signed
                else 0 <= number < (1 << width), "register comparison literal out of range")
        return cls(canonical(match[2]), match[6], number,
                   int(match[3]) if match[3] else None, width, signed, match[1] == "src")

    def matches(self, item):
        which = range(item.width) if self.lane is None else (self.lane,)
        for lane in which:
            if lane >= item.width:
                continue
            value = item.value(self.register, lane, write=not self.source)
            if value is None:
                continue
            if self.bits:
                value &= (1 << self.bits) - 1
                if self.signed and value >= 1 << (self.bits - 1):
                    value -= 1 << self.bits
            if {"==": value == self.value, "!=": value != self.value,
                ">": value > self.value, "<": value < self.value,
                ">=": value >= self.value, "<=": value <= self.value,
                "&": bool(value & self.value)}[self.relation]:
                return True
        return False
