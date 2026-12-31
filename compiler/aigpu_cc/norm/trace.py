# SPDX-License-Identifier: Apache-2.0
"""Issue logical warp memory requests and track global and local access locality."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import asdict, dataclass

from ..ir import InvalidIR
from ..ir.types import integer
from ..passes import CapacityError
from ..tile.block import LANES, Traversal, ceil_div
from ..tile.locality import CacheModel, aggregate
from ..tile.trace import Direction, Operand, Range, Request
from .planner import Program
from .routes import Addresses, operand_byte, roles, unravel
from .schedule import Phase
from .signature import Algorithm, Output


def _select(point, function):
    return tuple(None if i is None else function(i) for i in point)


def _span(start, count):
    return tuple(i if i < count else None for i in range(start, start+LANES))


def _leader(offset):
    return (offset,)+(None,)*(LANES-1)


class _Warp:
    def __init__(self, program: Program, bases: Addresses, tile: int, warp: int):
        self.program = program
        self.grid = program.grid
        self.p = program.problem
        self.role = roles(self.p)
        self.storage = program.storage
        self.bases = bases
        self.tile = tile
        self.warp = warp
        self.team, self.part = divmod(warp, self.p.warps)
        self.row = tile*self.grid.teams+self.team
        self.live = self.row < self.p.rows

    def request(self, step, operand, direction, size, offsets):
        return Request(self.tile, self.warp, step, operand, direction, size, tuple(offsets))

    def read(self, slot, step, features):
        spec = self.p.inputs[slot]
        base = self.bases.inputs[slot]
        addresses = _select(features, lambda f: base+operand_byte(self.p, slot, self.row, f))
        return self.request(step, self.role[slot], Direction.FETCH, spec.dtype.bytes, addresses)

    def store(self, step, offsets):
        addresses = _select(offsets, lambda offset: offset+self.bases.result)
        return self.request(step, Operand.RESULT, Direction.WRITE, self.p.operation.type.dtype.bytes, addresses)

    def local(self, role, step, features, *, write=False):
        addresses = _select(features, lambda f: self.storage.cell(self.team, f).byte)
        direction = Direction.FILL if write else Direction.READ
        return self.request(step, role, direction, 4, addresses)

    def exchange(self, write):
        # The shared bank model tracks 32-bit operations. Record two
        # half-words for each volatile FP64 spill and for each reload.
        if write:
            direction = Direction.FILL
            offsets = _leader(self.storage.exchange(self.team, self.part).byte)
        else:
            direction = Direction.READ
            offsets = tuple(self.storage.exchange(self.team, lane%self.p.warps).byte
                            for lane in range(LANES))
        for i in (0, 4):
            yield self.request(None, Operand.EXCHANGE, direction, 4, _select(offsets, lambda offset: offset+i))

    def source(self, step, features, *, preload=False):
        if self.storage.cache.before and not preload:
            yield self.local(Operand.INPUT, step, features)
        else:
            for slot in range(self.p.first_parameter):
                yield self.read(slot, step, features)

    def normalized(self, step, features):
        yield from self.source(step, features)
        for slot in range(self.p.first_parameter, self.p.first_scale):
            yield self.read(slot, step, features)

    def sample(self, step, features):
        if self.storage.cache.after:
            yield self.local(Operand.RESULT, step, features)
        else:
            yield from self.normalized(step, features)

    def features(self):
        for offset in range(self.part*LANES, self.p.width, self.grid.workers):
            yield offset//self.grid.workers, _span(offset, self.p.width)

    def statistics(self):
        if self.p.algorithm is Algorithm.ORDERED:
            if self.part == 0:
                for f in range(self.p.width):
                    yield from self.source(f, _leader(f))
        else:
            for step, features in self.features():
                yield from self.source(step, features)

    def apply(self):
        for step, features in self.features():
            if self.p.output is Output.INTEGER:
                for slot in range(self.p.first_scale, len(self.p.inputs)):
                    yield self.read(slot, step, features)
            yield from self.normalized(step, features)
            if self.storage.cache.after:
                yield self.local(Operand.RESULT, step, features, write=True)
            else:
                spec = self.p.operation.type
                prefix = unravel(self.p.prefix, self.row)
                def address(f):
                    return spec.byte_offset(prefix+unravel(self.p.suffix, f))
                yield self.store(step, _select(features, address))

    def encode(self):
        blocks = self.p.blocks
        width = blocks.format.bits
        if self.p.bundle and self.row == 0:
            padding = self.p.bundle.padding
            start = blocks.values.nbytes
            for i in range(self.part*LANES, padding, self.grid.workers):
                yield self.store(None, _select(_span(i, padding), lambda b: start+b))
        for index in range(self.part, self.grid.groups, self.p.warps):
            group = self.grid.group(self.row, index)
            first = group.first_feature
            if self.p.output is Output.FIXED:
                yield self.read(self.p.first_scale, index, (first,)*LANES)
            else:
                for i in range(0, group.features, LANES):
                    features = _select(_span(i, group.features), lambda f: first+f)
                    yield from self.sample(index, features)
                yield self.store(index, _leader(self.p.bundle.scale_offset+group.scale_index))
            for first_byte in range(0, group.size, LANES):
                offsets = _span(first_byte, group.size)
                low = _select(offsets, lambda b: first+b*8//width)
                yield from self.sample(index, low)
                if width < 8:
                    high = _select(low, lambda f: f+1 if f+1 < first+group.features else None)
                    if any(i is not None for i in high):
                        yield from self.sample(index, high)
                yield self.store(index, _select(offsets, lambda b: group.first_byte+b))

    def issue(self, event):
        if event.stage in ("publish", "combine"):
            yield from self.exchange(event.stage == "publish")
        elif not self.live:
            return
        elif event.phase is Phase.LOAD:
            for step, features in self.features():
                yield from self.source(step, features, preload=True)
                yield self.local(Operand.INPUT, step, features, write=True)
        elif event.phase in (Phase.MEAN, Phase.SQUARES):
            yield from self.statistics()
        elif event.phase is Phase.NORMALIZE:
            yield from self.apply()
        elif event.phase is Phase.ENCODE:
            yield from self.encode()


def _check(program: Program, bases, scope):
    if type(program) is not Program or type(scope) is not Range:
        raise InvalidIR("expected normalization program and diagnostic range")
    if bases is not None and type(bases) is not Addresses:
        raise InvalidIR("expected normalization address bases")
    addresses = (bases or Addresses.dense(program)).verify(program)
    total = program.grid.tiles
    count = total-scope.first if scope.count is None else scope.count
    integer(count, "normalization diagnostic tile count", 1, total-scope.first)
    return addresses, range(scope.first, scope.first+count)


@dataclass(frozen=True, slots=True)
class Counts:
    """Logical warp memory operations by phase, including scratch traffic."""

    preload: int
    accumulate: int
    exchange: int
    apply: int
    scale: int
    codes: int
    padding: int

    @property
    def total(self):
        return sum(asdict(self).values())

    def describe(self):
        return {**asdict(self), "total": self.total}


def _count(program, tiles):
    """Count a full tile range without visiting its rows or materializing a trace."""
    grid = program.grid
    p = program.problem
    cache = program.storage.cache
    active = min(tiles.stop*grid.teams, p.rows)-tiles.start*grid.teams
    passes = 1+int(p.center)
    vectors = active*ceil_div(p.width, LANES)
    # One read for the input and another for the residual, or a
    # single shared load if the operands were combined in a preload.
    inputs = p.first_parameter
    read = 1 if cache.before else inputs
    preload = vectors*(inputs+1) if cache.before else 0
    accumulate = (active*p.width if p.algorithm is Algorithm.ORDERED else vectors)*read*passes
    # One double write and one double read split into four half-word
    # requests per warp, including inactive teams in the tail.
    exchange = len(tiles)*(grid.block//LANES)*4*passes if p.warps > 1 else 0
    normalize = read+p.affine
    if not p.output.packed:
        apply = vectors*(normalize+len(p.quantizers)+1)
        return Counts(preload, accumulate, exchange, apply, 0, 0, 0)

    apply = vectors*(normalize+1) if cache.after else 0
    sample = 1 if cache.after else normalize
    bits = p.blocks.format.bits
    group = p.blocks.format.group
    full, tail = divmod(p.blocks.length, group)
    scale = codes = 0
    for width, times in ((group, full), (tail, int(bool(tail)))):
        if not times:
            continue
        groups = times*active*p.lines
        # One scale store for dynamic groups or one external load.
        scale += groups
        if p.bundle:
            scale += groups*sample*ceil_div(width, LANES)
        # Each output byte reads at least one sample. A second sample
        # is present whenever the vector's *first* byte starts before
        # the last sample. The tail can thus suppress the whole issue.
        codes += groups*(sample+1)*ceil_div(width*bits, 8*LANES)
        if bits < 8:
            codes += groups*sample*ceil_div((width-1)*bits, 8*LANES)
    padding = ceil_div(p.bundle.padding, LANES) if p.bundle and not tiles.start else 0
    return Counts(preload, accumulate, exchange, apply, scale, codes, padding)


def counts(program: Program, *, scope: Range = Range()) -> Counts:
    """Size a trace even when its request count exceeds the diagnostic budget."""
    _, tiles = _check(program, None, scope)
    return _count(program, tiles)


def requests(program: Program, *, bases: Addresses | None = None, scope: Range = Range()) -> Iterator[Request]:
    """Preflight the trace, then interleave warps in deterministic tile and phase order."""
    bases, tiles = _check(program, bases, scope)
    required = _count(program, tiles).total
    if required > scope.limit:
        raise CapacityError(f"normalization trace requires {required} requests, budget is {scope.limit}")
    count = 0
    for ordinal in tiles:
        warps = tuple(_Warp(program, bases, ordinal, i) for i in range(program.grid.block//LANES))
        for event in program.candidate.events:
            if event.phase is Phase.SYNC:
                continue
            for warp in warps:
                for request in warp.issue(event):
                    if count == scope.limit:
                        raise CapacityError("normalization trace exceeds the request budget")
                    count += 1
                    yield request
    if count != required:
        raise InvalidIR("normalization request count differs from its analytical estimate")


def analyze(program: Program, *, bases: Addresses | None = None, scope: Range = Range(),
            model: CacheModel = CacheModel()):
    """Simulate logical cache requests and audit independent planner byte totals."""
    bases, tiles = _check(program, bases, scope)
    if type(model) is not CacheModel:
        raise InvalidIR("expected a cache model")
    trace = requests(program, bases=bases, scope=scope)
    report = aggregate(trace, model, bases, Traversal(), tiles, program.grid.tiles)
    if report.complete:
        estimated = program.cost.traffic
        local = {entry.direction: entry.active_lanes*4 for entry in report.local}
        if (report.read_bytes != estimated.global_bytes-estimated.result
                or report.write_bytes != estimated.result
                or local.get(Direction.FILL, 0) != estimated.local_writes
                or local.get(Direction.READ, 0) != estimated.local_reads):
            raise InvalidIR("normalization traffic differs from emitted byte requests")
    return report
