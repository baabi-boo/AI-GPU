# SPDX-License-Identifier: Apache-2.0
"""Invert global, shared and lane addresses for an online attention reduction."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping

from ..ir import InvalidIR
from ..ir.types import MAX_ADDRESS, integer
from ..tile.block import LANES, ceil_div
from ..tile.shared import LINE_BYTES
from .grid import Task, Tile
from .planner import Program
from .problem import Operand, Row
from .storage import Cell


@dataclass(frozen=True, slots=True)
class Addresses:
    query: int
    key: int
    value: int
    mask: int | None
    output: int

    def base(self, operand: Operand):
        if type(operand) is not Operand:
            raise InvalidIR("invalid attention operand")
        address = getattr(self, operand.name.lower())
        if address is None:
            raise InvalidIR("trace requested a missing attention operand")
        return address

    def verify(self, program: Program):
        if type(program) is not Program:
            raise InvalidIR("expected an online attention program")
        p = program.problem
        if (self.mask is None) != (p.mask is None):
            raise InvalidIR("mask address and attention signature disagree")
        locations = {}
        for operand in Operand:
            if operand is Operand.MASK and p.mask is None:
                continue
            spec = p.spec(operand)
            start = self.base(operand)
            integer(start, "attention trace base", 0, MAX_ADDRESS-spec.nbytes+1)
            if start % spec.dtype.bytes:
                raise InvalidIR("attention trace base is not element-aligned")
            name = p.name(operand)
            if locations.setdefault(name, start) != start:
                raise InvalidIR("inconsistent addresses for a shared attention argument")

    @classmethod
    def bind(cls, program: Program, arenas: Mapping[str, int]):
        if type(program) is not Program or not isinstance(arenas, Mapping):
            raise InvalidIR("expected attention arena bindings")
        p = program.problem
        try:
            bases = tuple(arenas[name] for name in p.operation.inputs)
            result = cls(*bases[:3], bases[3] if p.mask else None, arenas[p.operation.name])
        except KeyError as exc:
            raise InvalidIR(f"missing attention allocation {exc}") from exc
        result.verify(program)
        return result

    @classmethod
    def dense(cls, program: Program):
        if type(program) is not Program:
            raise InvalidIR("expected an attention program")
        p = program.problem
        addresses = {}
        next_byte = 0
        for operand in Operand:
            if operand is Operand.MASK and p.mask is None:
                continue
            name = p.name(operand)
            if name not in addresses:
                addresses[name] = next_byte
                next_byte += ceil_div(p.spec(operand).nbytes, LINE_BYTES)*LINE_BYTES
        return cls.bind(program, addresses)


@dataclass(frozen=True, slots=True)
class Copy:
    """Each live element has one global fetch and one local store per tile step."""

    tile: int
    step: int
    cell: Cell
    worker: int
    iteration: int
    index: tuple[int, int, int, int] | None
    source: int | None

    @property
    def zero(self):
        return self.index is None

    @property
    def warp(self):
        return self.worker//LANES

    def describe(self):
        return {**asdict(self), "warp": self.warp, "bank": self.cell.bank, "zero": self.zero}


def copy(program: Program, tile: Tile, operand: Operand, step: int, ordinal: int):
    """Resolve a logical K or V pack iteration against the unpadded source."""
    storage = program.storage
    p = program.problem
    panel = storage.panel(operand)
    row, column = panel.position(ordinal)
    iteration, worker = storage.job(operand).writers.owner(ordinal)
    cell = storage.cell(operand, step, row, column)
    key = program.grid.keys.start(step)+row
    channel = column if operand is Operand.KEY else tile.channel+column
    feature_count = p.width if operand is Operand.KEY else p.channels
    point = offset = None
    if key < p.keys and channel < feature_count:
        point = tile.batch, tile.kv, key, channel
        offset = p.offset(operand, point)
    return Copy(tile.index, step, cell, worker, iteration, point, offset)


def producer(program: Program, tile_index: int, step: int, byte: int):
    if type(program) is not Program:
        raise InvalidIR("expected a checked attention program")
    tile = program.grid.tile(tile_index)
    integer(step, "attention step", 0, program.grid.keys.count-1)
    cell = program.storage.lookup(byte)
    if cell is None or cell.slot != step%program.storage.slots:
        raise InvalidIR("address is outside the selected attention step")
    panel = program.storage.panel(cell.operand)
    assignment = copy(program, tile, cell.operand, step, panel.ordinal(cell.row, cell.column))
    if assignment.cell != cell:
        raise InvalidIR("attention copy does not own the selected byte")
    return assignment


@dataclass(frozen=True, slots=True)
class Term:
    feature: int
    query_offset: int
    key: Copy

    def describe(self):
        return {
            "feature": self.feature, "lane": self.feature%LANES, "chunk": self.feature//LANES,
            "query_offset": self.query_offset, "key": self.key.describe(),
        }


@dataclass(frozen=True, slots=True)
class Route:
    output: Task
    channel: int
    output_offset: int
    key: int
    structurally_masked: bool
    mask_offset: int | None
    value: Copy
    score: tuple[Term, ...]
    publication_epoch: int
    consumption_epoch: int

    def describe(self):
        return {
            "task": self.output.describe(),
            "channel": self.channel,
            "output_offset": self.output_offset,
            "key": self.key,
            "structurally_masked": self.structurally_masked,
            "mask_offset": self.mask_offset,
            "value": self.value.describe(),
            "score": [t.describe() for t in self.score],
            "publication_epoch": self.publication_epoch,
            "consumption_epoch": self.consumption_epoch,
        }


def explain(program: Program, row: Row, channel: int, key: int):
    """Trace every score feature and one V contribution to a chosen output."""
    if type(program) is not Program:
        raise InvalidIR("expected an online attention program")
    p = program.problem
    owner = program.grid.owner(row, channel)
    tile = program.grid.tile(owner.task.tile)
    step, local_row = program.grid.keys.locate(key)

    def assignment(operand, column):
        byte = program.storage.cell(operand, step, local_row, column).byte
        fetch = producer(program, tile.index, step, byte)
        if fetch.zero:
            raise InvalidIR("zero-filled scratch cell contributes to an in-range feature")
        return fetch

    terms = tuple(Term(feature, p.offset(Operand.QUERY, row.point(feature)),
                       assignment(Operand.KEY, feature)) for feature in range(p.width))
    mask = p.offset(Operand.MASK, row.point(key)) if p.mask else None
    value = assignment(Operand.VALUE, channel-tile.channel)
    return Route(owner.task, channel, owner.store.offset, key, key not in p.interval(row.query), mask,
                 value, terms, program.pipeline.writer(step), program.pipeline.reader(step))
