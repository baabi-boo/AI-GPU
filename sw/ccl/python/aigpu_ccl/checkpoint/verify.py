# SPDX-License-Identifier: Apache-2.0
"""Assign complete owner streams to an independent group for parallel integrity checks."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import struct

from .. import _abi
from .._util import instance, integer, sequence
from ..managed import Receipt
from . import frames
from .catalog import Revision
from .manifest import Manifest

_COUNTERS = struct.Struct("<IIQ")


@dataclass(frozen=True, slots=True)
class Task:
    """One rank's verification responsibility in the recorded owner's rank space."""

    rank: int
    owners: tuple[int, ...]
    logical: int
    stored: int
    frames: int
    largest: int
    speed: int

    @property
    def weight(self):
        """Relative read-plus-decode load. Measured runtime is separate."""
        return Fraction(self.logical + self.stored, self.speed)


def _speeds(size, speeds):
    count = integer(size, "verifiers", _abi.MAX_RANKS, 1)
    if speeds is None:
        return (1,) * count
    entries = sequence(speeds, "verification throughput weights", count, count)
    return tuple(integer(value, "verification weight", 1 << 20, 1) for value in entries)


def _partition(parts, speeds):
    costs = {i: part.logical + part.stored for i, part in enumerate(parts) if part.logical}
    result = [[] for _ in speeds]
    load = [0] * len(speeds)
    # Largest owners first. Compare the post-assignment completion
    # estimate using exact weights so heterogeneous ranks agree.
    for owner, cost in sorted(costs.items(), key=lambda pair: (-pair[1], pair[0])):
        worker = min(range(len(speeds)),
                     key=lambda i: (Fraction(load[i] + cost, speeds[i]), load[i], i))
        load[worker] += cost
        result[worker].append(owner)
    return tuple(tuple(sorted(row)) for row in result)


def _task(rank, owners, record, speed):
    encoding = record.encoding
    parts = tuple(record.parts[i] for i in owners)
    total = sum(part.logical for part in parts)
    physical = sum(part.stored for part in parts)
    frames = sum(encoding.count(part.logical) for part in parts)
    largest = min(encoding.frame, max((part.logical for part in parts), default=0))
    return Task(rank, owners, total, physical, frames, largest, speed)


@dataclass(frozen=True, slots=True, init=False)
class Assignment:
    """Greedy verification schedule. Never splits an owner or reads its payload twice."""

    tasks: tuple[Task, ...]

    def __init__(self, record, size, *, speeds=None):
        instance(record, Manifest, "checkpoint manifest")
        weights = _speeds(size, speeds)
        owners = _partition(record.parts, weights)
        tasks = tuple(_task(i, row, record, weights[i]) for i, row in enumerate(owners))
        object.__setattr__(self, "tasks", tasks)

    @property
    def peak(self):
        return max(task.weight for task in self.tasks)

    @property
    def average(self):
        """Ideal divisible load per unit of aggregate relative throughput."""
        volume = sum(part.logical + part.stored for part in self.tasks)
        return Fraction(volume, sum(task.speed for task in self.tasks))

    def signature(self):
        return struct.pack(f"<{len(self.tasks)}I", *(part.speed for part in self.tasks))


@dataclass(frozen=True, slots=True)
class Verified:
    """The agreed global assignment and frame totals, plus the current rank receipt."""

    entry: Revision
    assignment: Assignment
    compressed: tuple[int, ...]
    receipt: Receipt

    @property
    def local(self):
        return self.assignment.tasks[self.receipt.rank]

    @property
    def frames(self):
        return sum(task.frames for task in self.assignment.tasks)

    @property
    def compressed_frames(self):
        return sum(self.compressed)


def run(tx, directory, record, entry, speeds):
    plan = Assignment(record, tx.size, speeds=speeds)
    tx.agree(b"VCHK", entry.encode(), plan.signature())
    task = plan.tasks[tx.rank]
    tx.budget.admit(task.largest * 4)
    compressed = logical = total = 0
    for owner in task.owners:
        with frames.opened(directory, record, owner) as reader:
            compressed += reader.audit()
            total += reader.count
            logical += reader.part.logical
    packet = _COUNTERS.pack(total, compressed, logical)
    records = tx._gather("verified", packet)
    counts = []
    for expected, message in zip(plan.tasks, records, strict=True):
        length, reduced, volume = _COUNTERS.unpack(message)
        if (length != expected.frames or volume != expected.logical or reduced > length
                or (reduced and not record.encoding.level)):
            raise ValueError("inconsistent checkpoint verification receipt")
        counts.append(reduced)
    tx.barrier("checked")
    return Verified(entry, plan, tuple(counts), tx.receipt())
