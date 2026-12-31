# SPDX-License-Identifier: Apache-2.0
"""Bounded logical attention traffic with the shared cache and bank models."""

from __future__ import annotations

from dataclasses import dataclass

from ..ir import InvalidIR
from ..ir.types import integer
from ..tile.block import LANES
from ..tile.locality import CacheModel, Locality, aggregate
from ..tile.trace import Direction, Operand as Name, Range, Request
from .pipeline import Action
from .planner import Program
from .problem import Operand
from .routes import Addresses, copy


@dataclass(frozen=True, slots=True)
class Counts:
    """One logical request per group, retaining fully masked reader warps."""

    tiles: int
    query: int
    panel: int
    mask: int
    local_reads: int
    result: int

    @property
    def global_per_tile(self):
        return self.query+self.panel+self.mask+self.result

    @property
    def local_per_tile(self):
        return self.panel+self.local_reads

    def resolve(self, scope: Range, local: bool):
        if type(scope) is not Range or type(local) is not bool:
            raise InvalidIR("expected an attention tile range and a boolean scratch selection")
        count = self.tiles-scope.first if scope.count is None else scope.count
        integer(count, "attention trace tile count", 1, self.tiles-scope.first)
        groups = self.global_per_tile+(self.local_per_tile if local else 0)
        if count*groups > scope.limit:
            raise InvalidIR(f"attention trace requires {count*groups} requests, limit is {scope.limit}")
        return range(scope.first, scope.first+count)


def counts(program: Program):
    if type(program) is not Program:
        raise InvalidIR("expected an online attention program")
    g = program.grid
    s = g.shape
    queries = s.consumers*g.chunks
    results = s.consumers*s.registers
    packed = g.keys.count*program.storage.words//LANES
    masks = s.consumers*g.problem.keys if g.problem.mask else 0
    return Counts(g.tiles, queries, packed, masks, (queries+results)*g.problem.keys, results)


@dataclass(frozen=True, slots=True)
class _Trace:
    program: Program
    bases: Addresses
    tiles: range
    local: bool

    def rows(self, tile, output: bool):
        grid = self.program.grid
        p = self.program.problem
        groups = grid.shape.registers if output else grid.chunks
        operand = Operand.OUTPUT if output else Operand.QUERY
        name = Name.RESULT if output else Name.QUERY
        direction = Direction.WRITE if output else Direction.FETCH
        width = p.channels if output else p.width
        base = self.bases.base(operand)
        for warp in range(grid.shape.consumers):
            row = grid.row(tile, warp)
            for chunk in range(groups):
                start = (tile.channel if output else 0)+chunk*LANES
                addresses = tuple(
                    base+p.offset(operand, row.point(feature)) if row is not None and feature < width else None
                    for feature in range(start, start+LANES)
                )
                yield Request(tile.index, warp, None, name, direction, p.dtype.bytes, addresses)

    def pack(self, tile, step):
        storage = self.program.storage
        for panel in storage.panels:
            operand = panel.operand
            name = Name[operand.name]
            base = self.bases.base(operand)
            for start in range(0, panel.words, LANES):
                assignments = tuple(copy(self.program, tile, operand, step, start+i) for i in range(LANES))
                warp = assignments[0].warp
                if any(a.worker != warp*LANES+i for i, a in enumerate(assignments)):
                    raise InvalidIR("attention copy group spans multiple warps")
                global_bytes = tuple(None if item.zero else base+item.source for item in assignments)
                yield Request(tile.index, warp, step, name, Direction.FETCH, self.program.problem.dtype.bytes,
                              global_bytes)
                if self.local:
                    local_bytes = tuple(item.cell.byte for item in assignments)
                    yield Request(tile.index, warp, step, name, Direction.FILL, 4, local_bytes)

    def read(self, tile, step, row, operand, warp, live):
        storage = self.program.storage
        panel = storage.panel(operand)
        base = storage.base(operand, step)
        for start in range(0, panel.columns, LANES):
            offsets = tuple(base+panel.offset(row, start+i) if live else None for i in range(LANES))
            yield Request(tile.index, warp, step, Name[operand.name], Direction.READ, 4, offsets)

    def consume(self, tile, step):
        grid = self.program.grid
        mask = grid.problem.mask
        if not self.local and not mask:
            return
        for r in range(grid.keys.valid(step)):
            key = grid.keys.start(step)+r
            for warp in range(grid.shape.consumers):
                row = grid.row(tile, warp)
                if self.local:
                    yield from self.read(tile, step, r, Operand.KEY, warp, row is not None)
                if mask:
                    address = None if row is None else (
                        self.bases.mask+grid.problem.offset(Operand.MASK, row.point(key)))
                    yield Request(tile.index, warp, step, Name.MASK, Direction.FETCH, mask.dtype.bytes,
                                  (address,)*LANES)
                if self.local:
                    yield from self.read(tile, step, r, Operand.VALUE, warp, row is not None)

    def stream(self):
        for index in self.tiles:
            tile = self.program.grid.tile(index)
            yield from self.rows(tile, False)
            for event in self.program.pipeline.commands():
                if event.action is Action.COPY:
                    yield from self.pack(tile, event.step)
                if event.action is Action.CONSUME:
                    yield from self.consume(tile, event.step)
            yield from self.rows(tile, True)


