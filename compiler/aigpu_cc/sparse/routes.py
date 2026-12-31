# SPDX-License-Identifier: Apache-2.0
"""Bidirectional routes through sparse packing, selector packets and warp micro-ops."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import Role
from .codec import Packed
from .instruction import MicroOp, logical
from .metadata import locate
from .schedule import Panel, Program


@dataclass(frozen=True, slots=True)
class Writer:
    thread: int
    iteration: int
    local_byte: int

    @property
    def lane(self):
        return self.thread % 8

    @property
    def warp(self):
        return self.thread // 8


@dataclass(frozen=True, slots=True)
class Transfer:
    """One packed input word and the source tensor offsets that feed it."""

    role: Role
    line: int
    group: int
    elements: tuple[int | None, ...]
    copy: Writer | None

    @property
    def local_byte(self):
        return None if self.copy is None else self.copy.local_byte


@dataclass(frozen=True, slots=True)
class Selector:
    """One packed metadata word assembled from up to eight global U8 selectors."""

    row_warp: int
    lane: int
    sources: tuple[int | None, ...]
    copy: Writer


@dataclass(frozen=True, slots=True)
class Window:
    program: Program
    tile: int
    step: int

    def __post_init__(self):
        if type(self.program) is not Program:
            raise InvalidIR("expected a sparse program")
        self.program.grid.window(self.tile)
        self.program.grid.depth.start(self.step)

    @property
    def area(self):
        return self.program.grid.window(self.tile)

    @property
    def base(self):
        s = self.program.storage
        return (self.step % s.slots)*s.stride

    def writer(self, ordinal: int, local_byte: int):
        turn, thread = self.program.grid.writers.owner(ordinal)
        return Writer(thread, turn, self.base+local_byte)

    def selector(self, ordinal: int):
        """Map the eight loads in one selector-pack loop to actual mask tensor offsets."""
        storage = self.program.storage
        integer(ordinal, "sparse packet word", 0, storage.metadata_words-1)
        outer, lane = divmod(ordinal, 8)
        area = self.area
        p = self.program.problem
        size = p.kind.packing
        first = area.row + 8*outer + (lane%4//2)*4 + (lane//4)*(8//size)
        start = self.step*(size*2)+(lane%2)*size
        offsets = []
        for i in range(8):
            row, index = first+i//size, start+i%size
            if lane >= 2*size or row >= p.m or index >= p.geometry.groups:
                offsets.append(None)
                continue
            point = p.source(1, area.batch, row, index)
            offsets.append(p.inputs[1].byte_offset(point))
        return Selector(outer, lane, tuple(offsets), self.writer(ordinal, 4*ordinal))

    def transfer(self, panel: Panel, line: int, group: int):
        storage = self.program.storage
        if type(panel) is not Panel or panel not in storage.panels:
            raise InvalidIR("expected an operand panel from this program")
        slot = panel.slot(line, group)
        p = self.program.problem
        area = self.area
        a = panel.role is Role.A
        source = p.inputs[panel.port]
        outer = line+(area.row if a else area.column)
        depth = p.geometry.width if a else p.k
        first = (self.step*panel.groups+group)*p.kind.packing
        offsets = []
        for index in range(first, first+p.kind.packing):
            if outer >= (p.m if a else p.n) or index >= depth:
                offsets.append(None)
            else:
                point = p.source(panel.port, area.batch, outer, index)
                offsets.append(source.byte_offset(point))
        if panel.word_access and any(o is not None for o in offsets):
            if (offsets[0] is None or offsets[0] % 4 or tuple(offsets) !=
                    tuple(range(offsets[0], offsets[0]+4, source.dtype.bytes))):
                raise InvalidIR("sparse word access is not a contiguous aligned word")
        copy = None
        if panel.staged:
            copy = self.writer(line*panel.groups+group, storage.offset(panel)+4*slot)
        return Transfer(panel.role, line, group, tuple(offsets), copy)

    def fragment(self, panel: Panel, warp: int, lane: int, fpr: int):
        if type(panel) is not Panel:
            raise InvalidIR("expected an operand panel")
        y, x = self.program.grid.rectangle.coordinates(warp)
        line, group = panel.location(lane, logical(panel.role, fpr))
        start = (y if panel.role is Role.A else x)*8
        return self.transfer(panel, start+line, group)


@dataclass(frozen=True, slots=True)
class Field:
    port: int
    point: tuple[int, ...]
    source_byte: int
    local_word_byte: int | None
    writer: int | None
    lane: int
    register: int | None
    bit: int


@dataclass(frozen=True, slots=True)
class Route:
    tile: int
    warp: int
    step: int
    row: int
    column: int
    k: int
    accumulator_lane: int
    operation: MicroOp
    mask: int
    selector: Field
    right: Field
    left: Field | None
    output_byte: int

    @property
    def selected(self):
        return self.left is not None

    def describe(self):
        return {**asdict(self), "selected": self.selected, "operation": self.operation.describe()}


def explain(program: Program, packed: Packed, point: tuple[int, ...], k: int):
    """Trace one candidate product. A rejected K still occupies a dense B register."""
    if type(program) is not Program or type(packed) is not Packed:
        raise InvalidIR("expected a sparse program and packed left operand")
    p = program.problem
    if (packed.values.type, packed.masks.type) != p.inputs[:2] or packed.length != p.k:
        raise InvalidIR("packed operand does not match the sparse program")
    g = program.grid
    task, dest = g.owner(point)
    batch, row, column = p.cell(point)
    step, offset = g.depth.locate(k)
    size = p.kind.packing
    pair, element = divmod(offset, 2*size)
    op = MicroOp(row%8//4, column%8//2, pair//2)
    if op.destination(task.lane) != (row%8, column%8) or op.registers[2] != dest.fpr:
        raise InvalidIR("sparse route does not terminate in the destination register")
    a, b_lo, b_hi = op.sources(task.lane, pair%2)
    b = b_lo if element < size else b_hi
    metadata = locate(p.kind, row%8, offset)
    window = Window(program, task.tile, step)
    tag_index = p.source(1, batch, row, k//4)
    tag_byte = p.inputs[1].byte_offset(tag_index)
    mask = packed.masks.data[tag_byte]
    outer = g.rectangle.coordinates(task.warp)[0]
    packet = window.selector(outer*8+metadata.lane)
    if tag_byte not in packet.sources or metadata.bank != op.bank:
        raise InvalidIR("selector byte does not contribute to the expected bank")
    tag = Field(1, tag_index, tag_byte, packet.copy.local_byte, packet.copy.thread,
                metadata.lane, None, metadata.bit)

    def field(panel, line, slot, lane, fpr):
        transfer = window.fragment(panel, task.warp, lane, fpr)
        position = p.source(panel.port, batch, line, slot)
        byte = p.inputs[panel.port].byte_offset(position)
        if byte != transfer.elements[slot%size]:
            raise InvalidIR("sparse register does not contain this operand")
        owner = transfer.copy.thread if transfer.copy is not None else None
        return Field(panel.port, position, byte, transfer.local_byte, owner, lane, fpr,
                     (slot%size)*p.kind.input.bits)

    right = field(program.storage.right, column, k, b, op.registers[1])
    index = p.geometry.compressed_index(k, mask)
    left = None if index is None else field(program.storage.left, row, index, a, op.registers[0])
    return Route(task.tile, task.warp, step, row, column, k, task.lane, op, mask, tag,
                 right, left, dest.byte)
