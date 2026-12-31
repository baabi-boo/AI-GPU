# SPDX-License-Identifier: Apache-2.0
"""Choose bank layouts for reusable packed operand words in CTA local memory."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from functools import lru_cache
from typing import Iterator

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import LANES, WORD_BYTES, WORDS, Role
from ..tile.banks import Banks, Layout, Requests
from ..tile.shared import LOCAL_LIMIT
from .packing import Binding, Fetch, Position
from .workers import Demand, Group, Partition, partition


class Staging(str, Enum):
    AUTO = "auto"
    DIRECT = "direct"
    LEFT = "left"
    RIGHT = "right"
    BOTH = "both"

    @property
    def roles(self) -> tuple[Role, ...]:
        if self is Staging.AUTO:
            raise InvalidIR("automatic WMMA staging is not an allocation")
        return {
            Staging.DIRECT: (),
            Staging.LEFT: (Role.A,),
            Staging.RIGHT: (Role.B,),
            Staging.BOTH: (Role.A, Role.B),
        }[self]


def _copies(lines: int, across: bool) -> Iterator[tuple[tuple[int, int], ...]]:
    for i in range(0, lines * WORDS, LANES):
        if across:
            yield tuple(((i + lane) % lines, (i + lane) // lines) for lane in range(LANES))
        else:
            yield tuple(divmod(i + lane, WORDS) for lane in range(LANES))


def _reads(lines: int) -> Iterator[tuple[tuple[int, int], ...]]:
    """Lane pairs consume adjacent K groups on the same input line.

    A and B traverse these requests in a different order, with the same
    multiplicities for each position.
    """
    for first in range(0, lines, LANES // 2):
        for group in range(0, WORDS, 2):
            yield tuple((first + lane // 2, group + lane % 2) for lane in range(LANES))


@dataclass(frozen=True, slots=True)
class Placement:
    layout: Layout
    copy: Requests
    read: Requests

    @property
    def total(self) -> Requests:
        return self.copy + self.read

    @property
    def rank(self) -> tuple[int, ...]:
        shift = self.layout.xor_shift
        # Prefer fewer replays, then layouts with shorter address expressions.
        return (self.total.replays, self.total.worst, int(shift is not None),
                int(self.layout.interleave), int(self.layout.transpose),
                shift if shift is not None else 0)

    def describe(self) -> dict:
        return {
            "layout": self.layout.describe(),
            "writes_per_step": asdict(self.copy),
            "reads_per_step": asdict(self.read),
        }


@lru_cache(maxsize=128)
def choose(lines: int, across: bool, reuse: int) -> Placement:
    """Cache finite layout searches by their physical access patterns."""
    if type(across) is not bool or integer(lines, "packed input lines", LANES, 64) % LANES:
        raise InvalidIR("invalid WMMA input geometry")
    integer(reuse, "warps sharing a packed panel", 1, 8)
    copies = tuple(_copies(lines, across))
    reads = tuple(_reads(lines))
    banks = Banks()
    best = None
    for transpose in (False, True):
        for interleave in (False, True):
            shifts = (None, 0, 1, 2, 3) if interleave else (None,)
            for shift in shifts:
                layout = Layout(lines, WORDS, WORD_BYTES, banks, transpose, interleave, shift)
                stores = Requests.analyze(layout, copies, reading=False)
                loads = Requests.analyze(layout, reads, reading=True).scale(reuse)
                candidate = Placement(layout, stores, loads)
                if best is None or candidate.rank < best.rank:
                    best = candidate
    best.layout.verify()
    return best


@dataclass(frozen=True, slots=True)
class Operand:
    binding: Binding
    placement: Placement | None

    def __post_init__(self):
        if type(self.binding) is not Binding:
            raise InvalidIR("expected a checked packed binding")
        binding = self.binding
        if self.placement is not None:
            if type(self.placement) is not Placement:
                raise InvalidIR("expected a checked local placement")
            if self.placement != choose(binding.lines, binding.copy_across_lines, binding.sharing):
                raise InvalidIR("local placement differs from the packed operand mapping")

    @classmethod
    def allocate(cls, binding: Binding, staged: bool) -> Operand:
        placement = choose(binding.lines, binding.copy_across_lines, binding.sharing) if staged else None
        return cls(binding, placement)

    @property
    def role(self) -> Role:
        return self.binding.role

    @property
    def staged(self) -> bool:
        return self.placement is not None

    @property
    def local_bytes(self) -> int:
        return self.placement.layout.bytes if self.staged else 0

    @property
    def repeats(self) -> int:
        """Global reads per physical CTA input word."""
        return 1 if self.staged else self.binding.sharing

    @property
    def global_bytes(self) -> int:
        return self.binding.packed_bytes * self.repeats

    @property
    def global_reads(self) -> int:
        return self.binding.requests * self.repeats

    @property
    def packed_words(self) -> int:
        return self.binding.copies * self.repeats

    @property
    def local_traffic(self) -> Requests:
        return self.placement.total if self.staged else Requests()

    def read_positions(self) -> Iterator[tuple[tuple[int, int], ...]]:
        for warp in range(self.binding.grid.rectangle.warps):
            for word in range(WORDS):
                positions = (self.binding.position(warp, lane, word) for lane in range(LANES))
                yield tuple((p.line, p.group) for p in positions)

    def verify(self):
        self.binding.verify()
        if self.staged:
            layout = self.placement.layout
            writes = []
            for i in range(0, self.binding.words, LANES):
                positions = [self.binding.map_copy(i + lane) for lane in range(LANES)]
                writes.append(tuple((p.line, p.group) for p in positions))
            if self.placement.copy != Requests.analyze(layout, writes, reading=False):
                raise InvalidIR("predicted and issued bank writes disagree")
            if self.placement.read != Requests.analyze(layout, self.read_positions(), reading=True):
                raise InvalidIR("predicted and issued bank reads disagree")

    def describe(self) -> dict:
        return {
            "binding": self.binding.describe(),
            "placement": self.placement.describe() if self.staged else None,
            "global_bytes": self.global_bytes,
            "global_reads": self.global_reads,
            "packed_words": self.packed_words,
        }


@dataclass(frozen=True, slots=True)
class Allocation:
    """One local address space per CTA, containing zero, one or two packed panels."""

    left: Operand
    right: Operand
    slots: int
    workers: Partition = field(init=False)

    def __post_init__(self):
        if (type(self.left) is not Operand or self.left.role is not Role.A
                or type(self.right) is not Operand or self.right.role is not Role.B):
            raise InvalidIR("expected A and B matrix operands")
        if self.left.binding.grid != self.right.binding.grid:
            raise InvalidIR("matrix operands use different grids")
        if self.stride:
            integer(self.slots, "local panel slots", 1, 2)
        elif type(self.slots) is not int or self.slots != 0:
            raise InvalidIR("direct WMMA cannot allocate local panel slots")
        if self.local_bytes > LOCAL_LIMIT:
            raise InvalidIR("WMMA local allocation exceeds hardware capacity")
        jobs = tuple(
            Demand(op.role, op.binding.words,
                   1 if op.binding.fetch is Fetch.WORD else op.binding.fragment.packing)
            for op in self.staged
        )
        work = partition(self.grid.rectangle.warps, self.grid.producers, jobs)
        object.__setattr__(self, "workers", work)

    @classmethod
    def create(cls, left: Binding, right: Binding, staging: Staging, slots: int) -> Allocation:
        roles = staging.roles
        return cls(Operand.allocate(left, Role.A in roles), Operand.allocate(right, Role.B in roles),
                   slots if roles else 0)

    @property
    def grid(self):
        return self.left.binding.grid

    @property
    def operands(self) -> tuple[Operand, Operand]:
        return self.left, self.right

    def operand(self, role: Role) -> Operand:
        if role is Role.A:
            return self.left
        if role is Role.B:
            return self.right
        raise InvalidIR("not a packed WMMA input role")

    @property
    def staged(self) -> tuple[Operand, ...]:
        return tuple(item for item in self.operands if item.staged)

    @property
    def mode(self) -> Staging:
        if self.left.staged:
            return Staging.BOTH if self.right.staged else Staging.LEFT
        return Staging.RIGHT if self.right.staged else Staging.DIRECT

    @property
    def stride(self) -> int:
        return self.left.local_bytes + self.right.local_bytes

    @property
    def local_bytes(self) -> int:
        return self.stride * self.slots

    def base(self, role: Role, slot: int) -> int:
        if not self.operand(role).staged:
            raise InvalidIR("direct WMMA operand has no local address")
        integer(slot, "staging slot", 0, self.slots - 1)
        return self.stride * slot + (self.left.local_bytes if role is Role.B else 0)

    def address(self, role: Role, slot: int, position: Position) -> int:
        base = self.base(role, slot)
        layout = self.operand(role).placement.layout
        return base + layout.address(position.line, position.group)

    def writers(self, role: Role) -> Group:
        return self.workers.job(role).writers

    def copier(self, role: Role, position: Position) -> tuple[int, int]:
        return self.writers(role).owner(self.operand(role).binding.copy_index(position))

    def copies_by(self, role: Role, worker: int) -> Iterator[Position]:
        binding = self.operand(role).binding
        for ordinal in self.writers(role).assignments(worker, binding.words):
            yield binding.map_copy(ordinal)

    def decode(self, offset: int) -> tuple[Role, int, Position]:
        integer(offset, "packed local address", 0, self.local_bytes - WORD_BYTES)
        if offset % WORD_BYTES:
            raise InvalidIR("unaligned local address")
        slot, within = divmod(offset, self.stride)
        role = Role.A if within < self.left.local_bytes else Role.B
        index = (offset - self.base(role, slot)) // WORD_BYTES
        position = self.operand(role).placement.layout.position(index)
        if position is None:
            raise InvalidIR("local address belongs to panel padding")
        return role, slot, Position(*position)

    def verify(self):
        self.workers.verify()
        for operand in self.operands:
            operand.verify()
            if operand.staged:
                for slot in range(self.slots):
                    for index in range(operand.binding.words):
                        pos = operand.binding.map_copy(index)
                        addr = self.address(operand.role, slot, pos)
                        if self.decode(addr) != (operand.role, slot, pos):
                            raise InvalidIR("WMMA local allocation aliases distinct packed words")

    def describe(self) -> dict:
        return {
            "staging": self.mode.value,
            "left": self.left.describe(),
            "right": self.right.describe(),
            "slots": self.slots,
            "slot_stride": self.stride,
            "local_bytes": self.local_bytes,
            "workers": self.workers.describe(),
        }
