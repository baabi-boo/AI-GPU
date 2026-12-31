# SPDX-License-Identifier: Apache-2.0
"""Invert MX data and microscale paths down to exact bytes, lanes and FPRs."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import LANES, WORDS, MicroOp, Role
from .grid import Owner
from .planner import Program
from .problem import expand_batch


@dataclass(frozen=True, slots=True)
class Writer:
    """One word in CTA local memory. Offset is in bytes from the CTA's LMEM base."""

    offset: int
    worker: int
    iteration: int
    ordinal: int

    @classmethod
    def for_word(cls, program: Program, role: Role, step: int, ordinal: int):
        storage = program.storage
        panel = storage.panel(role)
        integer(ordinal, "MX pack ordinal", 0, panel.copies-1)
        job = storage.workers.job(role)
        iteration, worker = job.writers.owner(ordinal)
        if ordinal < panel.metadata_words:
            word = ordinal
        else:
            word = panel.data_slot(*panel.coordinates(ordinal))
        offset = storage.base(role, step) + word * 4
        return cls(offset, worker, iteration, ordinal)


@dataclass(frozen=True, slots=True)
class Transfer:
    """Masked slots are None. Offsets are relative to the corresponding tensor."""

    role: Role
    step: int
    tile: int
    line: int
    slot: int
    metadata: bool
    bytes: tuple[int | None, ...]
    scale_byte: int | None
    writer: Writer | None

    @property
    def active(self):
        return sum(v is not None for v in self.bytes)


