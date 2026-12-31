# SPDX-License-Identifier: Apache-2.0
"""Explain packed words, panel writers and arithmetic lanes for one matrix output."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.fragments import Piece
from ..rv64x.matrix import MicroOp, Role
from .grid import Destination, Task
from .ir import Program
from .packing import Read


@dataclass(frozen=True, slots=True)
class Source:
    """A packed matrix word and the global thread responsible for fetching it."""

    role: Role
    warp: int
    register: Piece
    transfer: Read
    loader_thread: int
    copy_iteration: int | None
    local_byte: int | None
    bank: int | None

    @property
    def global_byte(self) -> int | None:
        return self.transfer.offsets[self.register.slot]

    def describe(self) -> dict:
        return {**asdict(self), "global_byte": self.global_byte}


def source(program: Program, role: Role, tile: int, step: int, warp: int,
           lane: int, physical: int, slot: int) -> Source:
    """Trace one physical FPR subword through direct or staged loading."""
    if type(program) is not Program:
        raise InvalidIR("expected a checked SIMT matrix program")
    operand = program.allocation.operand(role)
    binding = operand.binding
    logical = role.logical(physical)
    piece = binding.fragment.piece(lane, logical, slot)
    position = binding.position(warp, lane, logical)
    transfer = binding.read(tile, step, position)
    if operand.staged:
        ring = step % program.allocation.slots
        local = program.allocation.address(role, ring, position)
        bank = operand.placement.layout.banks.bank(local)
        iteration, worker = program.allocation.copier(role, position)
    else:
        local = bank = iteration = None
        worker = warp * 8 + lane
    return Source(role, warp, piece, transfer, worker, iteration, local, bank)


@dataclass(frozen=True, slots=True)
class Term:
    """A single reduction coordinate and both of its packed input scalars."""

    k: int
    step: int
    operation: MicroOp
    word: int
    slot: int
    left: Source
    right: Source

    def describe(self) -> dict:
        return {
            "k": self.k, "step": self.step, "op": self.operation.describe(),
            "word": self.word, "slot": self.slot,
            "left": self.left.describe(), "right": self.right.describe(),
        }


@dataclass(frozen=True, slots=True)
class Route:
    task: Task
    destination: Destination
    terms: tuple[Term, ...]

    def describe(self) -> dict:
        return {
            "task": self.task.describe(), "destination": asdict(self.destination),
            "terms": [t.describe() for t in self.terms],
        }


def explain(program: Program, point: Mapping[str, int], *, start: int = 0,
            count: int | None = None, limit: int = 512) -> Route:
    """Invert a logical output into its owner and micro-op broadcasts."""
    if type(program) is not Program:
        raise InvalidIR("expected a checked SIMT matrix program")
    limit = integer(limit, "contribution trace limit", 1, 65536)
    grid = program.grid
    task, dest = grid.owner(point)
    start = integer(start, "first traced reduction coordinate", 0, grid.product.k - 1)
    if count is None:
        count = grid.product.k - start
    integer(count, "traced reduction coordinates", 1, grid.product.k - start)
    if count > limit:
        raise InvalidIR(f"WMMA route requires {count} terms, limit is {limit}")
    terms = []
    for k in range(start, start + count):
        step, inner = grid.depth.locate(k)
        packed, slot = divmod(inner, grid.kind.packing)
        depth, word = divmod(packed, 2)
        op = MicroOp(dest.piece.row // 4, dest.piece.column // 2, depth)
        if (op.destination(task.lane) != (dest.piece.row, dest.piece.column)
                or op.c_register != dest.piece.physical):
            raise InvalidIR("matrix micro-op differs from accumulator ownership")
        a = source(program, Role.A, task.tile, step, task.warp, *op.source_a(task.lane, word), slot)
        b = source(program, Role.B, task.tile, step, task.warp, *op.source_b(task.lane, word), slot)
        coordinate = {**point, "k": k}
        if (a.global_byte != grid.product.left.access.byte_offset(coordinate)
                or b.global_byte != grid.product.right.access.byte_offset(coordinate)):
            raise InvalidIR("register broadcast differs from TensorIR operand addresses")
        terms.append(Term(k, step, op, word, slot, a, b))
    return Route(task, dest, tuple(terms))


def local_owner(program: Program, byte: int) -> dict:
    """Invert a physical local word into its ring position, producer and all readers."""
    role, ring, pos = program.allocation.decode(byte)
    operand = program.allocation.operand(role)
    binding = operand.binding
    iteration, worker = program.allocation.copier(role, pos)
    readers = []
    for warp, lane, word in binding.consumers(pos):
        readers.append({"warp": warp, "lane": lane, "logical": word, "fpr": role.physical(word)})
    return {
        "operand": role.value,
        "ring_slot": ring,
        "first_step": ring if ring < program.grid.depth.count else None,
        "step_stride": program.allocation.slots,
        "position": asdict(pos),
        "writer_thread": worker,
        "copy_iteration": iteration,
        "bank": operand.placement.layout.banks.bank(byte),
        "readers": readers,
    }
