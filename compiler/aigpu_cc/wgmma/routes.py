# SPDX-License-Identifier: Apache-2.0
"""Forward and reverse address, descriptor and register queries on scheduled WGMMA."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import LANES, Role
from ..simt.packing import Position, Read
from .fetch import Fetch, Refill
from .grid import Owner
from .instruction import BYTES_PER_LINE, K_WORDS, ROWS, MicroOp
from .planner import Program
from .storage import Binding


@dataclass(frozen=True, slots=True)
class Writer:
    warp: int
    lane: int
    round: int
    register: int | None

    @property
    def worker(self):
        return self.warp*LANES + self.lane


def writer(program: Program, binding: Binding, position: Position):
    """The unique thread and copy iteration producing this packed word."""
    if type(program) is not Program or type(binding) is not Binding:
        raise InvalidIR("expected WGMMA program and binding")
    storage = program.storage
    if storage.binding(binding.role) != binding:
        raise InvalidIR("binding belongs to another WGMMA program")
    binding._check(position)
    if binding.staged:
        ordinal = binding.order.ordinal(position, binding.lines)
        assignment = storage.workers.job(binding.role).writers
        iteration, worker = assignment.owner(ordinal)
        warp, lane = divmod(worker, LANES)
        return Writer(warp, lane, iteration, None)
    warp, row = divmod(position.line, ROWS)
    lane, register = program.instruction.input_register(row, position.group)
    return Writer(warp, lane, 0, register)


@dataclass(frozen=True, slots=True)
class Local:
    """CTA-relative byte ownership, with the interval of K steps sharing its slot."""

    role: Role
    byte: int
    slot: int
    position: Position
    first_consumer: int
    consumers: int
    producer: Writer
    period: int
    uses: int
    element: int
    byte_in_element: int

    def step(self, visit: int):
        if not self.uses:
            raise InvalidIR("local slot is allocated but never used for this K")
        return self.slot + self.period*integer(visit, "WGMMA slot use", 0, self.uses-1)

    def describe(self):
        return {
            **asdict(self),
            "last_step": self.step(self.uses-1) if self.uses else None,
            "first_step": self.slot if self.uses else None,
        }


def local(program: Program, byte: int):
    """Map any byte in the CTA allocation to the packing operation and all reader warps."""
    if type(program) is not Program:
        raise InvalidIR("expected a WGMMA program")
    storage = program.storage
    grid = program.grid
    integer(byte, "CTA-local byte", 0, storage.local_bytes-1)
    slot, offset = divmod(byte, storage.stride)
    binding = storage.left if offset < storage.left.local_bytes else storage.right
    if binding.role is Role.B:
        offset -= storage.left.local_bytes
    warp, within = divmod(offset, binding.stripe * BYTES_PER_LINE)
    # Decode relative to the first use. This also permits ownership
    # queries for a ring larger than the reduction.
    desc = storage.descriptor(binding.role, 0, warp)
    line, group, component = desc.locate(desc.offset + within, binding.stripe)
    position = Position(warp*binding.stripe+line, group)
    element, part = divmod(component, grid.kind.input.bytes)
    owner = writer(program, binding, position)
    visits = len(range(slot, grid.depth.count, storage.slots))
    result = Local(binding.role, byte, slot, position, warp, binding.readers, owner,
                   storage.slots, visits, element, part)
    if visits:
        base = storage.base(binding.role, result.step(0))
        if base + binding.slot(position)*4 + component != byte:
            raise InvalidIR("failed to invert a WGMMA local address")
    return result


@dataclass(frozen=True, slots=True)
class Word:
    """One packed input entering a micro-op, before choosing an element."""

    role: Role
    read: Read
    producer: Writer
    local_byte: int | None
    refill: Refill | None

    def describe(self):
        return {
            "role": self.role.value,
            "source": asdict(self.read),
            "writer": asdict(self.producer),
            "local_byte": self.local_byte,
            "descriptor": self.refill.descriptor.describe() if self.refill else None,
            "refill_at": self.refill.start if self.refill else None,
        }


def source(program: Program, role: Role, tile: int, step: int, warp: int, micro_op: MicroOp,
           lane: int, word: int):
    """Locate the two input words used by the given output lane and micro-op."""
    if type(program) is not Program or type(role) is not Role or role is Role.C:
        raise InvalidIR("expected a WGMMA program and input role")
    if type(micro_op) is not MicroOp or micro_op.instruction != program.instruction:
        raise InvalidIR("expected a micro-op from this WGMMA instruction")
    integer(warp, "WGMMA consumer warp", 0, program.grid.consumers-1)
    integer(lane, "WGMMA result lane", 0, LANES-1)
    integer(word, "word in K half", 0, 1)
    row, column = program.instruction.result_position(lane, micro_op.accumulator)
    local_line = row if role is Role.A else column
    line = warp*ROWS + row if role is Role.A else column
    group = micro_op.group + word
    position = Position(line, group)
    binding = program.storage.binding(role)
    read = binding.read(tile, step, position)
    owner = writer(program, binding, position)
    if not binding.staged:
        if owner.register != micro_op.left or owner.warp != warp:
            raise InvalidIR("WGMMA register consumer and source differ")
        return Word(role, read, owner, None, None)
    refill = Fetch(program.storage, step, warp).refill(role, micro_op)
    byte = refill.descriptor.address(local_line, group, binding.stripe)
    info = local(program, byte)
    if (byte not in refill.bytes or info.position != position or info.producer != owner
            or info.step(step // info.period) != step):
        raise InvalidIR("WGMMA descriptor does not point to its expected input")
    return Word(role, read, owner, byte, refill)


@dataclass(frozen=True, slots=True)
class Term:
    k: int
    step: int
    micro_op: int
    word: int
    element: int
    left: Word
    right: Word

    def describe(self):
        return {
            "k": self.k,
            "step": self.step,
            "micro_op": self.micro_op,
            "word": self.word,
            "element": self.element,
            "left": self.left.describe(),
            "right": self.right.describe(),
            "left_byte": self.left.read.offsets[self.element],
            "right_byte": self.right.read.offsets[self.element],
        }


@dataclass(frozen=True, slots=True)
class Route:
    owner: Owner
    terms: tuple[Term, ...]

    def describe(self):
        return {"owner": self.owner.describe(), "terms": [t.describe() for t in self.terms]}


def explain(program: Program, point: Mapping[str, int], *, start: int = 0,
            count: int | None = None, limit: int = 128):
    """Cross-check a bounded interval independently against the original affine maps."""
    if type(program) is not Program or not isinstance(point, Mapping):
        raise InvalidIR("expected a WGMMA program and output coordinate mapping")
    product = program.product
    owner = program.grid.owner(point)
    integer(start, "WGMMA reduction start", 0, product.k-1)
    count = product.k-start if count is None else count
    integer(count, "WGMMA term count", 1, product.k-start)
    if count > integer(limit, "WGMMA route limit", 1, 16384):
        raise InvalidIR(f"cannot explain {count} WGMMA terms within limit {limit}")
    terms = []
    cached = {}
    for k in range(start, start+count):
        step, sub = divmod(k, program.instruction.depth)
        group, element = divmod(sub, program.grid.kind.packing)
        half, word = divmod(group, K_WORDS//2)
        op = MicroOp(program.instruction, half, owner.register)
        if (step, group) not in cached:
            cached[(step, group)] = tuple(
                source(program, role, owner.tile, step, owner.warp, op, owner.lane, word)
                for role in (Role.A, Role.B)
            )
        a, b = cached[(step, group)]
        coordinates = {**point, "k": k}
        if (product.left.access.byte_offset(coordinates) != a.read.offsets[element]
                or product.right.access.byte_offset(coordinates) != b.read.offsets[element]):
            raise InvalidIR("WGMMA scalar origin differs from the product's affine map")
        terms.append(Term(k, step, op.ordinal, word, element, a, b))
    return Route(owner, tuple(terms))
