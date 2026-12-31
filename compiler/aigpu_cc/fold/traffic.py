# SPDX-License-Identifier: Apache-2.0
"""Logical warp requests and cache/bank analysis of cooperative folds."""

from __future__ import annotations

from dataclasses import dataclass

from ..ir import InvalidIR, Tensor
from ..ir.types import MAX_ADDRESS, integer
from ..reference import Limits
from ..tile.block import Traversal, ceil_div
from ..tile.locality import CacheModel, aggregate
from ..tile.shared import LINE_BYTES
from ..tile.trace import Direction, Operand, Range, Request
from .grid import LANES
from .problem import EXTREMA
from .replay import winning_positions
from .schedule import Program


@dataclass(frozen=True, slots=True)
class Addresses:
    """Absolute global byte addresses or byte offsets within a line-aligned arena."""

    source: int
    output: int

    @classmethod
    def dense(cls, program):
        if type(program) is not Program:
            raise InvalidIR("expected a cooperative reduction program")
        return cls(0, ceil_div(program.problem.source.nbytes, LINE_BYTES)*LINE_BYTES)

    def check(self, p):
        for base, spec in ((self.source, p.source), (self.output, p.output)):
            integer(base, "operand byte address", 0, MAX_ADDRESS-spec.nbytes+1)
            if base % spec.dtype.bytes:
                raise InvalidIR("unaligned reduction operand")
        if max(self.source, self.output) < min(self.source+p.source.nbytes, self.output+p.output.nbytes):
            raise InvalidIR("reduction operands cannot overlap")


def _leader(byte):
    return (byte,) + (None,)*(LANES-1)


class _Traffic:
    def __init__(self, program, bases, scope, local, source, limits):
        if type(program) is not Program or type(scope) is not Range or type(local) is not bool:
            raise InvalidIR("expected a cooperative fold, tile range and local traffic switch")
        if type(limits) is not Limits:
            raise InvalidIR("expected reduction replay limits")
        self.p = p = program.problem
        self.grid = g = program.grid
        self.exchange = program.exchange
        self.local = local and bool(self.exchange.slots)
        self.bases = Addresses.dense(program) if bases is None else bases
        if type(self.bases) is not Addresses:
            raise InvalidIR("expected reduction tensor addresses")
        self.bases.check(p)
        left = g.tiles-scope.first
        count = left if scope.count is None else scope.count
        integer(count, "reduction tile count", 1, left)
        self.tiles = range(scope.first, scope.first+count)
        self.first = self.tiles.start*g.teams
        end = min(p.rows, self.tiles.stop*g.teams)
        self.rows = end-self.first
        fetches = sum(g.visits(w*LANES) for w in range(g.warps))
        per_row = fetches*p.passes + p.columns + int(p.kind in EXTREMA)
        self.global_groups = self.rows*per_row
        self.local_groups = 2*count*g.teams*g.warps*p.passes*self.exchange.words if self.local else 0
        groups = self.global_groups + self.local_groups
        if groups > scope.limit:
            raise InvalidIR(f"reduction trace requires {groups} warp requests, budget is {scope.limit}")
        # Min/max re-read raw storage through the winning coordinate.
        # Do not invent that address when tracing a graph without data.
        self.winners = None
        if p.kind in EXTREMA:
            if type(source) is not Tensor:
                raise InvalidIR("min/max locality requires the input tensor for winner addresses")
            self.winners = winning_positions(program, source, self.first, end, limits)
        elif source is not None:
            raise InvalidIR("only value extrema use data-dependent addresses")

    def _loads(self, tile, team, row, step):
        g, p = self.grid, self.p
        size = p.source.dtype.bytes
        for warp in range(g.warps):
            first = row*g.workers + warp*LANES
            tasks = tuple(g.task(first+lane) for lane in range(LANES))
            for visit in range(tasks[0].count):
                addresses = tuple(
                    self.bases.source + p.input_offset(row, item.position(visit))*size
                    if visit < item.count else None
                    for item in tasks
                )
                yield Request(tile, team*g.warps+warp, step, Operand.INPUT, Direction.FETCH, size, addresses)

    def _shared(self, tile, step):
        e, g = self.exchange, self.grid
        # Model a 64-bit value as two 32-bit bank transactions. A pair
        # of (value,index) instead uses two separate planes in LMEM.
        for phase in (Direction.FILL, Direction.READ):
            for warp in range(e.slots):
                base = warp//g.warps * g.warps
                for i in range(e.words):
                    index = i*4 == e.value_bytes
                    offset = 0 if index else i*4
                    if phase is Direction.FILL:
                        addresses = _leader(e.offset(warp, index=index)+offset)
                    else:
                        addresses = tuple(
                            e.offset(base+lane%g.warps, index=index)+offset for lane in range(LANES)
                        )
                    yield Request(tile, warp, step, Operand.EXCHANGE, phase, 4, addresses)

    def _stores(self, tile, row, team, step):
        p = self.p
        warp = team*self.grid.warps
        if self.winners is not None:
            winner = int(self.winners[row-self.first])
            size = p.source.dtype.bytes
            at = self.bases.source+p.input_offset(row, winner)*size
            yield Request(tile, warp, step, Operand.INPUT, Direction.FETCH, size, _leader(at))
        size = p.output.dtype.bytes
        column = step if p.kind == "topk_indices" else 0
        at = self.bases.output+p.output_offset(row, column)*size
        yield Request(tile, warp, step, Operand.RESULT, Direction.WRITE, size, _leader(at))

    def stream(self):
        g = self.grid
        for tile in self.tiles:
            begin = tile*g.teams
            rows = range(begin, min(begin+g.teams, self.p.rows))
            for step in range(self.p.passes):
                for team, row in enumerate(rows):
                    yield from self._loads(tile, team, row, step)
                if self.local:
                    yield from self._shared(tile, step)
                if step+1 == self.p.passes or self.p.kind == "topk_indices":
                    for team, row in enumerate(rows):
                        yield from self._stores(tile, row, team, step)

    def check(self, report):
        p = self.p
        read = p.width*p.passes + int(p.kind in EXTREMA)
        if (report.read_bytes != self.rows*read*p.source.dtype.bytes
                or report.write_bytes != self.rows*p.columns*p.output.dtype.bytes
                or sum(row.requests for row in report.globals) != self.global_groups):
            raise InvalidIR("reduction global traffic differs from the schedule")
        active = self.local_groups//2*(1+LANES)
        if (sum(row.requests for row in report.local) != self.local_groups
                or sum(row.active_lanes for row in report.local) != active):
            raise InvalidIR("reduction LMEM traffic differs from the schedule")


def requests(program, *, bases=None, scope=Range(), local=True, source=None, limits=Limits()):
    """Enumerate warp requests in tile/pass order, with masked lanes set to None."""
    return _Traffic(program, bases, scope, local, source, limits).stream()


def analyze(program, *, bases=None, scope=Range(), local=True, source=None, limits=Limits(), model=CacheModel()):
    """Model cache traffic and bank arbitration, cross-checking all byte and request counts."""
    if type(model) is not CacheModel:
        raise InvalidIR("expected a cache model")
    trace = _Traffic(program, bases, scope, local, source, limits)
    report = aggregate(trace.stream(), model, trace.bases, Traversal(), trace.tiles, program.grid.tiles)
    trace.check(report)
    return report
