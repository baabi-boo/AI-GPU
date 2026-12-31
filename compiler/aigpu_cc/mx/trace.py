# SPDX-License-Identifier: Apache-2.0
"""Bounded simultaneous traces of MX packed data, validation reads and scale metadata."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, Mapping

from ..ir import InvalidIR
from ..ir.types import MAX_ADDRESS, integer
from ..rv64x.matrix import LANES, WORDS, Role
from ..tile.block import Split, ceil_div
from ..tile.locality import CacheModel, Locality, aggregate
from ..tile.shared import LINE_BYTES
from ..tile.trace import Direction, Operand, Range, Request
from .pipeline import Action
from .planner import Program
from .routes import Transfer, Window
from .storage import Panel


@dataclass(frozen=True, slots=True)
class Addresses:
    """Per-tensor arena offsets. Duplicate inputs must share an address."""

    a: int
    scale_a: int
    b: int
    scale_b: int
    result: int

    @classmethod
    def bind(cls, program: Program, positions: Mapping[str, int]):
        if type(program) is not Program or not isinstance(positions, Mapping):
            raise InvalidIR("expected an MX program and tensor address map")
        op = program.product.operation
        try:
            result = cls(*(positions[name] for name in (*op.inputs, op.name)))
        except KeyError as exc:
            raise InvalidIR(f"missing MX address for {exc}") from exc
        result.verify(program)
        return result

    @classmethod
    def dense(cls, program: Program):
        """Choose distinct cache line ranges for every named array in isolation."""
        if type(program) is not Program:
            raise InvalidIR("expected an MX program")
        op = program.product.operation
        cursor = 0
        bases = {}
        for name, spec in zip((*op.inputs, op.name), (*program.product.inputs, op.type), strict=True):
            if name not in bases:
                bases[name] = cursor
                cursor += ceil_div(spec.nbytes, LINE_BYTES) * LINE_BYTES
        return cls.bind(program, bases)

    def verify(self, program: Program):
        if type(program) is not Program:
            raise InvalidIR("expected an MX program")
        problem = program.product
        specs = *problem.inputs, problem.operation.type
        addresses = self.a, self.scale_a, self.b, self.scale_b, self.result
        alignments = (4 if problem.left.whole_words else 1, 1,
                      4 if problem.right.whole_words else 1, 1, 4)
        seen = {}
        for name, spec, start, alignment in zip((*problem.operation.inputs, problem.operation.name),
                                                specs, addresses, alignments, strict=True):
            integer(start, "MX trace address", 0, MAX_ADDRESS-spec.nbytes+1)
            if start % alignment:
                raise InvalidIR(f"MX trace base for {name} must be aligned to {alignment}")
            if seen.setdefault(name, start) != start:
                raise InvalidIR(f"inconsistent MX addresses for {name}")

    def values(self, panel: Panel):
        return self.a if panel.role is Role.A else self.b

    def scales(self, panel: Panel):
        return self.scale_a if panel.role is Role.A else self.scale_b


@dataclass(frozen=True, slots=True)
class Counts:
    """Logical warp requests per output tile, including fully masked operations."""

    values: int
    scales: int
    validation: int
    results: int
    local: int
    local_passes: int
    worst: int

    @property
    def global_groups(self):
        return self.values + self.scales + self.validation + self.results

    @classmethod
    def measure(cls, program: Program):
        if type(program) is not Program:
            raise InvalidIR("expected an MX program")
        grid = program.grid
        values = scales = checks = 0
        worst = 2  # consecutive LMEM metadata stores
        for panel in program.storage.panels:
            groups = panel.data_words // LANES if panel.staged else grid.rectangle.warps * WORDS
            reads = groups * grid.depth.count
            values += reads * (1 if panel.source.whole_words else 4)
            checks += reads
            scales += grid.depth.count * panel.groups * 4
            if panel.staged:
                worst = max(worst, panel.placement.total.worst)
        writes = grid.rectangle.warps * WORDS
        traffic = program.cost
        local = (traffic.left.local_groups + traffic.right.local_groups) // grid.tiles
        passes = traffic.local_requests // grid.tiles
        return cls(values, scales, checks, writes, local, passes, worst)

    def resolve(self, grid, scope: Range, local: bool):
        if type(scope) is not Range or type(local) is not bool:
            raise InvalidIR("expected MX trace range and local request flag")
        count = grid.tiles - scope.first if scope.count is None else scope.count
        integer(count, "MX trace tile count", 1, grid.tiles - scope.first)
        requests = count * (self.global_groups + (self.local if local else 0))
        if requests > scope.limit:
            raise InvalidIR(f"MX trace requires {requests} requests, limit is {scope.limit}")
        return range(scope.first, scope.first + count)


def _add(base: int, offset: int | None):
    return None if offset is None else base + offset


@dataclass(frozen=True, slots=True)
class _Trace:
    program: Program
    bases: Addresses
    local: bool

    def _global(self, panel: Panel, warp: int, words: tuple[Transfer, ...]) -> Iterator[Request]:
        """Masked lanes still occupy a position in each logical request."""
        tile, step = words[0].tile, words[0].step
        left = panel.role is Role.A
        if words[0].metadata:
            operand = Operand.SCALE_A if left else Operand.SCALE_B
            base = self.bases.scales(panel)
            width = 1
        else:
            scale = self.bases.scales(panel)
            validating = Operand.VALIDATE_A if left else Operand.VALIDATE_B
            groups = tuple(_add(scale, word.scale_byte) for word in words)
            yield Request(tile, warp, step, validating, Direction.FETCH, 1, groups)
            base = self.bases.values(panel)
            operand = Operand.A if left else Operand.B
            width = 4 if panel.source.whole_words else 1
        for part in range(0, 4, width):
            addresses = tuple(_add(base, word.bytes[part]) for word in words)
            yield Request(tile, warp, step, operand, Direction.FETCH, width, addresses)

    def _copy(self, window: Window, panel: Panel) -> Iterator[Request]:
        for first in range(0, panel.copies, LANES):
            words = tuple(window.copy(panel.role, first+lane) for lane in range(LANES))
            warp = words[0].writer.worker // LANES
            yield from self._global(panel, warp, words)
            if self.local:
                if words[0].metadata:
                    operand = Operand.SCALE_A if panel.role is Role.A else Operand.SCALE_B
                else:
                    operand = Operand.A if panel.role is Role.A else Operand.B
                offsets = tuple(word.writer.offset for word in words)
                yield Request(window.tile, warp, window.step, operand, Direction.FILL, 4, offsets)

    def _fragment(self, window: Window, panel: Panel) -> Iterator[Request]:
        if panel.staged and not self.local:
            return
        operand = Operand.A if panel.role is Role.A else Operand.B
        for index in range(WORDS):
            physical = panel.role.physical(index)
            for warp in self.program.storage.workers.consumers.warps:
                data = tuple(window.register(panel.role, warp, lane, physical) for lane in range(LANES))
                if panel.staged:
                    offsets = tuple(word.writer.offset for word in data)
                    yield Request(window.tile, warp, window.step, operand, Direction.READ, 4, offsets)
                else:
                    yield from self._global(panel, warp, data)

    def _loads(self, window: Window) -> Iterator[Request]:
        """A TCU_LD represents one uniform base and eight consecutive local words."""
        storage = self.program.storage
        for panel in storage.panels:
            operand = Operand.SCALE_A if panel.role is Role.A else Operand.SCALE_B
            for warp in storage.workers.consumers.warps:
                first = storage.metadata(panel.role, window.step, warp)
                offsets = tuple(first+lane*4 for lane in range(LANES))
                yield Request(window.tile, warp, window.step, operand, Direction.READ, 4, offsets)

    def _result(self, tile: int) -> Iterator[Request]:
        grid = self.program.grid
        offsets = {}
        for worker in self.program.storage.workers.consumers.threads:
            for owner in grid.destinations(tile, worker):
                offsets[worker, owner.logical] = self.bases.result + owner.output_byte
        for logical in range(WORDS):
            for warp in self.program.storage.workers.consumers.warps:
                group = tuple(offsets.get((warp*LANES+lane, logical)) for lane in range(LANES))
                yield Request(tile, warp, None, Operand.RESULT, Direction.WRITE, 4, group)

    def stream(self, tiles: range) -> Iterator[Request]:
        for tile in tiles:
            for event in self.program.pipeline.events():
                action = event.operation.action
                if action is Action.FENCE:
                    continue
                window = Window(self.program, tile, event.step)
                if action is Action.ISSUE:
                    for panel in self.program.storage.panels:
                        yield from self._fragment(window, panel)
                    if self.local:
                        yield from self._loads(window)
                else:
                    yield from self._copy(window, self.program.storage.panel(action.role))
            yield from self._result(tile)


def _bounds(program: Program, bases: Addresses | None, scope: Range, local: bool):
    counts = Counts.measure(program)
    tiles = counts.resolve(program.grid, scope, local)
    if bases is None:
        bases = Addresses.dense(program)
    elif type(bases) is not Addresses:
        raise InvalidIR("expected MX trace addresses")
    else:
        bases.verify(program)
    return _Trace(program, bases, local), tiles, counts


def requests(program: Program, *, bases: Addresses | None = None,
             scope: Range = Range(), local: bool = True) -> Iterator[Request]:
    """Trace a complete tile range, refusing work past the request budget before iteration."""
    trace, tiles, _ = _bounds(program, bases, scope, local)
    return trace.stream(tiles)


def _classes(split: Split):
    """Representative tile index and repetition count for each distinct extent."""
    for length, count in split.pieces():
        yield (0 if length == split.tile else split.count-1), count


def representatives(program: Program) -> Iterator[tuple[Request, int]]:
    """Weighted request samples for mask and bank studies, independent of grid size.

    A request has the same mask on all complete tiles along a given
    dimension, and neighboring panel bases differ by a whole number of
    bank words. Shifting a full request by such a base
    preserves its grant count. Global line occupancy lacks this property,
    so cache analysis always uses the actual stream.
    """
    trace = _Trace(program, Addresses.dense(program), True)
    grid = program.grid
    for row, rows in _classes(grid.rows):
        for column, columns in _classes(grid.columns):
            tile = grid.traversal.ordinal(row, column, grid.rows.count, grid.columns.count)
            weight = rows * columns * grid.product.batches
            for step, iterations in _classes(grid.depth):
                window = Window(program, tile, step)
                for panel in program.storage.panels:
                    for request in trace._copy(window, panel):
                        yield request, weight*iterations
                    for request in trace._fragment(window, panel):
                        yield request, weight*iterations
                for request in trace._loads(window):
                    yield request, weight*iterations
            for request in trace._result(tile):
                yield request, weight


def analyze(program: Program, *, bases: Addresses | None = None,
            scope: Range = Range(), local: bool = True, model: CacheModel = CacheModel()) -> Locality:
    if type(model) is not CacheModel:
        raise InvalidIR("expected an MX cache model")
    trace, tiles, counts = _bounds(program, bases, scope, local)
    grid = program.grid
    report = aggregate(trace.stream(tiles), model, trace.bases, grid.traversal, tiles, grid.tiles)
    report.verify_counts(
        global_groups=counts.global_groups*grid.tiles,
        local_groups=counts.local*grid.tiles,
        local_passes=counts.local_passes*grid.tiles,
        local_worst=counts.worst,
        read_bytes=program.cost.input_bytes,
        write_bytes=program.cost.output_bytes,
    )
    if report.complete:
        active = sum(item.active_lanes for item in report.globals)
        if active != program.cost.global_requests:
            raise InvalidIR("MX active lane count disagrees with predicted traffic")
    return report
