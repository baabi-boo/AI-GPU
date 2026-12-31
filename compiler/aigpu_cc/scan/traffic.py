# SPDX-License-Identifier: Apache-2.0
"""Logical lane addresses of prefix networks before instruction selection."""

from __future__ import annotations

from dataclasses import dataclass

from ..fold.grid import LANES
from ..ir import InvalidIR
from ..ir.types import MAX_ADDRESS, integer
from ..tile.block import Traversal, ceil_div
from ..tile.locality import CacheModel, aggregate
from ..tile.shared import LINE_BYTES
from ..tile.trace import Direction, Operand, Range, Request
from .schedule import Program


@dataclass(frozen=True, slots=True)
class Addresses:
    source: int
    output: int
    heads: int | None = None
    seed: int | None = None

    @classmethod
    def dense(cls, problem):
        sizes = (ceil_div(x.nbytes, LINE_BYTES)*LINE_BYTES for x in problem.inputs)
        operands = []
        pos = 0
        for size in sizes:
            operands.append(pos)
            pos += size
        return cls(operands[0], pos, *operands[1:])

    def check(self, p):
        if (self.heads is not None) != p.segmented or (self.seed is not None) != p.seeded:
            raise InvalidIR("scan addresses do not cover its operands")
        args = (self.source, self.heads, self.seed)[:len(p.inputs)]
        for base, spec in zip((*args, self.output), (*p.inputs, p.output), strict=True):
            integer(base, "scan byte address", 0, MAX_ADDRESS-spec.nbytes+1)
            if base % spec.dtype.bytes:
                raise InvalidIR("scan buffer is not scalar aligned")
        for ptr, spec in zip(args, p.inputs, strict=True):
            if max(ptr, self.output) < min(ptr+spec.nbytes, self.output+p.output.nbytes):
                raise InvalidIR("scan output overlaps an input")


class _Trace:
    def __init__(self, program, bases, scope):
        if type(program) is not Program or type(scope) is not Range:
            raise InvalidIR("expected a cooperative scan and trace scope")
        self.grid = g = program.grid
        self.problem = p = program.problem
        self.bases = Addresses.dense(p) if bases is None else bases
        if type(self.bases) is not Addresses:
            raise InvalidIR("expected scan operand addresses")
        self.bases.check(p)
        count = g.tiles-scope.first if scope.count is None else scope.count
        integer(count, "scan tile count", 1, g.tiles-scope.first)
        self.tiles = range(scope.first, scope.first+count)
        self.rows = min(p.rows, self.tiles.stop*g.teams)-self.tiles.start*g.teams
        self.groups = self.rows*(int(p.seeded)+g.visits(0)*(2+int(p.segmented)))
        if self.groups > scope.limit:
            raise InvalidIR(f"scan requires {self.groups} warp requests, budget is {scope.limit}")

    def _wave(self, tile, warp, row, wave):
        g = self.grid
        p, bases = self.problem, self.bases
        stores = []
        for j in range(min(g.chunk, g.live(wave))):
            source, masks, result = [], [], []
            for lane in range(LANES):
                step = wave*g.stride+lane*g.chunk+j
                if step >= p.width:
                    source.append(None)
                    masks.append(None)
                    result.append(None)
                else:
                    sample = p.sample(p.logical(row, step))
                    source.append(bases.source+sample.source)
                    result.append(bases.output+sample.output)
                    if p.segmented:
                        masks.append(bases.heads+sample.head)
            index = wave*g.chunk+j
            yield Request(tile, warp, index, Operand.INPUT, Direction.FETCH, p.source.dtype.bytes, tuple(source))
            if p.segmented:
                yield Request(tile, warp, index, Operand.MASK, Direction.FETCH, 1, tuple(masks))
            stores.append(Request(tile, warp, index, Operand.RESULT, Direction.WRITE, 4, tuple(result)))
        yield from stores

    def stream(self):
        p, grid = self.problem, self.grid
        for tile in self.tiles:
            first = tile*grid.teams
            for row in range(first, min(first+grid.teams, p.rows)):
                warp = row-first
                if p.seeded:
                    offset = self.bases.seed+p.sample(p.logical(row, 0)).seed
                    yield Request(tile, warp, None, Operand.SEED, Direction.FETCH, 4, (offset,)*LANES)
                for wave in range(grid.waves):
                    yield from self._wave(tile, warp, row, wave)

    def check(self, report):
        p = self.problem
        expected = self.rows*p.width*(p.source.dtype.bytes+p.segmented)+self.rows*LANES*4*p.seeded
        if (report.read_bytes != expected or report.write_bytes != self.rows*p.width*4
                or sum(item.requests for item in report.globals) != self.groups):
            raise InvalidIR("scan traffic differs from the schedule")


def requests(program, *, bases=None, scope=Range()):
    """Yield physical requests in CTA, warp and wave order without retaining prior packets."""
    return _Trace(program, bases, scope).stream()


def analyze(program, *, bases=None, scope=Range(), model=CacheModel()):
    if type(model) is not CacheModel:
        raise InvalidIR("expected a scan cache model")
    trace = _Trace(program, bases, scope)
    report = aggregate(trace.stream(), model, trace.bases, Traversal(), trace.tiles, trace.grid.tiles)
    trace.check(report)
    return report