@dataclass(frozen=True, slots=True)
class Window:
    """One CTA output tile with a fixed local metadata ring slot."""

    program: Program
    tile: int
    step: int

    def __post_init__(self):
        if type(self.program) is not Program:
            raise InvalidIR("expected a checked MX program")
        grid = self.program.grid
        integer(self.tile, "MX tile", 0, grid.tiles-1)
        integer(self.step, "MX K tile", 0, grid.depth.count-1)

    @property
    def area(self):
        return self.program.grid.window(self.tile)

    @property
    def batch(self):
        return expand_batch(self.area.batch, self.program.product.batch)

    def origin(self, role: Role):
        self.program.product.operand(role)
        return self.area.row if role is Role.A else self.area.column

    def _factor(self, role: Role, line: int, group: int):
        source = self.program.product.operand(role)
        if line >= source.lines or group >= source.blocks.groups:
            return None
        return source.scale_offset(self.batch, line, group)

    def metadata(self, role: Role, word: int):
        """Describe the cooperative write of four little-endian group scales."""
        panel = self.program.storage.panel(role)
        integer(word, "MX scale word", 0, panel.metadata_words-1)
        block = self.step * self.program.instruction.factors
        origin = self.origin(role)
        offsets = []
        for subword in range(4):
            cell = panel.metadata(word, subword)
            if cell is None:
                offsets.append(None)
            else:
                line, group = cell
                offsets.append(self._factor(role, origin + line, block + group))
        writer = Writer.for_word(self.program, role, self.step, word)
        return Transfer(role, self.step, self.tile, origin + (word//8)*8, word, True, tuple(offsets), None, writer)

    def data(self, role: Role, local: int, word: int):
        """Describe a single packed register, including byte and nibble tails."""
        panel = self.program.storage.panel(role)
        integer(local, "MX panel line", 0, panel.lines-1)
        integer(word, "MX line word", 0, WORDS-1)
        source = panel.source
        line = self.origin(role) + local
        offset = self.step*32 + word*4
        batch = self.batch
        addresses = tuple(
            source.value_offset(batch, line, offset+i)
            if line < source.lines and offset+i < source.blocks.width else None
            for i in range(4)
        )
        scale = None if addresses[0] is None else self._factor(role, line, offset // source.blocks.format.group_bytes)
        writer = None
        if panel.staged:
            ordinal = local + word*panel.lines if panel.across else word + local*WORDS
            writer = Writer.for_word(self.program, role, self.step, panel.metadata_words + ordinal)
        return Transfer(role, self.step, self.tile, line, word, False, addresses, scale, writer)

    def copy(self, role: Role, ordinal: int):
        panel = self.program.storage.panel(role)
        integer(ordinal, "MX pack ordinal", 0, panel.copies-1)
        if ordinal < panel.metadata_words:
            return self.metadata(role, ordinal)
        return self.data(role, *panel.coordinates(ordinal))

    def local(self, offset: int):
        """Find the active data or metadata word containing an arbitrary LMEM byte."""
        storage = self.program.storage
        integer(offset, "MX local byte", 0, storage.local_bytes-1)
        for panel in storage.panels:
            delta = offset - storage.base(panel.role, self.step)
            if not 0 <= delta < panel.bytes:
                continue
            word = delta//4
            if word < panel.metadata_words:
                return self.metadata(panel.role, word)
            # Layout inversion here is deliberately independent of the
            # forward mapping. The physical panel has at most 512 words.
            for ordinal in range(panel.metadata_words, panel.copies):
                if panel.data_slot(*panel.coordinates(ordinal)) == word:
                    return self.copy(panel.role, ordinal)
        raise InvalidIR("address outside the active MX pipeline slot")

    def register(self, role: Role, warp: int, lane: int, register: int):
        panel = self.program.storage.panel(role)
        line, group = panel.position(lane, role.logical(register))
        return self.data(role, panel.warp_base(warp)*8 + line, group)


@dataclass(frozen=True, slots=True)
class Source:
    operand: Role
    logical_index: tuple[int, ...]
    data_byte: int
    bit: int
    scale_byte: int
    lane: int
    register: int
    bit_in_register: int
    scale_in_metadata: int
    metadata_writer: Writer
    data_writer: Writer | None


@dataclass(frozen=True, slots=True)
class Route:
    owner: Owner
    k: int
    step: int
    micro_op: MicroOp
    left: Source
    right: Source

    def describe(self):
        return {**asdict(self), "micro_op": self.micro_op.describe(), "owner": self.owner.describe()}


def explain(program: Program, index: tuple[int, ...], k: int):
    """Route a logical term both ways and reject disagreements with the physical ABI."""
    if type(program) is not Program:
        raise InvalidIR("expected an MX matrix program")
    owner = program.grid.owner(index)
    step, depth = program.grid.depth.locate(k)
    matrix = program.instruction
    cell, element = divmod(depth, matrix.scalar_slots)
    owner_m, owner_n = divmod(owner.logical, 4)
    op = MicroOp(owner_m, owner_n, cell//2)
    window = Window(program, owner.tile, step)
    if op.c_register != owner.physical or op.destination(owner.lane) != (index[-2]%8, index[-1]%8):
        raise InvalidIR("MX destination register mismatch")

    def source(role):
        panel = program.storage.panel(role)
        value = panel.source
        lane, register = (op.source_a if role is Role.A else op.source_b)(owner.lane, cell%2)
        data = window.register(role, owner.warp, lane, register)
        expected_line = index[-2] if role is Role.A else index[-1]
        word, byte = panel.location(expected_line - window.origin(role), depth // matrix.format.group)
        meta = window.metadata(role, word)
        group = panel.warp_base(owner.warp)
        scale_in_metadata = (word - group*LANES)*4 + byte
        batch = value.blocks.shape[:-2]
        suffix = index[len(program.product.batch)-len(batch):-2]
        broadcast = tuple(0 if size == 1 else b for b, size in zip(suffix, batch, strict=True))
        tail = (expected_line, k) if value.k_last else (k, expected_line)
        point = (*broadcast, *tail)
        location = value.blocks.locate(point, values=value.values, scales=value.scales)
        part, bit = divmod(element*matrix.format.bits, 8)
        if (data.line != expected_line or data.slot != cell or data.bytes[part] != location.byte
                or location.bit != bit or location.scale != data.scale_byte or location.scale != meta.bytes[byte]):
            raise InvalidIR("MX scalar address disagrees with the register or metadata load")
        if meta.writer.offset + byte != program.storage.metadata(role, step, owner.warp) + scale_in_metadata:
            raise InvalidIR("MX metadata register and pack destination disagree")
        return Source(role, point, location.byte, bit, location.scale, lane, register, element*matrix.format.bits,
                      scale_in_metadata, meta.writer, data.writer)

    return Route(owner, k, step, op, source(Role.A), source(Role.B))


@dataclass(frozen=True, slots=True)
class Task:
    item: int
    tile: int
    grid_thread: int
    worker: int
    warp: int
    lane: int
    consumer: bool
    copies_left: tuple[int, ...]
    copies_right: tuple[int, ...]
    destinations: tuple[Owner, ...]

    @classmethod
    def decode(cls, program: Program, item: int):
        if type(program) is not Program:
            raise InvalidIR("expected an MX matrix program")
        grid = program.grid
        tile, worker = divmod(integer(item, "MX item", 0, grid.items-1), grid.block_size)
        warp, lane = divmod(worker, LANES)
        participant = program.storage.workers.warp(warp)

        def copies(panel):
            group = program.storage.workers.job(panel.role).writers
            return tuple(group.assignments(worker, panel.copies)) if worker in group.threads else ()

        return cls(item, tile, item % (grid.blocks * grid.block_size), worker, warp, lane, participant.consumer,
                   copies(program.storage.left), copies(program.storage.right),
                   tuple(grid.destinations(tile, worker)))

    def describe(self):
        return asdict(self)
