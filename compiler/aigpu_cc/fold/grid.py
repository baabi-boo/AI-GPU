# SPDX-License-Identifier: Apache-2.0
"""CTA, row, packet and operand ownership for eight-lane cooperative reductions."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..ir import InvalidIR
from ..ir.types import integer
from .problem import Problem


LANES = 8
WARPS = 8
MAX_BLOCKS = 1024
MAX_ITEMS = 256 << 20
MAX_CHUNK = 32


def _choice(value, name, maximum):
    integer(value, name, 1, maximum)
    if value & (value-1):
        raise InvalidIR(f"{name} must be a power of two")
    return value


def warp_count(value):
    return _choice(value, "warps per reduction", WARPS)


def packet_size(value):
    return _choice(value, "items per reduction packet", MAX_CHUNK)


def block_size(value):
    if integer(value, "threads per block", LANES, LANES*WARPS) % LANES:
        raise InvalidIR("a reduction requires complete warps")
    return value


def _ceil(n, width):
    return (n+width-1)//width


@dataclass(frozen=True, slots=True)
class Task:
    """One worker on one tile, including participants with no input or no row."""

    item: int
    tile: int
    block: int
    thread: int
    team: int
    worker: int
    warp: int
    lane: int
    row: int | None
    count: int
    first: int
    packet: int
    stride: int

    @property
    def leader(self):
        return self.worker == 0 and self.row is not None

    def position(self, visit):
        """Resolve the local serial visit within one reduction pass."""
        integer(visit, "worker visit", 0, self.count-1)
        cycle, inner = divmod(visit, self.packet)
        return self.first+cycle*self.stride+inner

    def positions(self):
        for visit in range(self.count):
            yield self.position(visit)

    def describe(self):
        return {**asdict(self), "leader": self.leader}


@dataclass(frozen=True, slots=True)
class Route:
    input_index: tuple[int, ...]
    input_offset: int
    position: int
    visit: int
    task: Task

    def describe(self):
        return {**asdict(self), "task": self.task.describe()}


class RowPackets:
    """Shared worker assignment for row reductions and ordered scans on the same tile."""

    __slots__ = ()

    @property
    def workers(self):
        return LANES*self.warps

    @property
    def teams(self):
        return self.block_size//self.workers

    @property
    def stride(self):
        return self.workers*self.chunk

    @property
    def tiles(self):
        return _ceil(self.problem.rows, self.teams)

    @property
    def items(self):
        """Every launched worker records every tile, including tail participants."""
        return self.tiles*self.block_size

    @property
    def blocks(self):
        return min(self.max_blocks, self.tiles)

    @property
    def threads(self):
        return self.block_size*self.blocks

    @property
    def distances(self):
        return tuple(i for i in (4, 2, 1) if i < self.warps)

    @property
    def waves(self):
        return _ceil(self.problem.width, self.stride)

    @property
    def active_workers(self):
        return min(self.workers, _ceil(self.problem.width, self.chunk))

    def visits(self, worker):
        integer(worker, "worker in row", 0, self.workers-1)
        cycles, tail = divmod(self.problem.width, self.stride)
        return cycles*self.chunk+min(self.chunk, max(0, tail-worker*self.chunk))

    def task(self, item):
        """Expand the completion ordinal emitted by a physical worker."""
        integer(item, "reduction item", 0, self.items-1)
        tile, local = divmod(item, self.block_size)
        block = tile % self.blocks
        team, worker = divmod(local, self.workers)
        warp, lane = divmod(worker, LANES)
        row = tile*self.teams+team
        if row >= self.problem.rows:
            row = None
        return Task(item, tile, block, item % self.threads, team, worker, warp, lane, row,
                    0 if row is None else self.visits(worker), worker*self.chunk, self.chunk, self.stride)

    def assignment(self, thread):
        integer(thread, "reduction thread", 0, self.threads-1)
        for item in range(thread, self.items, self.threads):
            yield self.task(item)


@dataclass(frozen=True, slots=True)
class Grid(RowPackets):
    """A power-of-two subgroup of whole warps owns one independent row."""

    problem: Problem
    block_size: int
    max_blocks: int
    warps: int
    chunk: int

    def __post_init__(self):
        if type(self.problem) is not Problem:
            raise InvalidIR("expected a checked reduction problem")
        integer(self.max_blocks, "reduction grid size limit", 1, MAX_BLOCKS)
        warp_count(self.warps)
        packet_size(self.chunk)
        if block_size(self.block_size) % self.workers:
            raise InvalidIR("row warps must divide the thread block")

    def route(self, row, position):
        """Invert source ownership for a direct diagnostic on any tensor size."""
        logical = self.problem.input_index(row, position)
        offset = self.problem.input_offset(row, position)
        cycle, step = divmod(position, self.stride)
        worker, within = divmod(step, self.chunk)
        visit = cycle*self.chunk+within
        task = self.task(row*self.workers+worker)
        if task.row != row or task.position(visit) != position:
            raise InvalidIR("inconsistent reduction ownership")
        return Route(logical, offset, position, visit, task)

    def writer(self, row):
        integer(row, "reduction row", 0, self.problem.rows-1)
        return self.task(row*self.workers)

    def describe(self):
        return {
            "threads_per_block": self.block_size, "workers_per_row": self.workers,
            "warps_per_row": self.warps, "rows_per_tile": self.teams,
            "tiles": self.tiles, "blocks": self.blocks, "items": self.items,
            "chunk": self.chunk, "packet_stride": self.stride, "waves": self.waves,
            "active_workers_per_row": self.active_workers,
            "intra_warp_xor": (4, 2, 1), "inter_warp_xor": self.distances,
        }
