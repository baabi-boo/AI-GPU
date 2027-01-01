# SPDX-License-Identifier: Apache-2.0
"""Inspect B2 tensor memory captures in logical and physical coordinates.

The layout and parity rows are part of hw/rtl/tmem/VX_tmem_pkg.sv. A raw
capture is bank-major, then word address. Each word is little-endian with
an optional ninth byte of SECDED check bits. A missing word stays unknown.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache

from .binary import read_bytes, require
from .registers import interpret

ROWS = 128
COLUMNS = 512
BANKS = 32
DEPTH = 1024
SWIZZLES = {0: 0, 32: 7, 64: 15, 128: 31}
PARITY_ROWS = (
    0xff000000001fffff, 0xff00000fffe0003f,
    0xff003ff003e007c1, 0x0f0fc0f03c207842,
    0x7171c711c4438884, 0x92b65926488c9108,
    0xa4daaa4a91152210, 0x48ed348d221a4420,
)
MASK64 = (1 << 64) - 1


@dataclass(frozen=True, slots=True, order=True)
class Physical:
    bank: int
    word: int
    half: int

    def __post_init__(self):
        require(0 <= self.bank < BANKS and 0 <= self.word < DEPTH and self.half in (0, 1),
                "physical TMEM location out of range")

    @property
    def offset(self):
        return (self.bank * DEPTH + self.word) * 8 + self.half * 4

    def logical(self, swizzle=0):
        require(swizzle in SWIZZLES, "unknown TMEM swizzle")
        row = self.word >> 3
        low = self.bank ^ (row & SWIZZLES[swizzle])
        return row, (self.word & 7) << 6 | self.half << 5 | low


def locate(row, column, swizzle=0):
    require(0 <= row < ROWS and 0 <= column < COLUMNS, "logical TMEM location out of range")
    require(swizzle in SWIZZLES, "unknown TMEM swizzle")
    bank = (column & 31) ^ (row & SWIZZLES[swizzle])
    word = row << 3 | column >> 6
    return Physical(bank, word, column >> 5 & 1)


@dataclass(frozen=True, slots=True)
class Region:
    identifier: int
    start: int
    columns: int
    rows: int
    swizzle: int = 0
    double_buffer: bool = False

    def __post_init__(self):
        require(0 <= self.identifier < 16, "invalid TMEM allocation ID")
        require(self.rows in (32, 64, 128), "invalid allocation row count")
        require(32 <= self.columns <= COLUMNS and self.columns & (self.columns - 1) == 0,
                "column count must be a power of two in [32,512]")
        require(0 <= self.start < COLUMNS and self.start % 32 == 0, "unaligned allocation")
        require(self.stop <= COLUMNS, "allocation exceeds TMEM")
        require(self.swizzle in SWIZZLES, "invalid allocation swizzle")

    @property
    def stop(self):
        return self.start + self.columns * (2 if self.double_buffer else 1)

    @property
    def granules(self):
        return ((1 << ((self.stop - self.start) // 32)) - 1) << (self.start // 32)

    def contains(self, row, column):
        return 0 <= row < self.rows and self.start <= column < self.stop

    def physical(self, row, column, *, buffer=0):
        require(buffer in (0, 1) and (self.double_buffer or not buffer), "invalid buffer selector")
        require(0 <= row < self.rows and 0 <= column < self.columns, "outside allocated tile")
        return locate(row, self.start + column + buffer * self.columns, self.swizzle)


class Allocations:
    def __init__(self, regions=()):
        self.regions = {}
        self.mask = 0
        for region in regions:
            self.add(region)

    def add(self, region):
        require(region.identifier not in self.regions, "duplicate TMEM allocation ID")
        require(not region.granules & self.mask, "overlapping TMEM allocations")
        self.regions[region.identifier] = region
        self.mask |= region.granules

    def release(self, identifier):
        require(identifier in self.regions, "release of unknown TMEM allocation")
        region = self.regions.pop(identifier)
        self.mask &= ~region.granules
        return region

    def owner(self, row, column):
        for region in self.regions.values():
            if region.contains(row, column):
                return region
        return None

    def candidates(self, columns, rows, *, double_buffer=False):
        used = set(self.regions)
        for identifier in range(16):
            if identifier not in used:
                break
        else:
            return
        need = columns * (2 if double_buffer else 1)
        for start in range(0, COLUMNS - need + 1, 32):
            region = Region(identifier, start, columns, rows, 0, double_buffer)
            if not self.mask & region.granules:
                yield region


def parity(value):
    require(0 <= value <= MASK64, "expected a 64-bit data word")
    return sum(((value & mask).bit_count() & 1) << i for i, mask in enumerate(PARITY_ROWS))


@lru_cache(maxsize=1)
def _syndromes():
    columns = {parity(1 << index): index for index in range(64)}
    columns.update({1 << index: 64 + index for index in range(8)})
    require(len(columns) == 72 and all(s.bit_count() % 2 for s in columns), "invalid check matrix")
    return columns


@dataclass(frozen=True, slots=True)
class Word:
    raw: int
    check: int | None
    known: int = 255
    cycle: int | None = None

    def __post_init__(self):
        require(0 <= self.raw <= MASK64 and 0 <= self.known <= 255, "invalid memory word")
        require(self.check is None or (0 <= self.check < 256 and self.known == 255),
                "check bits require a fully known word")

    @property
    def syndrome(self):
        return parity(self.raw) ^ self.check if self.check is not None else None

    @property
    def error_bit(self):
        return _syndromes().get(self.syndrome)

    @property
    def status(self):
        if self.check is None:
            return "unchecked" if self.known == 255 else "partial"
        if self.syndrome == 0:
            return "clean"
        if self.error_bit is None:
            return "uncorrectable"
        return "data" if self.error_bit < 64 else "parity"

    @property
    def corrected(self):
        if self.status == "uncorrectable":
            return None
        if self.status == "data":
            return self.raw ^ (1 << self.error_bit)
        return self.raw

    def half(self, high, *, correct=True):
        require(high in (0, 1), "invalid word half")
        mask = 15 << (high * 4)
        if self.known & mask != mask:
            return None
        value = self.corrected if correct else self.raw
        return value >> (high * 32) & 0xffffffff if value is not None else None


@dataclass(frozen=True, slots=True)
class Cell:
    row: int
    column: int
    address: Physical
    word: Word | None

    @property
    def value(self):
        return self.word.half(self.address.half) if self.word else None

    def describe(self, kind="hex"):
        raw = self.word.half(self.address.half, correct=False) if self.word else None
        return {"row": self.row, "column": self.column, "bank": self.address.bank,
                "word": self.address.word, "half": self.address.half,
                "status": self.word.status if self.word else "absent",
                "cycle": self.word.cycle if self.word else None,
                "syndrome": self.word.syndrome if self.word else None,
                "error_bit": self.word.error_bit if self.word else None,
                "raw": interpret(raw, "hex", bits=32),
                "value": interpret(self.value, kind, bits=32)}


class Snapshot:
    def __init__(self, *, swizzle=0):
        require(swizzle in SWIZZLES, "unknown swizzle")
        self.swizzle = swizzle
        self.words = {}

    @classmethod
    def from_bytes(cls, data, *, layout="banks", swizzle=0):
        snapshot = cls(swizzle=swizzle)
        require(layout in ("banks", "ecc", "logical"), "unknown TMEM layout")
        stride = 9 if layout == "ecc" else 8
        require(len(data) == BANKS * DEPTH * stride, "incorrect TMEM dump size")
        if layout == "logical":
            for row in range(ROWS):
                for column in range(COLUMNS):
                    pos = (row * COLUMNS + column) * 4
                    physical = locate(row, column, swizzle)
                    raw = int.from_bytes(data[pos:pos + 4], "little")
                    snapshot.record(physical.bank, physical.word, raw << (32 * physical.half),
                                    byte_enable=15 << (physical.half * 4))
        else:
            for index in range(BANKS * DEPTH):
                pos = index * stride
                value = int.from_bytes(data[pos:pos + 8], "little")
                check = data[pos + 8] if stride == 9 else None
                snapshot.words[divmod(index, DEPTH)] = Word(value, check)
        return snapshot

    @classmethod
    def open(cls, path, **kwargs):
        return cls.from_bytes(read_bytes(path, BANKS * DEPTH * 9), **kwargs)

    def record(self, bank, word, value, *, byte_enable=255, cycle=None, check=None):
        Physical(bank, word, 0)
        require(0 <= value <= MASK64 and 0 < byte_enable < 256, "invalid TMEM write")
        old = self.words.get((bank, word))
        if cycle is not None:
            require(cycle >= 0 and (not old or old.cycle is None or cycle >= old.cycle),
                    "TMEM writes out of order")
        known = byte_enable
        if old and byte_enable != 255:
            known |= old.known
            keep = old.corrected
            require(keep is not None, "partial write to an uncorrectable word")
            for index in range(8):
                if not byte_enable >> index & 1:
                    mask = 255 << (8 * index)
                    value = (value & ~mask) | (keep & mask)
        self.words[bank, word] = Word(value, check, known, cycle)

    def cell(self, row, column, *, region=None, buffer=0):
        if region is not None:
            physical = region.physical(row, column, buffer=buffer)
        else:
            require(buffer == 0, "buffer selection requires region")
            physical = locate(row, column, self.swizzle)
        return Cell(row, column, physical, self.words.get((physical.bank, physical.word)))

    def tile(self, row, column, rows, columns, *, region=None, buffer=0):
        require(rows > 0 and columns > 0, "empty TMEM tile")
        self.cell(row, column, region=region, buffer=buffer)
        self.cell(row + rows - 1, column + columns - 1, region=region, buffer=buffer)
        for r in range(row, row + rows):
            yield [self.cell(r, c, region=region, buffer=buffer)
                   for c in range(column, column + columns)]

    def status(self):
        totals = Counter(word.status for word in self.words.values())
        absent = BANKS * DEPTH - len(self.words)
        if absent:
            totals["absent"] = absent
        return dict(totals)

    def faults(self):
        for (bank, index), word in sorted(self.words.items()):
            if word.status in ("data", "parity", "uncorrectable"):
                coordinates = [Physical(bank, index, half).logical(self.swizzle) for half in (0, 1)]
                yield {"bank": bank, "word": index, "cells": coordinates, "status": word.status,
                       "syndrome": word.syndrome, "bit": word.error_bit, "cycle": word.cycle}

    def changes(self, other, *, compare_raw=False):
        for row in range(ROWS):
            for column in range(COLUMNS):
                a, b = self.cell(row, column), other.cell(row, column)
                if compare_raw:
                    different = a.word != b.word
                else:
                    different = a.value != b.value
                if different:
                    yield a, b

    def to_bytes(self, layout="logical", *, correct=True):
        require(layout in ("logical", "banks", "ecc"), "unknown TMEM layout")
        output = bytearray()
        if layout == "logical":
            for cells in self.tile(0, 0, ROWS, COLUMNS):
                for cell in cells:
                    require(cell.word, "cannot export missing data")
                    value = cell.word.half(cell.address.half, correct=correct)
                    require(value is not None, "cannot export unknown or uncorrectable data")
                    output.extend(value.to_bytes(4, "little"))
        else:
            for bank in range(BANKS):
                for index in range(DEPTH):
                    word = self.words.get((bank, index))
                    require(word and word.known == 255, "cannot export incomplete bank")
                    raw = word.corrected if correct else word.raw
                    require(raw is not None, "uncorrectable word")
                    output.extend(raw.to_bytes(8, "little"))
                    if layout == "ecc":
                        output.append(parity(raw) if correct or word.check is None else word.check)
        return bytes(output)


def port_pressure(requests, *, swizzle=0, read_ports=2, write_ports=1):
    """Minimum per-bank passes from same-cycle cell requests, merging identical reads."""
    require(read_ports > 0 and write_ports > 0, "ports must be positive")
    reads = defaultdict(set)
    writes = Counter()
    addresses = defaultdict(list)
    for lane, (row, column, write) in enumerate(requests):
        location = locate(row, column, swizzle)
        if write:
            writes[location.bank] += 1
        else:
            reads[location.bank].add(location.word)
        addresses[location.bank].append(lane)
    for bank in sorted(addresses):
        r, w = len(reads[bank]), writes[bank]
        yield {"bank": bank, "lanes": addresses[bank], "read_words": r, "writes": w,
               "passes": max((r + read_ports - 1) // read_ports,
                             (w + write_ports - 1) // write_ports)}
