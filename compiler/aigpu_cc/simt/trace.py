# SPDX-License-Identifier: Apache-2.0
"""Logical warp-level byte traffic for direct, prepacked and mixed WMMA schedules."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import LANES, WORDS, Role
from ..tile.locality import CacheModel, Locality, aggregate
from ..tile.trace import Addresses, Direction, Operand, Range, Request
from .ir import Block, Opcode, Program
from .packing import Fetch, Position, WordSource
from .placement import Operand as Source


@dataclass(frozen=True, slots=True)
class Counts:
    """Logical groups including requests with an all-zero execution mask."""

    global_inputs: int
    bias: int
    outputs: int
    local: int

    @classmethod
    def measure(cls, program: Program) -> Counts:
        allocation = program.allocation
        loads = 0
        for operand in allocation.operands:
            binding = operand.binding
            count = 1 if binding.fetch is Fetch.WORD else binding.fragment.packing
            loads += count * operand.packed_words // LANES
        outputs = program.grid.tiles * program.grid.rectangle.warps * WORDS
        bias = outputs if program.product.bias is not None else 0
        return cls(loads, bias, outputs, program.selection.best.geometry.local_groups)

    @property
    def global_groups(self) -> int:
        return self.global_inputs + self.bias + self.outputs

    def resolve(self, tiles: int, scope: Range, local: bool) -> range:
        if type(scope) is not Range or type(local) is not bool:
            raise InvalidIR("invalid SIMT trace range")
        count = tiles - scope.first if scope.count is None else scope.count
        integer(count, "trace tile count", 1, tiles - scope.first)
        total = self.global_groups + (self.local if local else 0)
        if total % tiles:
            raise InvalidIR("nonuniform SIMT request count per tile")
        required = (total // tiles) * count
        if required > scope.limit:
            raise InvalidIR(f"SIMT trace needs {required} requests, limit is {scope.limit}")
        return range(scope.first, scope.first + count)


def packed_requests(binding: WordSource, positions: tuple[Position, ...], step: int, warp: int,
                    tile: int, bases: Addresses) -> Iterator[Request]:
    """Simultaneous scalar gathers or one aligned word per lane."""
    name = Operand.A if binding.role is Role.A else Operand.B
    base = bases.a if binding.role is Role.A else bases.b
    reads = tuple(binding.read(tile, step, pos) for pos in positions)
    word = binding.fetch is Fetch.WORD
    size = 4 if word else binding.grid.kind.input.bytes
    for slot in range(1 if word else binding.grid.kind.packing):
        offsets = (item.offsets[slot] for item in reads)
        addresses = tuple(None if offset is None else base + offset for offset in offsets)
        yield Request(tile, warp, step, name, Direction.FETCH, size, addresses)


class WarpTrace:
    """Shared local-memory and issue order for explicit and implicit matrix programs."""
    def __init__(self, program: Program, tile: int, bases: Addresses, local: bool):
        self.program = program
        self.tile = tile
        self.bases = bases
        self.local = local

    def _global(self, operand: Source, positions: tuple[Position, ...], step: int,
                warp: int) -> Iterator[Request]:
        return packed_requests(operand.binding, positions, step, warp, self.tile, self.bases)

    def _shared(self, operand: Source, positions: tuple[Position, ...], step: int,
                warp: int, direction: Direction) -> Request:
        name = Operand.A if operand.role is Role.A else Operand.B
        allocation = self.program.allocation
        slot = step % allocation.slots
        addresses = tuple(allocation.address(operand.role, slot, pos) for pos in positions)
        return Request(self.tile, warp, step, name, direction, 4, addresses)

    def _pack(self, operand: Source, step: int) -> Iterator[Request]:
        binding = operand.binding
        group = self.program.allocation.writers(operand.role)
        for i in range(0, binding.words, LANES):
            warp = group.owner(i)[1] // LANES
            positions = tuple(binding.map_copy(i + lane) for lane in range(LANES))
            yield from self._global(operand, positions, step, warp)
            if self.local:
                yield self._shared(operand, positions, step, warp, Direction.FILL)

    def _registers(self, operand: Source, step: int) -> Iterator[Request]:
        if operand.staged and not self.local:
            return
        for warp in range(self.program.grid.rectangle.warps):
            for logical in range(WORDS):
                positions = tuple(operand.binding.position(warp, lane, logical) for lane in range(LANES))
                if operand.staged:
                    yield self._shared(operand, positions, step, warp, Direction.READ)
                else:
                    yield from self._global(operand, positions, step, warp)

    def _block(self, block: Block, step: int) -> Iterator[Request]:
        allocation = self.program.allocation
        for op in block.instructions:
            if op.code is Opcode.PACK:
                target = step + op.ahead
                if target < self.program.grid.depth.count:
                    yield from self._pack(allocation.operand(op.panel), target)
            elif op.code in (Opcode.GLOBAL, Opcode.LOCAL):
                yield from self._registers(allocation.operand(op.result.role), step)

    def _task(self, item):
        return self.program.grid.task(item)

    def _stores(self) -> Iterator[Request]:
        grid = self.program.grid
        first = self.tile * grid.block_size
        for warp in range(grid.rectangle.warps):
            tasks = [self._task(first + warp * LANES + lane) for lane in range(LANES)]
            destinations = [{dest.piece.logical: dest for dest in task.destinations} for task in tasks]
            for word in range(WORDS):
                stores = tuple(group.get(word) for group in destinations)
                if self.bases.bias is not None:
                    addresses = tuple(None if item is None else self.bases.bias + item.bias_byte
                                      for item in stores)
                    yield Request(self.tile, warp, None, Operand.BIAS, Direction.FETCH, 4, addresses)
                addresses = tuple(None if item is None else self.bases.result + item.output_byte
                                  for item in stores)
                yield Request(self.tile, warp, None, Operand.RESULT, Direction.WRITE, 4, addresses)

    def trace(self) -> Iterator[Request]:
        yield from self._block(self.program.begin, 0)
        for step in range(self.program.grid.depth.count):
            yield from self._block(self.program.loop, step)
        yield from self._stores()


def _bounds(program: Program, bases: Addresses | None, scope: Range, local: bool):
    if type(program) is not Program:
        raise InvalidIR("expected a checked SIMT matrix program")
    if bases is None:
        bases = Addresses.dense(program)
    if type(bases) is not Addresses:
        raise InvalidIR("expected matrix operand base addresses")
    bases.verify(program)
    for operand, address in zip(program.allocation.operands, (bases.a, bases.b)):
        if operand.binding.fetch is Fetch.WORD and address % 4:
            raise InvalidIR("trace base address cannot support packed word loads")
    stats = Counts.measure(program)
    return stats, bases, stats.resolve(program.grid.tiles, scope, local)


def _stream(program: Program, bases: Addresses, tiles: range, local: bool) -> Iterator[Request]:
    for tile in tiles:
        yield from WarpTrace(program, tile, bases, local).trace()


def requests(program: Program, *, bases: Addresses | None = None, scope: Range = Range(),
             local: bool = True) -> Iterator[Request]:
    """Admit all requested tiles before exposing the first request."""
    _, bases, tiles = _bounds(program, bases, scope, local)
    return _stream(program, bases, tiles, local)


def analyze(program: Program, *, bases: Addresses | None = None, scope: Range = Range(),
            model: CacheModel = CacheModel(), local: bool = True) -> Locality:
    if type(model) is not CacheModel:
        raise InvalidIR("expected a checked cache model")
    counts, bases, tiles = _bounds(program, bases, scope, local)
    stream = _stream(program, bases, tiles, local)
    grid = program.grid
    result = aggregate(stream, model, bases, grid.traversal, tiles, grid.tiles)
    geometry = program.selection.best.geometry
    if counts.local and local and not result.local:
        raise InvalidIR("missing staged WMMA trace")
    result.verify_counts(
        global_groups=counts.global_groups,
        local_groups=counts.local,
        local_passes=geometry.local_passes,
        local_worst=geometry.local_worst,
        read_bytes=geometry.input_bytes + geometry.bias_bytes,
        write_bytes=geometry.output_bytes,
    )
    return result