def _prepare(program: Program, bases: Addresses | None, scope: Range, local: bool):
    tiles = counts(program).resolve(scope, local)
    if bases is None:
        bases = Addresses.dense(program)
    if type(bases) is not Addresses:
        raise InvalidIR("expected attention addresses")
    bases.verify(program)
    return _Trace(program, bases, tiles, local)


def requests(program: Program, *, bases: Addresses | None = None,
             scope: Range = Range(), local: bool = True):
    """Trace scheduled cooperative memory operations with a preflight group limit."""
    return _prepare(program, bases, scope, local).stream()


def _check(program: Program, report: Locality):
    """Check logical group counts, full traffic totals and scratch conflict freedom."""
    groups = counts(program)
    traffic = program.cost.traffic
    if sum(g.requests for g in report.globals) != report.count*groups.global_per_tile:
        raise InvalidIR("attention global request count mismatch")
    if report.cache.final_lines+report.cache.evictions != report.cache.allocations:
        raise InvalidIR("attention cache occupancy mismatch")
    if report.local:
        if sum(g.requests for g in report.local) != report.count*groups.local_per_tile:
            raise InvalidIR("attention local request count mismatch")
        if any(g.worst > 1 or g.merged for g in report.local):
            raise InvalidIR("attention scratch requests unexpectedly conflict")
    if not report.complete:
        return
    observed = {item.operand: item.distinct_bytes for item in report.globals}
    expected = {
        Name.QUERY: traffic.query_bytes, Name.KEY: traffic.key_bytes,
        Name.VALUE: traffic.value_bytes, Name.RESULT: traffic.output_bytes,
    }
    if program.problem.mask:
        expected[Name.MASK] = traffic.mask_bytes
    if observed != expected or report.read_bytes != traffic.reads+(LANES-1)*traffic.mask_bytes:
        raise InvalidIR("attention global traffic differs from the warp trace")
    if report.local:
        shared = {item.direction: item.transactions*4 for item in report.local}
        if shared != {Direction.READ: traffic.local_read_bytes, Direction.FILL: traffic.local_write_bytes}:
            raise InvalidIR("attention local traffic differs from the warp trace")


def analyze(program: Program, *, bases: Addresses | None = None, scope: Range = Range(),
            model: CacheModel = CacheModel(), local: bool = True):
    if type(model) is not CacheModel:
        raise InvalidIR("expected an attention cache model")
    trace = _prepare(program, bases, scope, local)
    result = aggregate(trace.stream(), model, trace.bases, program.grid.traversal,
                       trace.tiles, program.grid.tiles)
    _check(program, result)
    return result
