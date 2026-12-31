# SPDX-License-Identifier: Apache-2.0
"""Assign normalization rows and packing groups to CTAs, warps and banked storage."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum

from ..ir import InvalidIR
from ..ir.types import integer
from ..tile.block import LANES, ceil_div
from .signature import Algorithm, Output, Problem


class Cache(str, Enum):
    STREAM = "stream"
    INPUT = "input"
    OUTPUT = "output"
    BOTH = "both"

    @property
    def before(self):
        return self in (Cache.INPUT, Cache.BOTH)

    @property
    def after(self):
        return self in (Cache.OUTPUT, Cache.BOTH)


@dataclass(frozen=True, slots=True)
class Task:
    item: int
    tile: int
    block: int
    thread: int
    worker: int
    row: int | None
    warp_in_row: int
    lane: int
    first: int
    stride: int
    count: int
    first_group: int
    group_count: int

    def describe(self):
        return {**asdict(self), "active": self.row is not None, "leader": self.worker == 0}


@dataclass(frozen=True, slots=True)
class Group:
    """One pack operation, always starting at a logical scale boundary."""

    line: int
    number: int
    owner: Task
    first_feature: int
    features: int
    first_byte: int
    size: int
    scale_index: int

    def describe(self):
        return {**asdict(self), "owner": self.owner.describe()}


@dataclass(frozen=True, slots=True)
class Grid:
    problem: Problem
    block: int
    max_blocks: int = 32

    def __post_init__(self):
        if type(self.problem) is not Problem:
            raise InvalidIR("expected a normalization problem")
        integer(self.block, "normalization CTA size", LANES, 8*LANES)
        integer(self.max_blocks, "normalization grid size", 1, 1024)
        if self.block % self.workers:
            raise InvalidIR("CTA must contain a whole number of normalization teams")

    @property
    def workers(self):
        return self.problem.warps*LANES

    @property
    def teams(self):
        return self.block//self.workers

    @property
    def tiles(self):
        return ceil_div(self.problem.rows, self.teams)

    @property
    def blocks(self):
        return min(self.tiles, self.max_blocks)

    @property
    def items(self):
        return self.block*self.tiles

    @property
    def groups(self):
        p = self.problem
        return p.lines*p.blocks.groups if p.blocks else 0

    def work(self, block: int):
        integer(block, "normalization CTA index", 0, self.blocks-1)
        return range(block, self.tiles, self.blocks)

    def task(self, item: int):
        integer(item, "normalization completion item", 0, self.items-1)
        tile, thread = divmod(item, self.block)
        team, worker = divmod(thread, self.workers)
        warp, lane = divmod(worker, LANES)
        row = tile*self.teams+team
        live = row < self.problem.rows
        count = len(range(worker, self.problem.width, self.workers)) if live else 0
        groups = len(range(warp, self.groups, self.problem.warps)) if live else 0
        return Task(item, tile, tile%self.blocks, thread, worker, row if live else None,
                    warp, lane, worker, self.workers, count, warp, groups)

    def owner(self, row: int, feature: int):
        p = self.problem
        integer(row, "normalization row", 0, p.rows-1)
        integer(feature, "normalization feature", 0, p.width-1)
        return self.task(row*self.workers+feature%self.workers)

    def group(self, row: int, index: int):
        p = self.problem
        integer(row, "normalization row", 0, p.rows-1)
        if not p.blocks:
            raise InvalidIR("unpacked normalization has no group assignments")
        integer(index, "normalization pack group", 0, self.groups-1)
        spec = p.blocks
        line, number = divmod(index, spec.groups)
        warp = index%p.warps
        start = number*spec.format.group
        features = min(spec.format.group, spec.length-start)
        position = row*p.lines+line
        byte = position*spec.width+start*spec.format.bits//8
        size = ceil_div(features*spec.format.bits, 8)
        leader = self.task(row*self.workers+warp*LANES)
        return Group(line, number, leader, line*spec.length+start, features,
                     byte, size, position*spec.groups+number)

    def describe(self):
        return {
            "workers_per_row": self.workers,
            "rows_per_cta": self.teams,
            "block": self.block,
            "blocks": self.blocks,
            "tiles": self.tiles,
            "items": self.items,
            "groups_per_row": self.groups,
            "end_padding_rows": self.tiles*self.teams-self.problem.rows,
            "loads_per_worker": ceil_div(self.problem.width, self.workers),
        }


@dataclass(frozen=True, slots=True)
class Cell:
    byte: int
    team: int
    feature: int | None
    warp: int | None

    @property
    def bank(self):
        return self.byte//8 % LANES

    def describe(self):
        return {**asdict(self), "bank": self.bank}


@dataclass(frozen=True, slots=True)
class Storage:
    grid: Grid
    cache: Cache

    def __post_init__(self):
        if type(self.grid) is not Grid or type(self.cache) is not Cache:
            raise InvalidIR("expected normalization grid and cache selection")
        if self.cache.after and not self.grid.problem.output.packed:
            raise InvalidIR("output caching is only useful for packed normalization")

    @property
    def exchange_bytes(self):
        """Each warp publishes a single sum to its own 64-bit bank word."""
        return self.grid.block//LANES*8 if self.grid.problem.warps > 1 else 0

    @property
    def base(self):
        return ceil_div(self.exchange_bytes, 64)*64 if self.cache is not Cache.STREAM else 0

    @property
    def stride(self):
        return ceil_div(self.grid.problem.width, 16)*64 if self.cache is not Cache.STREAM else 0

    @property
    def local_bytes(self):
        if not self.stride:
            return self.exchange_bytes
        return self.base+self.stride*self.grid.teams

    def exchange(self, team: int, warp: int):
        integer(team, "normalization team", 0, self.grid.teams-1)
        integer(warp, "normalization warp", 0, self.grid.problem.warps-1)
        if not self.exchange_bytes:
            raise InvalidIR("single-warp normalization has no exchange storage")
        return Cell(8*(team*self.grid.problem.warps+warp), team, None, warp)

    def cell(self, team: int, feature: int):
        integer(team, "normalization team", 0, self.grid.teams-1)
        integer(feature, "normalization feature", 0, self.grid.problem.width-1)
        if not self.stride:
            raise InvalidIR("normalization has no row cache")
        line, within = divmod(feature, 16)
        half, lane = divmod(within, LANES)
        offset = self.base+team*self.stride+line*64+lane*8+half*4
        return Cell(offset, team, feature, None)

    def lookup(self, byte: int):
        """Invert a 32-bit row-cache cell or 64-bit warp exchange cell."""
        integer(byte, "normalization local byte", 0, self.local_bytes-1)
        if byte < self.exchange_bytes:
            if byte%8:
                raise InvalidIR("warp exchange address is not 64-bit aligned")
            return self.exchange(*divmod(byte//8, self.grid.problem.warps))
        if byte%4:
            raise InvalidIR("normalization cache byte is not aligned")
        if byte < self.base:
            return None
        team, offset = divmod(byte-self.base, self.stride)
        line, word = divmod(offset//4, 16)
        feature = line*16+word//2+(word%2)*LANES
        return self.cell(team, feature) if feature < self.grid.problem.width else None

    def describe(self):
        return {
            "cache": self.cache.value,
            "exchange_bytes": self.exchange_bytes,
            "cache_offset": self.base, "row_stride": self.stride,
            "local_bytes": self.local_bytes,
            "row_layout": "paired_eight" if self.stride else None,
        }


class Phase(str, Enum):
    LOAD = "load"
    MEAN = "mean"
    SQUARES = "squares"
    NORMALIZE = "normalize"
    ENCODE = "encode"
    SYNC = "sync"


@dataclass(frozen=True, slots=True)
class Event:
    phase: Phase
    stage: str
    area: str | None
    repetitions: int
    shuffles: tuple[int, ...]

    def describe(self):
        return {**asdict(self), "phase": self.phase.value}


def events(storage: Storage):
    """Static event order per tile. Every CTA thread participates at each sync."""
    if type(storage) is not Storage:
        raise InvalidIR("expected checked normalization storage")
    g = storage.grid
    p = g.problem
    loop = ceil_div(p.width, g.workers)
    cached = storage.cache.before
    team = (4, 2, 1)
    if cached:
        yield Event(Phase.LOAD, "populate", "cache", loop, ())
        yield Event(Phase.SYNC, "input_visible", "cache", 1, ())
    for phase in (Phase.MEAN, Phase.SQUARES) if p.center else (Phase.SQUARES,):
        ordered = p.algorithm is Algorithm.ORDERED
        yield Event(phase, "accumulate", "cache" if cached else "source",
                    p.width if ordered else loop, team)
        if p.warps > 1:
            yield Event(phase, "publish", "exchange", 1, ())
            yield Event(Phase.SYNC, "partial_visible", "exchange", 1, ())
            distances = tuple(d for d in team if d < p.warps)
            yield Event(phase, "combine", "exchange", 1, distances)
            yield Event(Phase.SYNC, "partial_released", "exchange", 1, ())
    if not p.output.packed or storage.cache.after:
        yield Event(Phase.NORMALIZE, "affine", "cache" if storage.cache.after else "output", loop, ())
    if p.output.packed:
        if storage.cache.after:
            yield Event(Phase.SYNC, "output_visible", "cache", 1, ())
        reductions = team if p.output is Output.DYNAMIC else ()
        yield Event(Phase.ENCODE, "groups", "cache" if storage.stride else "source",
                    ceil_div(g.groups, p.warps), reductions)
    if storage.stride:
        yield Event(Phase.SYNC, "row_released", "cache", 1, ())
