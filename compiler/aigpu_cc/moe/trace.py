# SPDX-License-Identifier: Apache-2.0
"""Data-dependent expert gathers and CTA-local broadcast traffic by logical warp."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..ir import InvalidIR, Tensor
from ..ir.types import integer
from ..passes import CapacityError
from ..tile.block import LANES, Traversal, ceil_div
from ..tile.locality import CacheModel, aggregate
from ..tile.operands import Addresses
from ..tile.trace import Direction, Operand, Range, Request
from .routing import Routes
from .schedule import Program
from .signature import Router


@dataclass(frozen=True, slots=True)
class Counts:
    preload: int
    routing: int
    selections: int
    expansion: int
    contraction: int
    epilogue: int

    @property
    def total(self):
        return sum(asdict(self).values())

    def describe(self):
        return {**asdict(self), "total": self.total}


def _range(program: Program, scope: Range):
    if type(program) is not Program or type(scope) is not Range:
        raise InvalidIR("expected a routed program and a diagnostic tile range")
    stop = program.grid.tiles
    integer(scope.first, "first expert tile", 0, stop-1)
    size = stop-scope.first if scope.count is None else scope.count
    integer(size, "expert tile count", 1, stop-scope.first)
    return range(scope.first, scope.first+size)


def counts(program: Program, *, scope: Range = Range()):
    """Size a complete trace or any consecutive subrange without reading the routing data."""
    tiles = _range(program, scope)
    g, p = program.grid, program.problem
    n = len(tiles)
    partial = tiles.stop//g.splits-tiles.start//g.splits
    active = (n-partial)*(g.block//LANES)+partial*ceil_div(min(g.block, g.output_tail), LANES)
    stores = (n-partial)*(g.output_tile//LANES)+partial*ceil_div(g.output_tail, LANES)
    vectors = (g.bands-1)*ceil_div(g.hidden_tile, LANES)+ceil_div(g.hidden_tail, LANES)
    if p.router is Router.EXTERNAL:
        scans = 2*p.k
    else:
        scans = p.experts*(p.k+(p.router is Router.FULL))
    if p.mapped:
        scans += p.k
    return Counts(
        n*2*ceil_div(p.width, LANES) if program.storage.cache_tokens else 0,
        n*(scans+2*p.k), n*2*p.k*(g.block//LANES),
        n*p.k*vectors*((2+p.gated)*p.width+1),
        p.k*p.hidden*(active+stores), (1+p.residual)*stores,
    )


def _bases(program, bases):
    if bases is None:
        return Addresses.dense(program)
    if type(bases) is not Addresses:
        raise InvalidIR("expected checked tensor addresses")
    return bases.verify(program)


def _span(start, end):
    return tuple(i if i < end else None for i in range(start, start+LANES))


def _leading(value):
    return (value,)+(None,)*(LANES-1)


def _map(values, function):
    return tuple(None if item is None else function(item) for item in values)


def _vectors(count, block):
    for first in range(0, count, LANES):
        yield (first % block)//LANES, _span(first, count)


def _broadcast(spec, token, column):
    coords = (token, column)
    return tuple(0 if extent == 1 else point for point, extent
                 in zip(coords[2-spec.rank:], spec.shape))


class _Tile:
    def __init__(self, program, bases, tile, routes):
        self.local = program.storage
        self.p = program.problem
        self.g = program.grid
        self.bases = bases
        self.tile = tile
        self.token, stripe = divmod(tile, self.g.splits)
        self.first = stripe*self.g.output_tile
        self.columns = min(self.g.output_tile, self.p.outputs-self.first)
        self.row = routes.at(self.token)

    def fetch(self, warp, step, operand, index, points):
        spec = self.p.inputs[index]
        base = self.bases.inputs[index]
        offsets = _map(points, lambda point: base+spec.byte_offset(point))
        return Request(self.tile, warp, step, operand, Direction.FETCH, spec.dtype.bytes, offsets)

    def region(self, warp, step, operand, region, cells, fill=False):
        direction = Direction.FILL if fill else Direction.READ
        return Request(self.tile, warp, step, operand, direction, 4, _map(cells, region.address))

    def prepare(self):
        p, g = self.p, self.g
        if self.local.cache_tokens:
            for warp, span in _vectors(p.width, g.block):
                points = _map(span, lambda h: (self.token, h))
                yield self.fetch(warp, None, Operand.INPUT, 0, points)
                yield self.region(warp, None, Operand.INPUT, self.local.token, span, True)
        table = p.first_route
        if p.router is Router.EXTERNAL:
            for rank in range(p.k):
                point = _leading((self.token, rank))
                yield self.fetch(0, rank, Operand.EXPERT_ID, table, point)
                if p.mapped:
                    index = self.row.choices[rank].expert
                    yield self.fetch(0, rank, Operand.EXPERT_MAP, p.mapping, _leading((index,)))
                yield self.region(0, rank, Operand.EXPERT_ID, self.local.ids, _leading(rank), True)
                yield self.fetch(0, rank, Operand.WEIGHT, table+1, point)
                yield self.region(0, rank, Operand.WEIGHT, self.local.weights, _leading(rank), True)
        else:
            for rank in range(p.k+(p.router is Router.FULL)):
                for expert in range(p.experts):
                    point = _leading((self.token, expert))
                    yield self.fetch(0, rank, Operand.LOGIT, table, point)
                if rank < p.k:
                    if p.mapped:
                        index = self.row.choices[rank].expert
                        yield self.fetch(0, rank, Operand.EXPERT_MAP, p.mapping, _leading((index,)))
                    yield self.region(0, rank, Operand.EXPERT_ID, self.local.ids, _leading(rank), True)
            for rank in range(p.k):
                yield self.region(0, rank, Operand.WEIGHT, self.local.weights, _leading(rank), True)

    def expand(self, expert, span):
        for warp, features in _vectors(len(span), self.g.block):
            for h in range(self.p.width):
                if self.local.cache_tokens:
                    yield self.region(warp, h, Operand.INPUT, self.local.token, _map(features, lambda j: h))
                else:
                    point = (self.token, h)
                    yield self.fetch(warp, h, Operand.INPUT, 0, _map(features, lambda j: point))
                points = _map(features, lambda j: (expert, h, j+span.start))
                yield self.fetch(warp, h, Operand.UP, 1, points)
                if self.p.gated:
                    yield self.fetch(warp, h, Operand.GATE, 3, points)
            yield self.region(warp, span.start, Operand.FEATURE, self.local.features, features, True)

    def contract(self, expert, span):
        for warp, workers in _vectors(min(self.g.block, self.columns), self.g.block):
            for j, feature in enumerate(span):
                cells = _map(workers, lambda worker: j)
                yield self.region(warp, feature, Operand.FEATURE, self.local.features, cells)
                for start in range(warp*LANES, self.columns, self.g.block):
                    indices = _span(start, self.columns)
                    points = _map(indices, lambda c: (expert, feature, self.first+c))
                    yield self.fetch(warp, feature, Operand.DOWN, 2, points)

    def issue(self):
        yield from self.prepare()
        for rank, branch in enumerate(self.row.choices):
            for warp in range(self.g.block//LANES):
                cells = (rank,)*LANES
                yield self.region(warp, rank, Operand.EXPERT_ID, self.local.ids, cells)
                yield self.region(warp, rank, Operand.WEIGHT, self.local.weights, cells)
            for band in range(self.g.bands):
                span = self.g.window(band)
                yield from self.expand(branch.table, span)
                yield from self.contract(branch.table, span)
        result = self.p.operation.type
        for warp, columns in _vectors(self.columns, self.g.block):
            points = _map(columns, lambda col: (self.token, self.first+col))
            if self.p.residual:
                coords = _map(points, lambda q: _broadcast(self.p.inputs[-1], *q))
                yield self.fetch(warp, None, Operand.RESIDUAL, -1, coords)
            offsets = _map(points, lambda pos: self.bases.result+result.byte_offset(pos))
            yield Request(self.tile, warp, None, Operand.RESULT, Direction.WRITE, 4, offsets)


def requests(program: Program, args: tuple[Tensor, ...], *, bases: Addresses | None = None,
             scope: Range = Range()):
    """Preflight request volume before visiting the first data-dependent address."""
    size = counts(program, scope=scope).total
    if size > scope.limit:
        raise CapacityError(f"expert trace requires {size} requests, limit is {scope.limit}")
    addresses = _bases(program, bases)
    routes = Routes(program.problem, args)
    emitted = 0
    for tile in _range(program, scope):
        for request in _Tile(program, addresses, tile, routes).issue():
            emitted += 1
            if emitted > size:
                raise InvalidIR("expert trace exceeds its preflight count")
            yield request
    if emitted != size:
        raise InvalidIR("expert trace differs from the predicted request count")


def analyze(program: Program, args: tuple[Tensor, ...], *, bases: Addresses | None = None,
            scope: Range = Range(), model: CacheModel = CacheModel()):
    tiles = _range(program, scope)
    addresses = _bases(program, bases)
    if type(model) is not CacheModel:
        raise InvalidIR("expected a cache model")
    stream = requests(program, args, bases=addresses, scope=scope)
    report = aggregate(stream, model, addresses, Traversal(), tiles, program.grid.tiles)
    if report.complete:
        local = {entry.direction: entry.active_lanes*4 for entry in report.local}
        cost = program.cost.traffic
        if (report.read_bytes != cost.global_bytes-cost.stores or report.write_bytes != cost.stores
                or local.get(Direction.READ, 0) != cost.local_reads
                or local.get(Direction.FILL, 0) != cost.local_writes):
            raise InvalidIR("predicted expert bytes disagree with the memory trace")
    return report
