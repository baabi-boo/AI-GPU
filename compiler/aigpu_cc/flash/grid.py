# SPDX-License-Identifier: Apache-2.0
"""Persistent query-row and output-column blocking for online attention."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..ir import InvalidIR
from ..ir.types import integer
from ..tile.block import LANES, WARPS, Split, Traversal, ceil_div
from .problem import Operand, Problem, Row


MAX_QUERY_WIDTH = 256
MAX_VALUE_REGISTERS = 8
KEY_COUNTS = (1, 2, 4, 8, 16, 32)


@dataclass(frozen=True, slots=True)
class Shape:
    """One consumer warp per query and query head. Every CTA uses one KV head."""

    heads: int
    queries: int
    keys: int
    registers: int
    producers: int = 0

    def __post_init__(self):
        integer(self.heads, "parallel attention heads", 1, WARPS)
        integer(self.queries, "parallel attention rows", 1, WARPS)
        if integer(self.keys, "streamed key count", 1, 32) not in KEY_COUNTS:
            raise InvalidIR("attention key tile must be a power of two")
        integer(self.registers, "attention channels per lane", 1, MAX_VALUE_REGISTERS)
        integer(self.producers, "attention producer warps", 0, WARPS-1)
        if self.warps > WARPS:
            raise InvalidIR("attention CTA needs too many warps")

    @property
    def consumers(self):
        return self.queries*self.heads

    @property
    def warps(self):
        return self.consumers+self.producers

    @property
    def channels(self):
        return self.registers*LANES

    @property
    def block_size(self):
        return self.warps*LANES

    def reader(self, warp: int):
        """Warp ID to the query head and row within the CTA."""
        return divmod(integer(warp, "attention reader", 0, self.consumers-1), self.queries)

    def warp(self, head: int, query: int):
        integer(head, "relative attention head", 0, self.heads-1)
        integer(query, "relative query row", 0, self.queries-1)
        return head*self.queries+query

    def describe(self):
        return {
            **asdict(self),
            "consumers": self.consumers,
            "channels": self.channels,
            "block": self.block_size,
        }


@dataclass(frozen=True, slots=True)
class Tile:
    index: int
    block: int
    batch: int
    kv: int
    head: int
    query: int
    channel: int
    heads: int
    queries: int
    channels: int

    @property
    def outputs(self):
        return self.heads*self.queries*self.channels

    def describe(self):
        return {**asdict(self), "outputs": self.outputs}


@dataclass(frozen=True, slots=True)
class Store:
    slot: int
    channel: int
    offset: int


@dataclass(frozen=True, slots=True)
class Task:
    item: int
    tile: int
    block: int
    warp: int
    lane: int
    grid_thread: int
    row: Row | None
    consumer: bool
    destinations: tuple[Store, ...]

    @property
    def live(self):
        return self.row is not None

    def describe(self):
        return {**asdict(self), "live": self.live}


@dataclass(frozen=True, slots=True)
class Owner:
    task: Task
    store: Store

    def describe(self):
        return {"task": self.task.describe(), "store": asdict(self.store)}


@dataclass(frozen=True, slots=True)
class Grid:
    problem: Problem
    shape: Shape
    max_blocks: int
    traversal: Traversal
    heads: Split = field(init=False)
    rows: Split = field(init=False)
    keys: Split = field(init=False)
    columns: Split = field(init=False)

    def __post_init__(self):
        if type(self.problem) is not Problem or type(self.shape) is not Shape:
            raise InvalidIR("expected a checked attention problem and block shape")
        integer(self.max_blocks, "attention grid limit", 1, 1024)
        if type(self.traversal) is not Traversal:
            raise InvalidIR("expected a checked attention tile order")
        p = self.problem
        if p.width > MAX_QUERY_WIDTH:
            raise InvalidIR(f"online attention supports up to {MAX_QUERY_WIDTH} query features")
        object.__setattr__(self, "heads", Split(p.group, self.shape.heads))
        object.__setattr__(self, "rows", Split(p.queries, self.shape.queries))
        object.__setattr__(self, "keys", Split(p.keys, self.shape.keys))
        object.__setattr__(self, "columns", Split(p.channels, self.shape.channels))

    @property
    def block_size(self):
        return self.shape.block_size

    @property
    def chunks(self):
        return ceil_div(self.problem.width, LANES)

    @property
    def padded_width(self):
        return self.chunks*LANES

    @property
    def batches(self):
        return self.problem.batch*self.problem.kv_heads

    @property
    def plane(self):
        return self.rows.count*self.columns.count

    @property
    def tiles(self):
        return self.batches*self.heads.count*self.plane

    @property
    def steps(self):
        return self.tiles*self.keys.count

    @property
    def blocks(self):
        return min(self.max_blocks, self.tiles)

    @property
    def items(self):
        return self.tiles*self.block_size

    @property
    def active_rows(self):
        return self.problem.rows*self.columns.count

    @property
    def dot_count(self):
        return self.active_rows*self.problem.keys

    def work(self, block: int):
        return range(integer(block, "attention block", 0, self.blocks-1), self.tiles, self.blocks)

    def tile(self, index: int):
        group, within = divmod(integer(index, "attention tile", 0, self.tiles-1), self.plane)
        outer, head = divmod(group, self.heads.count)
        batch, kv = divmod(outer, self.problem.kv_heads)
        row, col = self.traversal.tile(within, self.rows.count, self.columns.count)
        return Tile(index, index % self.blocks, batch, kv, kv*self.problem.group+self.heads.start(head),
                    self.rows.start(row), self.columns.start(col), self.heads.valid(head),
                    self.rows.valid(row), self.columns.valid(col))

    def row(self, tile: Tile, warp: int):
        head, query = self.shape.reader(warp)
        if head >= tile.heads or query >= tile.queries:
            return None
        return Row(tile.batch, tile.head+head, tile.query+query)

    def task(self, item: int):
        tile, tid = divmod(integer(item, "attention item", 0, self.items-1), self.block_size)
        warp, lane = divmod(tid, LANES)
        region = self.tile(tile)
        consumer = warp < self.shape.consumers
        row = self.row(region, warp) if consumer else None
        destinations = []
        if row is not None:
            for slot in range(self.shape.registers):
                channel = region.channel + slot*LANES + lane
                if channel < self.problem.channels:
                    offset = self.problem.offset(Operand.OUTPUT, row.point(channel))
                    destinations.append(Store(slot, channel, offset))
        return Task(item, tile, region.block, warp, lane, region.block*self.block_size + tid, row,
                    consumer, tuple(destinations))

    def owner(self, row: Row, channel: int):
        self.problem.number(row)
        col, relative = self.columns.locate(channel)
        kv, head = divmod(row.head, self.problem.group)
        group, h = self.heads.locate(head)
        query, q = self.rows.locate(row.query)
        order = self.traversal.ordinal(query, col, self.rows.count, self.columns.count)
        outer = row.batch*self.problem.kv_heads+kv
        tile = (outer*self.heads.count+group)*self.plane+order
        warp = self.shape.warp(h, q)
        slot, lane = divmod(relative, LANES)
        task = self.task(tile*self.block_size+warp*LANES+lane)
        expected = self.problem.offset(Operand.OUTPUT, row.point(channel))
        store = Store(slot, channel, expected)
        if task.row != row or store not in task.destinations:
            raise InvalidIR("attention output owner is inconsistent with scheduled writes")
        return Owner(task, store)

    def verify(self):
        """Check warp assignments and output ownership at all tile boundary classes."""
        for warp in range(self.shape.consumers):
            if self.shape.warp(*self.shape.reader(warp)) != warp:
                raise InvalidIR("inconsistent attention warp decomposition")
        p = self.problem
        for head in {0, p.group-1, p.heads-1}:
            for query in {0, p.queries-1}:
                for channel in {0, p.channels-1}:
                    self.owner(Row(p.batch-1, head, query), channel)
        capacity = self.tiles*self.shape.consumers*self.shape.channels
        if capacity < p.operation.type.numel:
            raise InvalidIR("attention grid cannot cover the entire result")
        if self.items < self.block_size*self.blocks:
            raise InvalidIR("attention grid would launch an idle block")

    def describe(self):
        return {
            "shape": self.shape.describe(),
            "traversal": asdict(self.traversal),
            "tiles": self.tiles,
            "blocks": self.blocks,
            "items": self.items,
            "key_steps": self.keys.count,
            "keys_last_step": self.keys.final,
            "value_passes": self.columns.count,
            "query_chunks": self.chunks,
            "computed_scores": self.dot_count,
            "padded_warp_rows": self.tiles*self.shape.consumers-self.active_rows,
            "padded_stores": self.tiles*self.shape.consumers*self.shape.channels-self.problem.operation.type.numel,
        }
