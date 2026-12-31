# SPDX-License-Identifier: Apache-2.0
"""Warp memory traces and cache estimates for WGMMA.

Lane-based diagnostics include all global accesses and local pack writes.
Descriptor reads use the tile buffer and have distinct refill geometry.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Iterator

from ..ir import InvalidIR
from ..rv64x.matrix import LANES, Role
from ..simt.packing import Fetch as Packing, Position
from ..simt.trace import Counts, packed_requests
from ..tile.block import Split
from ..tile.locality import CacheModel, Locality, aggregate
from ..tile.trace import Addresses, Direction, Operand, Range, Request
from .fetch import Demand
from .instruction import ROWS
from .pipeline import Action
from .planner import Program


def counts(program: Program):
    """Launch-wide number of lane groups before applying tail masks."""
    if type(program) is not Program:
        raise InvalidIR("expected a WGMMA program")
    grid = program.grid
    inputs = 0
    for panel in (program.storage.left, program.storage.right):
        per_word = 1 if panel.fetch is Packing.WORD else grid.kind.packing
        inputs += panel.copies*per_word//LANES
    results = grid.tiles*grid.consumers*grid.width
    return Counts(inputs, results if program.product.bias else 0, results, program.cost.copy_groups)


@dataclass(frozen=True, slots=True)
class _Trace:
    program: Program
    bases: Addresses
    local: bool

    def pack(self, tile: int, step: int, role: Role):
        storage = self.program.storage
        panel = storage.binding(role)
        team = storage.workers.job(role).writers
        name = Operand.A if role is Role.A else Operand.B
        for start in range(0, panel.words, LANES):
            warp = team.owner(start)[1] // LANES
            group = tuple(panel.order.position(start+lane, panel.lines) for lane in range(LANES))
            yield from packed_requests(panel, group, step, warp, tile, self.bases)
            if self.local:
                base = storage.base(role, step)
                addresses = tuple(base + panel.slot(position)*4 for position in group)
                yield Request(tile, warp, step, name, Direction.FILL, 4, addresses)

    def direct(self, tile: int, step: int):
        panel = self.program.storage.left
        if panel.staged:
            return
        for warp in range(panel.grid.consumers):
            for reg in range(24, 28):
                positions = []
                for lane in range(LANES):
                    row, group = self.program.instruction.input_position(lane, reg)
                    positions.append(Position(ROWS*warp + row, group))
                yield from packed_requests(panel, tuple(positions), step, warp, tile, self.bases)

    def store(self, tile: int):
        grid = self.program.grid
        for warp in range(grid.consumers):
            table = {}
            for lane in range(LANES):
                for owner in grid.destinations(tile, warp, lane):
                    table[(owner.register, lane)] = owner
            for reg in range(grid.width):
                group = tuple(table.get((reg, lane)) for lane in range(LANES))
                if self.bases.bias is not None:
                    bias = tuple(self.bases.bias + v.bias if v else None for v in group)
                    yield Request(tile, warp, None, Operand.BIAS, Direction.FETCH, 4, bias)
                outputs = tuple(self.bases.result + v.offset if v else None for v in group)
                yield Request(tile, warp, None, Operand.RESULT, Direction.WRITE, 4, outputs)

    def stream(self, tiles: range):
        for tile in tiles:
            for event in self.program.pipeline.events():
                action = event.operation.action
                if action.copy:
                    yield from self.pack(tile, event.step, action.role)
                elif action is Action.ISSUE:
                    yield from self.direct(tile, event.step)
            yield from self.store(tile)


def _plan(program: Program, bases: Addresses | None, scope: Range, local: bool):
    groups = counts(program)
    tiles = groups.resolve(program.grid.tiles, scope, local)
    if bases is None:
        bases = Addresses.dense(program)
    if type(bases) is not Addresses:
        raise InvalidIR("expected WGMMA tensor base addresses")
    bases.verify(program)
    for panel, address in ((program.storage.left, bases.a), (program.storage.right, bases.b)):
        if panel.fetch is Packing.WORD and address % 4:
            raise InvalidIR("WGMMA packed word requires a four-byte trace base")
    return _Trace(program, bases, local), tiles, groups


def requests(program: Program, *, bases: Addresses | None = None,
             scope: Range = Range(), local: bool = True) -> Iterator[Request]:
    """Enumerate lane requests after checking the full range and request budget."""
    trace, tiles, _ = _plan(program, bases, scope, local)
    return trace.stream(tiles)


def _masks(split: Split):
    for length, count in split.pieces():
        yield (0 if length == split.tile else split.count-1), count


def representative_groups(program: Program):
    """Compress the product domain for mask analysis. Absolute cache tags are not preserved."""
    if type(program) is not Program:
        raise InvalidIR("expected a WGMMA program")
    trace = _Trace(program, Addresses.dense(program), True)
    grid = program.grid
    for row, rows in _masks(grid.rows):
        for col, columns in _masks(grid.columns):
            ordinal = grid.traversal.ordinal(row, col, grid.rows.count, grid.columns.count)
            copies = rows*columns*grid.product.batches
            for step, steps in _masks(grid.depth):
                for panel in program.storage.staged:
                    for request in trace.pack(ordinal, step, panel.role):
                        yield request, copies*steps
                for request in trace.direct(ordinal, step):
                    yield request, copies*steps
            for request in trace.store(ordinal):
                yield request, copies


@dataclass(frozen=True, slots=True)
class Analysis:
    """Global cache model, local bank arbitration and descriptor traffic in the same tile range."""

    lanes: Locality
    descriptor_words: int
    refills: Demand
    pack_writes: bool

    @property
    def complete(self):
        return self.lanes.complete

    def describe(self):
        return {
            "lanes": self.lanes.describe(),
            "pack_writes_traced": self.pack_writes,
            "descriptor_words_if_independent": self.descriptor_words,
            "descriptor_refills": self.refills.describe(),
        }


def analyze(program: Program, *, bases: Addresses | None = None,
            scope: Range = Range(), local: bool = True, model: CacheModel = CacheModel()):
    if type(model) is not CacheModel:
        raise InvalidIR("expected a WGMMA cache model")
    trace, tiles, groups = _plan(program, bases, scope, local)
    grid = program.grid
    report = aggregate(trace.stream(tiles), model, trace.bases, grid.traversal, tiles, grid.tiles)
    cost = program.cost
    if local and not report.local:
        raise InvalidIR("missing WGMMA local pack writes")
    report.verify_counts(
        global_groups=groups.global_groups,
        local_groups=groups.local,
        local_passes=cost.bank_passes,
        local_worst=max(binding.service.worst for binding in program.storage.staged),
        read_bytes=cost.input_bytes + cost.bias_bytes,
        write_bytes=cost.output_bytes,
    )
    if report.complete:
        loads = sum(group.active_lanes for group in report.globals if group.operand is not Operand.RESULT)
        if loads != cost.global_reads:
            raise InvalidIR("WGMMA cache trace active accesses differ from the plan")
    # The descriptor stream is independent of all outer and K masks.
    factor = len(tiles)

    def interval(total):
        if total % grid.tiles:
            raise InvalidIR("WGMMA descriptor demand is not tile-uniform")
        return total // grid.tiles * factor

    terms = {k: interval(v) for k, v in asdict(cost.refills).items() if k != "consumers"}
    demand = Demand(consumers=grid.consumers, **terms)
    return Analysis(report, interval(cost.descriptor_words), demand, local)
