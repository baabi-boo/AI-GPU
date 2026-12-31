# SPDX-License-Identifier: Apache-2.0
"""Bounded memory traces through two-of-four metadata, operands, bias and stores."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from ..ir import InvalidIR
from ..ir.types import MAX_ADDRESS, integer
from ..rv64x.matrix import Role
from ..tile.block import ceil_div
from ..tile.locality import CacheModel, aggregate
from ..tile.shared import LINE_BYTES
from ..tile.trace import Direction, Operand, Range, Request
from .instruction import physical, words
from .routes import Window
from .schedule import Program


@dataclass(frozen=True, slots=True)
class Addresses:
    a: int
    masks: int
    b: int
    result: int
    bias: int | None = None

    @classmethod
    def bind(cls, program: Program, positions: Mapping[str, int]):
        if type(program) is not Program or not isinstance(positions, Mapping):
            raise InvalidIR("expected a sparse program and arena address map")
        op = program.problem.operation
        try:
            values = [positions[key] for key in op.inputs]
            bases = cls(*values[:3], positions[op.name], *values[3:])
        except KeyError as exc:
            raise InvalidIR(f"missing sparse operand base for {exc}") from exc
        bases.check(program)
        return bases

    @classmethod
    def dense(cls, program: Program):
        if type(program) is not Program:
            raise InvalidIR("expected a sparse program")
        p = program.problem
        positions = {}
        address = 0
        for name, spec in zip((*p.operation.inputs, p.operation.name), (*p.inputs, p.operation.type), strict=True):
            if name not in positions:
                positions[name] = address
                address += ceil_div(spec.nbytes, LINE_BYTES)*LINE_BYTES
        return cls.bind(program, positions)

    def check(self, program: Program):
        if type(program) is not Program:
            raise InvalidIR("expected a sparse program")
        p = program.problem
        if (self.bias is not None) != (p.bias is not None):
            raise InvalidIR("sparse bias address and operand disagree")
        bases = [self.a, self.masks, self.b]
        if self.bias is not None:
            bases.append(self.bias)
        names = {}
        for port, (name, spec, address) in enumerate(zip(
                (*p.operation.inputs, p.operation.name), (*p.inputs, p.operation.type),
                (*bases, self.result), strict=True)):
            integer(address, "sparse base", 0, MAX_ADDRESS-spec.nbytes+1)
            alignment = 4 if port in (0, 2) and p.whole_words(port) else spec.dtype.bytes
            if address % alignment:
                raise InvalidIR(f"{name}: expected a base aligned to {alignment} bytes")
            if names.setdefault(name, address) != address:
                raise InvalidIR(f"{name}: aliased operands must have matching addresses")


@dataclass(frozen=True, slots=True)
class Counts:
    """Per output tile, including fully masked global loads on ragged edges."""

    selectors: int
    read_a: int
    read_b: int
    epilogue: int
    local_writes: int
    local_reads: int

    @classmethod
    def measure(cls, program):
        if type(program) is not Program:
            raise InvalidIR("expected a sparse trace program")
        g, s = program.grid, program.storage
        steps = g.depth.count
        selectors = s.metadata_words*steps
        copies = selectors//8
        consumes = g.rectangle.warps*steps
        reads = []
        for panel in s.panels:
            groups = panel.size//8*steps if panel.staged else g.rectangle.warps*steps*panel.groups
            reads.append(groups*(1 if panel.word_access else g.kind.packing))
            if panel.staged:
                copies += groups
                consumes += g.rectangle.warps*steps*panel.groups
        epilogue = 8*g.rectangle.warps*(1+(program.problem.bias is not None))
        return cls(selectors, *reads, epilogue, copies, consumes)

    @property
    def global_groups(self):
        return self.selectors+self.read_a+self.read_b+self.epilogue

    @property
    def local_groups(self):
        return self.local_writes+self.local_reads

    @property
    def local_passes(self):
        # Eight consecutive 32-bit stores occupy four 64-bit banks
        # (two grants each). Coalesced consumers need only one grant.
        return self.local_writes*2+self.local_reads

    def resolve(self, program, scope: Range, local: bool):
        if type(scope) is not Range or type(local) is not bool:
            raise InvalidIR("expected a bounded sparse trace and local traffic control")
        remaining = program.grid.tiles-scope.first
        count = remaining if scope.count is None else scope.count
        integer(count, "sparse trace tiles", 1, remaining)
        requests = count*(self.global_groups+(self.local_groups if local else 0))
        if requests > scope.limit:
            raise InvalidIR(f"sparse trace requires {requests} requests, limit {scope.limit}")
        return range(scope.first, scope.first+count)


def _address(base, offset):
    return None if offset is None else base+offset


@dataclass(frozen=True, slots=True)
class _Stream:
    program: Program
    bases: Addresses
    local: bool

    def _fetch(self, w, warp, panel, transfers):
        size = w.program.problem.kind.input.bytes
        left = panel.role is Role.A
        operand = Operand.A if left else Operand.B
        address = self.bases.a if left else self.bases.b
        for pos in range(1 if panel.word_access else 4//size):
            offsets = tuple(_address(address, t.elements[pos]) for t in transfers)
            yield Request(w.tile, warp, w.step, operand, Direction.FETCH,
                          4 if panel.word_access else size, offsets)

    def _copy(self, w: Window):
        storage = self.program.storage
        for start in range(0, storage.metadata_words, 8):
            packet = tuple(w.selector(start+i) for i in range(8))
            warp = packet[0].copy.warp
            for digit in range(8):
                addresses = tuple(_address(self.bases.masks, p.sources[digit]) for p in packet)
                yield Request(w.tile, warp, w.step, Operand.MASK, Direction.FETCH, 1, addresses)
            if self.local:
                group = tuple(p.copy.local_byte for p in packet)
                yield Request(w.tile, warp, w.step, Operand.MASK, Direction.FILL, 4, group)
        for panel in storage.panels:
            if not panel.staged:
                continue
            for start in range(0, panel.size, 8):
                transfers = tuple(w.transfer(panel, *divmod(start+i, panel.groups)) for i in range(8))
                warp = transfers[0].copy.warp
                yield from self._fetch(w, warp, panel, transfers)
                if self.local:
                    group = tuple(t.local_byte for t in transfers)
                    operand = Operand.A if panel.role is Role.A else Operand.B
                    yield Request(w.tile, warp, w.step, operand, Direction.FILL, 4, group)

    def _issue(self, w: Window):
        consumers = self.program.grid.consumers.warps
        for panel in self.program.storage.panels:
            if panel.staged and not self.local:
                continue
            operand = Operand.A if panel.role is Role.A else Operand.B
            for index in words(panel.role):
                fpr = physical(panel.role, index)
                for warp in consumers:
                    transfers = tuple(w.fragment(panel, warp, lane, fpr) for lane in range(8))
                    if panel.staged:
                        group = tuple(t.local_byte for t in transfers)
                        yield Request(w.tile, warp, w.step, operand, Direction.READ, 4, group)
                    else:
                        yield from self._fetch(w, warp, panel, transfers)
        if self.local:
            for warp in consumers:
                row = self.program.grid.rectangle.coordinates(warp)[0]
                group = tuple(w.base+4*(8*row+lane) for lane in range(8))
                yield Request(w.tile, warp, w.step, Operand.MASK, Direction.READ, 4, group)

    def _finish(self, tile):
        g = self.program.grid
        p = g.product
        result = {}
        bias = {}
        if p.bias is not None:
            stride = p.bias.broadcast_strides(p.operation.type.shape)
        for worker in g.consumers.threads:
            task = g.task(tile*g.block_size+worker)
            for dest in task.destinations:
                result[worker, dest.logical] = self.bases.result+dest.byte
                if p.bias is not None:
                    index = sum(i*s for i, s in zip(dest.coordinates, stride, strict=True))
                    bias[worker, dest.logical] = self.bases.bias+index*4
        for word in words(Role.C):
            for warp in g.consumers.warps:
                if p.bias is not None:
                    offsets = tuple(bias.get((warp*8+i, word)) for i in range(8))
                    yield Request(tile, warp, None, Operand.BIAS, Direction.FETCH, 4, offsets)
                offsets = tuple(result.get((warp*8+i, word)) for i in range(8))
                yield Request(tile, warp, None, Operand.RESULT, Direction.WRITE, 4, offsets)

    def emit(self, tiles):
        ring = self.program.storage.slots == 2
        depth = self.program.grid.depth.count
        for tile in tiles:
            if ring:
                yield from self._copy(Window(self.program, tile, 0))
            for step in range(depth):
                current = Window(self.program, tile, step)
                if not ring:
                    yield from self._copy(current)
                elif step+1 < depth:
                    yield from self._copy(Window(self.program, tile, step+1))
                yield from self._issue(current)
            yield from self._finish(tile)


def _bind(program, bases, scope, local):
    counts = Counts.measure(program)
    tiles = counts.resolve(program, scope, local)
    if bases is None:
        bases = Addresses.dense(program)
    if type(bases) is not Addresses:
        raise InvalidIR("expected sparse operand addresses")
    bases.check(program)
    return _Stream(program, bases, local), tiles, counts


def requests(program: Program, *, bases: Addresses | None = None,
             scope: Range = Range(), local: bool = True) -> Iterator[Request]:
    stream, tiles, _ = _bind(program, bases, scope, local)
    return stream.emit(tiles)


def analyze(program: Program, *, bases: Addresses | None = None, scope: Range = Range(),
            local: bool = True, model: CacheModel = CacheModel()):
    """Apply a line-cache simulation and verify against independent closed-form traffic."""
    if type(model) is not CacheModel:
        raise InvalidIR("expected a line-cache model")
    stream, tiles, counts = _bind(program, bases, scope, local)
    g = program.grid
    result = aggregate(stream.emit(tiles), model, stream.bases, g.traversal, tiles, g.tiles)
    cost = program.cost
    result.verify_counts(
        global_groups=counts.global_groups*g.tiles,
        local_groups=counts.local_groups*g.tiles,
        local_passes=counts.local_passes*g.tiles,
        local_worst=2,
        read_bytes=cost.global_bytes-cost.stores,
        write_bytes=cost.stores,
    )
    if result.complete:
        reads = sum(item.active_lanes for item in result.globals if item.operand is not Operand.RESULT)
        if reads != cost.scalar_reads:
            raise InvalidIR("sparse active reads differ from predicted traffic")
        if local and 4*sum(item.active_lanes for item in result.local) != cost.local_bytes:
            raise InvalidIR("sparse local traffic differs from predicted bytes")
    return result
