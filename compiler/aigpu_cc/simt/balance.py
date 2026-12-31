# SPDX-License-Identifier: Apache-2.0
"""Exact static work and traffic by physical CTA warp over an entire launch.

The product domain can have millions of tiles. Collapsing complete rows,
columns and depth steps leaves at most eight distinct valid tile extents.
Counts include masked copy groups and empty consumer tiles. None of the
derived quantities is a prediction of elapsed cycles.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Iterator

from ..ir import InvalidIR
from ..rv64x.matrix import LANES, WORD_BYTES, WORDS, Role
from ..tile.block import Split
from .grid import Grid
from .ir import Program
from .packing import Binding, Fetch, Position
from .placement import Allocation, Operand


@dataclass(frozen=True, slots=True)
class Visibility:
    full: int
    partial: int
    empty: int
    active_scalars: int

    @property
    def active_tiles(self) -> int:
        return self.full + self.partial

    @property
    def tiles(self) -> int:
        return self.active_tiles + self.empty


def _live(split: Split, index: int) -> int:
    """Number of outer iterations in which an inner coordinate is visible."""
    return sum(times for length, times in split.pieces() if index < length)


def _stores(grid: Grid, warp: int) -> Visibility:
    if warp >= grid.rectangle.warps:
        return Visibility(0, 0, grid.tiles, 0)
    row, column = grid.rectangle.coordinates(warp)
    full = empty = partial = scalars = 0
    for height, rows in grid.rows.pieces():
        for width, columns in grid.columns.pieces():
            count = grid.product.batches * rows * columns
            m = max(0, min(height - row * 8, 8))
            n = max(0, min(width - column * 8, 8))
            scalars += count * m * n
            if not m or not n:
                empty += count
            elif m * n == 64:
                full += count
            else:
                partial += count
    return Visibility(full, partial, empty, scalars)


def _elements(binding: Binding, pos: Position) -> int:
    """Live source scalars for a given CTA packed position, summed over all tiles."""
    grid = binding.grid
    axis = grid.rows if binding.role is Role.A else grid.columns
    outer = _live(axis, pos.line) * binding.blocks_reading
    width = binding.fragment.packing
    depth = sum(_live(grid.depth, pos.group * width + i) for i in range(width))
    return outer * depth * grid.product.batches


def _word_groups(allocation: Allocation, operand: Operand, warp: int) -> Iterator[tuple[Position, ...]]:
    binding = operand.binding
    if operand.staged:
        writers = allocation.writers(operand.role)
        if warp in writers.warps:
            for first in writers.assignments(warp * LANES, binding.words):
                yield tuple(binding.map_copy(first + i) for i in range(LANES))
    elif warp in allocation.workers.consumers.warps:
        yield from _register_reads(binding, warp)


def _register_reads(binding: Binding, warp: int) -> Iterator[tuple[Position, ...]]:
    for logical in range(WORDS):
        yield tuple(binding.position(warp, lane, logical) for lane in range(LANES))


def _passes(operand: Operand, positions: tuple[Position, ...], *, reading: bool) -> int:
    layout = operand.placement.layout
    addresses = (layout.address(pos.line, pos.group) for pos in positions)
    return layout.banks.passes(addresses, reading=reading)


@dataclass(frozen=True, slots=True)
class Transport:
    """Global lane reads, hidden bytes, and local arbitration counts for one operand."""

    packed_words: int
    global_groups: int
    global_reads: int
    global_bytes: int
    inactive_scalars: int
    local_fill_groups: int
    local_read_groups: int
    bank_passes: int

    @property
    def local_groups(self) -> int:
        return self.local_fill_groups + self.local_read_groups

    @property
    def inactive_requests(self) -> int:
        return self.global_groups * LANES - self.global_reads

    @property
    def extra_passes(self) -> int:
        return self.bank_passes - self.local_groups

    @classmethod
    def collect(cls, allocation: Allocation, operand: Operand, warp: int) -> Transport:
        binding = operand.binding
        width = binding.fragment.packing
        weight = allocation.grid.depth.count * allocation.grid.tiles
        groups = elements = fills = reads = grants = 0
        for positions in _word_groups(allocation, operand, warp):
            groups += weight
            elements += sum(_elements(binding, pos) for pos in positions)
            if operand.staged:
                fills += weight
                grants += weight * _passes(operand, positions, reading=False)
        if operand.staged and warp in allocation.workers.consumers.warps:
            for positions in _register_reads(binding, warp):
                reads += weight
                grants += weight * _passes(operand, positions, reading=True)
        words = groups * LANES
        hidden = words * width - elements
        actual = elements
        if binding.fetch is Fetch.WORD:
            if elements % width:
                raise InvalidIR("unaligned tail in an indivisible WMMA word")
            actual //= width
        else:
            groups *= width
        result = cls(words, groups, actual, elements * binding.fragment.dtype.bytes,
                     hidden, fills, reads, grants)
        if result.extra_passes < 0 or result.inactive_requests < 0 or hidden < 0:
            raise InvalidIR("negative WMMA request or arbitration count")
        return result

    def __add__(self, other: Transport) -> Transport:
        if type(other) is not Transport:
            return NotImplemented
        return Transport(*(getattr(self, f.name) + getattr(other, f.name) for f in fields(self)))

    def describe(self) -> dict:
        return {**asdict(self), "inactive_requests": self.inactive_requests,
                "extra_passes": self.extra_passes}


@dataclass(frozen=True, slots=True)
class WarpLoad:
    warp: int
    consumer: bool
    left: Transport
    right: Transport
    stores: Visibility
    bias_reads: int
    matrices: int
    issued_macs: int
    useful_macs: int
    barriers: int

    @classmethod
    def calculate(cls, program: Program, warp: int) -> WarpLoad:
        grid = program.grid
        workers = program.allocation.workers
        consumer = workers.warp(warp).consumer
        stores = _stores(grid, warp)
        left = Transport.collect(program.allocation, program.allocation.left, warp)
        right = Transport.collect(program.allocation, program.allocation.right, warp)
        matrices = grid.depth.count * grid.tiles if consumer else 0
        issue = matrices * 64 * grid.kind.depth
        useful = stores.active_scalars * grid.product.k
        bias = stores.active_scalars if grid.product.bias else 0
        barriers = program.selection.best.geometry.fences
        if stores.tiles != grid.tiles or useful > issue:
            raise InvalidIR("inconsistent static warp utilization")
        return cls(warp, consumer, left, right, stores, bias, matrices, issue, useful, barriers)

    @property
    def reads(self) -> int:
        return self.left.global_reads + self.right.global_reads + self.bias_reads

    @property
    def bytes(self) -> int:
        return (self.left.global_bytes + self.right.global_bytes
                + WORD_BYTES * (self.bias_reads + self.stores.active_scalars))

    @property
    def local_passes(self) -> int:
        return self.left.bank_passes + self.right.bank_passes

    def describe(self) -> dict:
        return {
            **asdict(self),
            "left": self.left.describe(),
            "right": self.right.describe(),
            "global_reads": self.reads,
            "global_bytes": self.bytes,
            "inactive_macs": self.issued_macs - self.useful_macs,
        }


@dataclass(frozen=True, slots=True)
class Spread:
    """Distribution over CTA warp indices, including warps with zero work."""

    minimum: int
    maximum: int
    total: int
    peaks: tuple[int, ...]

    @classmethod
    def collect(cls, warps: tuple[WarpLoad, ...], field: str) -> Spread:
        values = [getattr(load, field) for load in warps]
        highest = max(values)
        peaks = tuple(i for i, value in enumerate(values) if highest and value == highest)
        return cls(min(values), highest, sum(values), peaks)


@dataclass(frozen=True, slots=True)
class Balance:
    warps: tuple[WarpLoad, ...]
    persistent_rounds: int
    blocks_final_round: int
    producer_warps: int

    def verify(self, program: Program):
        grid = program.grid
        geometry = program.selection.best.geometry
        if len(self.warps) != grid.warps or self.producer_warps != grid.producers:
            raise InvalidIR("static balance has the wrong number of warps")
        if (self.persistent_rounds - 1) * grid.blocks + self.blocks_final_round != grid.tiles:
            raise InvalidIR("persistent CTA rounds do not cover all tiles")
        for load in self.warps:
            if load.barriers != geometry.fences:
                raise InvalidIR("warps cannot diverge around CTA barriers")
        expected = {
            "reads": geometry.global_reads,
            "bytes": geometry.input_bytes + geometry.output_bytes + geometry.bias_bytes,
            "issued_macs": grid.issued_macs,
            "useful_macs": grid.product.macs,
            "matrices": geometry.reductions,
            "local_passes": geometry.local_passes,
        }
        for field, count in expected.items():
            if Spread.collect(self.warps, field).total != count:
                raise InvalidIR(f"per-warp {field} differs from matrix geometry")
        if sum(w.stores.active_tiles for w in self.warps) != grid.active_warps:
            raise InvalidIR("warp store activity disagrees with the grid")
        parts = [w.left + w.right for w in self.warps]
        if sum(p.local_groups for p in parts) != geometry.local_groups:
            raise InvalidIR("packed WMMA bank request count differs from geometry")
        if sum(p.inactive_scalars for p in parts) != geometry.masked_scalars:
            raise InvalidIR("masked WMMA input count differs from geometry")
        if sum(p.packed_words for p in parts) != geometry.packed_words:
            raise InvalidIR("packed WMMA word count differs from geometry")

    def describe(self) -> dict:
        properties = ("reads", "bytes", "matrices", "local_passes", "issued_macs", "useful_macs")
        return {
            "scope": "static count by CTA warp index across the complete launch",
            "warps": [load.describe() for load in self.warps],
            "producer_warps": self.producer_warps,
            "persistent_rounds": self.persistent_rounds,
            "blocks_final_round": self.blocks_final_round,
            "spread": {key: asdict(Spread.collect(self.warps, key)) for key in properties},
        }


def balance(program: Program) -> Balance:
    """Compute and reconcile a launch-wide warp breakdown without materializing a trace."""
    if type(program) is not Program:
        raise InvalidIR("expected a checked SIMT matrix program")
    grid = program.grid
    rounds, tail = divmod(grid.tiles - 1, grid.blocks)
    rows = tuple(WarpLoad.calculate(program, warp) for warp in range(grid.warps))
    result = Balance(rows, rounds + 1, tail + 1, grid.producers)
    result.verify(program)
    return result
