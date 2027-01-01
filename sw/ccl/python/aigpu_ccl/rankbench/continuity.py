# SPDX-License-Identifier: Apache-2.0
"""Partition-independent observations at a ranker checkpoint boundary.

Hash each logical field in global 8 KiB blocks. An owner sends only
SHA-256 digests of blocks entirely inside its interval. For split
blocks, owners exchange the participating bytes in global order.
Every worker reconstructs the same root without collecting the model.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
import struct

import numpy as np

from .._util import instance
from ..managed.protocol import Transaction
from ..ranker.schedule import partition
from ..replicated import buffers

BLOCK = 8192
FRAME = 16384
DIGEST = 32
# One in-progress split block and the byte slices, assembled digests
# and gathered data of one bounded metadata record.
SCRATCH = BLOCK + 4 * FRAME


def digest(value):
    if type(value) is not str or not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("expected a lowercase 64-digit SHA-256 observation")
    return value


@dataclass(frozen=True, slots=True)
class Boundary:
    """Logical optimizer state and held-out rankings, including each raw score bit."""

    state: str
    answers: str

    def __post_init__(self):
        digest(self.state)
        digest(self.answers)


@dataclass(frozen=True, slots=True)
class Segment:
    """A piece of one owner's byte interval in its global field."""

    owner: int
    offset: int
    length: int
    whole: bool

    @property
    def packet_bytes(self):
        return (self.length // BLOCK) * DIGEST if self.whole else self.length

    def packet(self, local):
        values = local[self.offset:self.offset + self.length]
        if len(values) != self.length:
            raise ValueError("segment outside the local field")
        if not self.whole:
            return bytes(values)
        message = bytearray(self.packet_bytes)
        for start in range(0, self.length, BLOCK):
            pos = (start // BLOCK) * DIGEST
            message[pos:pos + DIGEST] = hashlib.sha256(values[start:start + BLOCK]).digest()
        return bytes(message)


@dataclass(frozen=True, slots=True)
class Field:
    """One fixed-width stream partitioned into contiguous owner intervals."""

    name: str
    intervals: tuple[tuple[int, int], ...]
    rows: int
    width: int

    def __post_init__(self):
        if self.rows < 1 or self.width < 1:
            raise ValueError("fields must contain at least one byte")
        cursor = 0
        for start, end, _ in self.ordered():
            if start != cursor or end < start:
                raise ValueError("ownership intervals must be disjoint and contiguous")
            cursor = end
        if cursor != self.rows:
            raise ValueError("ownership intervals do not cover the field")

    def ordered(self):
        return sorted((start, end, worker) for worker, (start, end) in enumerate(self.intervals)
                      if end != start)

    def size(self, worker):
        start, end = self.intervals[worker]
        return (end - start) * self.width

    def segments(self):
        for first, last, worker in self.ordered():
            start = first * self.width
            length = (last - first) * self.width
            pos = min(-start % BLOCK, length)
            if pos:
                yield Segment(worker, 0, pos, False)
            while length - pos >= BLOCK:
                count = min((length - pos) // BLOCK, FRAME // DIGEST)
                yield Segment(worker, pos, count * BLOCK, True)
                pos += count * BLOCK
            if length > pos:
                yield Segment(worker, pos, length - pos, False)

    @property
    def packet_bytes(self):
        return sum(item.packet_bytes for item in self.segments())

    def _bytes(self, rank, value):
        length = self.size(rank)
        if not length:
            if value is not None and value.nbytes:
                raise ValueError(f"unexpected {self.name} input on empty rank")
            return memoryview(b"")
        if (type(value) is not np.ndarray or value.nbytes != length
                or not value.flags.c_contiguous or value.dtype.hasobject):
            raise ValueError(f"expected {length} contiguous bytes for {self.name}")
        return memoryview(value).cast("B")

    def append(self, tx, root, local):
        source = self._bytes(tx.rank, local)
        root.update(self.name.encode("ascii") + b"\0")
        root.update(struct.pack("<QQ", self.rows, self.width))
        tail = bytearray()
        for segment in self.segments():
            data = segment.packet(source) if tx.rank == segment.owner else b""
            message = tx.root(segment.owner, data)
            if len(message) != segment.packet_bytes:
                raise ValueError("incorrect continuity packet size")
            if segment.whole:
                if tail:
                    raise RuntimeError("incomplete split block before a whole block")
                root.update(message)
            else:
                tail.extend(message)
                if len(tail) == BLOCK:
                    root.update(hashlib.sha256(tail).digest())
                    tail.clear()
        if tail:
            root.update(hashlib.sha256(tail).digest())


def state_fields(trainer):
    """Sealed forward model, FP32 histories, row counters and the update clock."""
    table = trainer.table
    slots = trainer.optimizer.layout.storage
    row_ranges = tuple(table.interval(rank) for rank in range(table.size))
    yield Field("weights", row_ranges, table.rows, table.width * table.scalar.width)
    for name, field in sorted(slots.items()):
        intervals = tuple((box.origin[0], box.stop[0]) for box in field.mapping.boxes)
        yield Field(name, intervals, field.shape[0], field.layout.nbytes // field.shape[0])


def answer_fields(trainer, depth):
    """Ranked IDs and scores, including canonical -1 and -infinity suffix padding."""
    rows = trainer.sessions.validation
    size = trainer.table.size
    ranges = tuple(partition(rows, rank, size) for rank in range(size))
    for key in ("ids", "scores"):
        yield Field(key, ranges, rows, 8 * depth)


def _start(tx, kind, trainer, updates, expected, context=b""):
    stamp = struct.pack("<Q", updates)
    required = b"" if expected is None else bytes.fromhex(digest(expected))
    tx.agree(kind, trainer.identity, stamp, required, context)
    tx.admit_root(FRAME)
    return hashlib.sha256(b"AI-GPU/rankbench/v1" + kind + trainer.identity + stamp + context)


def _finish(tx, root, expected, name):
    value = root.digest()
    tx._equal("boundary", value)
    if expected is not None and value.hex() != expected:
        raise ValueError(f"{name} changed across restart")
    return value.hex(), tx.receipt()


def state(group, trainer, saved, expected, limits):
    """Collectively compare the materialized state against a previous observation."""
    with group._transaction() as comm:
        tx = Transaction(group, comm, limits.call, limits.budget, trainer.table.size)
        saved._check(trainer.optimizer.layout, tx.rank)
        root = _start(tx, b"RSTA", trainer, saved.updates, expected)
        fields = iter(state_fields(trainer))
        with tx.reserve(SCRATCH) as budget:
            with saved.model() as model:
                budget.admit(model.local.logical_bytes)
                params = buffers.capture(model, model.local, None, budget)
                next(fields).append(tx, root, params.get(trainer.table.name))
                del params
            data = saved._read(budget)
            for field in fields:
                field.append(tx, root, data.get(field.name))
        return _finish(tx, root, expected, "model or optimizer state")


def answers(group, trainer, validation, expected, limits):
    """Compare complete held-out outputs before any updates in the new worker set."""
    with group._transaction() as comm:
        tx = Transaction(group, comm, limits.call, limits.budget, trainer.table.size)
        matches = validation.matches
        instance(matches.ids, np.ndarray, "held-out item IDs")
        depth = struct.pack("<I", matches.k)
        root = _start(tx, b"RANS", trainer, validation.updates, expected, depth)
        held = matches.ids.nbytes + matches.scores.nbytes + matches.counts.nbytes
        tx.budget.admit(SCRATCH + held)
        for field in answer_fields(trainer, matches.k):
            field.append(tx, root, getattr(matches, field.name))
        return _finish(tx, root, expected, "held-out predictions")
