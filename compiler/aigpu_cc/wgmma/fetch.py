# SPDX-License-Identifier: Apache-2.0
"""Descriptor-driven tile-buffer fetches for the eight-lane B2 tile.

A holds one full K stripe per active warp. B holds two adjacent
block-major microtiles, or the two lines of a linear microtile.
A B refill can serve simultaneous warps positioned at the same K and N.
The model reports both ideal sharing and independent demand.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import Role
from ..tile.shared import LINE_BYTES
from .instruction import HALF_WORDS, ROWS, Descriptor, MicroOp, Source
from .storage import Storage


@dataclass(frozen=True, slots=True)
class Refill:
    role: Role
    descriptor: Descriptor
    half: int
    first_line: int
    count: int
    start: int
    stop: int
    bytes: tuple[int, ...]
    reads: int

    @property
    def lines(self):
        """Distinct local cache lines touched by this group of 32-bit words."""
        return tuple(sorted({byte // LINE_BYTES * LINE_BYTES for byte in self.bytes}))

    def describe(self):
        return {
            "role": self.role.value,
            "descriptor": self.descriptor.describe(),
            "k_half": self.half,
            "first_line": self.first_line,
            "count": self.count,
            "micro_ops": [self.start, self.stop],
            "words": self.bytes,
            "line_addresses": self.lines,
            "local_reads": self.reads,
        }


@dataclass(frozen=True, slots=True)
class Fetch:
    storage: Storage
    step: int
    warp: int
    local_origin: int = 0

    def __post_init__(self):
        if type(self.storage) is not Storage:
            raise InvalidIR("expected WGMMA storage")
        self.base(Role.B)

    def base(self, role: Role):
        return self.storage.descriptor(role, self.step, self.warp, local_origin=self.local_origin)

    def refill(self, role: Role, op: MicroOp):
        """Return the complete resident payload serving this micro-op."""
        if type(op) is not MicroOp or op.instruction != self.storage.grid.instruction:
            raise InvalidIR("expected a micro-op from this WGMMA")
        binding = self.storage.binding(role)
        desc = self.base(role)
        width = binding.stripe
        blocked = binding.layout is Source.BLOCK
        start = op.half*self.storage.grid.width
        if role is Role.A:
            first, count = 0, ROWS
            reads = 1 if blocked else ROWS
            stop = start + self.storage.grid.width
        else:
            count = 4 if blocked else 2
            first = (op.n*2//count)*count
            reads = 1 if blocked else 2
            start += first
            stop = start + count
        offsets = tuple(desc.address(line, op.group+inner, width)
                        for line in range(first, first+count) for inner in range(HALF_WORDS))
        return Refill(role, desc, op.half, first, count, start, stop, offsets, reads)

    def stream(self) -> Iterator[Refill]:
        """Emit one event per change of either resident key within one instruction."""
        last = {}
        for op in self.storage.grid.instruction.micro_ops():
            for binding in self.storage.staged:
                role = binding.role
                if op.ordinal >= last.get(role, 0):
                    refill = self.refill(role, op)
                    last[role] = refill.stop
                    yield refill

    def verify(self):
        """Every local input word must be fetched once and consumed before replacement."""
        seen = {panel.role: set() for panel in self.storage.staged}
        expected = {}
        ops = self.storage.grid.instruction.micro_ops()
        for refill in self.stream():
            role = refill.role
            if refill.start != expected.get(role, 0) or refill.stop > len(ops):
                raise InvalidIR("gap or overlap in WGMMA tile-buffer residence")
            expected[role] = refill.stop
            words = set(refill.bytes)
            if len(words) != len(refill.bytes) or words & seen[role]:
                raise InvalidIR("WGMMA duplicated local input words in a refill")
            seen[role].update(words)
            needed = set()
            panel = self.storage.binding(role)
            for op in ops[refill.start:refill.stop]:
                for line in op.lines(role):
                    for group in range(op.group, op.group+HALF_WORDS):
                        needed.add(refill.descriptor.address(line, group, panel.stripe))
            if needed != words:
                raise InvalidIR("WGMMA resident words disagree with their micro-ops")
        for panel in self.storage.staged:
            if expected[panel.role] != len(ops) or len(seen[panel.role]) != 4*panel.stripe:
                raise InvalidIR("incomplete WGMMA input stream")


@dataclass(frozen=True, slots=True)
class Demand:
    """Logical refills and local memory requests over one complete product."""

    left_refills: int
    left_reads: int
    right_refills_per_team: int
    right_reads_per_team: int
    consumers: int

    @classmethod
    def account(cls, storage: Storage):
        grid = storage.grid
        left_reads = left_count = right_reads = right_count = 0
        for refill in Fetch(storage, 0, 0).stream():
            if refill.role is Role.A:
                left_reads += refill.reads
                left_count += 1
            else:
                right_reads += refill.reads
                right_count += 1
        return cls(left_count*grid.issues, left_reads*grid.issues,
                   right_count*grid.steps, right_reads*grid.steps, grid.consumers)

    @property
    def shared_reads(self):
        return self.left_reads + self.right_reads_per_team

    @property
    def independent_reads(self):
        return self.left_reads + self.right_reads_per_team*self.consumers

    def estimate(self, simultaneous: int):
        """Assume a fixed number of synchronized warps advance together."""
        integer(simultaneous, "simultaneous WGMMA consumers", 1, self.consumers)
        groups = (self.consumers + simultaneous-1)//simultaneous
        return self.left_reads + self.right_reads_per_team*groups

    def describe(self):
        return {
            "left_refills": self.left_refills,
            "left_reads": self.left_reads,
            "right_refills_shared": self.right_refills_per_team,
            "right_reads_shared": self.right_reads_per_team,
            "reads_if_shared": self.shared_reads,
            "reads_if_independent": self.independent_reads,
            "reads_by_lockstep_group": {str(i): self.estimate(i) for i in range(1, self.consumers+1)},
        }
