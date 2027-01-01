# SPDX-License-Identifier: Apache-2.0
"""Exact compound operation agreement, admission and measured socket traffic."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, fields, replace
import struct

from aigpu_drm import ImageLimits
from aigpu_drm.tensor import Limits

from .._util import instance, integer
from ..group import Group
from ..records import Statistics
from ..transport import Call, Report, Traffic


@dataclass(frozen=True, slots=True)
class Budget:
    """Local host limits in addition to the CCL session, plan and board budgets."""

    image: ImageLimits = ImageLimits()
    tensor: Limits = Limits()
    arrays: int = 256 << 20
    signature: int = 8 << 20

    def __post_init__(self):
        instance(self.image, ImageLimits, "image limits")._record()
        instance(self.tensor, Limits, "tensor limits")
        object.__setattr__(self, "arrays", integer(self.arrays, "logical arrays", 1 << 32, 1))
        object.__setattr__(self, "signature", integer(self.signature, "signature", 16 << 20, 1))

    def admit(self, request):
        if request > self.arrays:
            raise ValueError(f"operation requires {request} logical array bytes, limit is {self.arrays}")


@dataclass(frozen=True, slots=True)
class Stage:
    """One native transport call. Tensor statistics are global across ranks."""

    kind: str
    report: Report
    totals: Statistics | None = None
    saturated: int = 0


@dataclass(frozen=True, slots=True)
class Receipt:
    """Every completed round of one rank's successful operation, in sequence order."""

    rank: int
    size: int
    stages: tuple[Stage, ...]
    signature_bytes: int

    @property
    def first(self):
        return self.stages[0].report.sequence

    @property
    def last(self):
        return self.stages[-1].report.sequence

    @property
    def traffic(self):
        """Socket bytes include metadata as well as payload, and are local to this rank."""
        return Traffic(*(sum(getattr(item.report.traffic, field.name) for item in self.stages)
                         for field in fields(Traffic)))

    @property
    def tensor_totals(self):
        """One sum over the globally agreed statistics of each data operation."""
        tensors = tuple(item.totals for item in self.stages if item.totals is not None)
        return Statistics(*(sum(getattr(item, field.name) for item in tensors)
                            for field in fields(Statistics)))

    @property
    def elapsed_ns(self):
        """Time inside the native rank operations. Excludes host packing and file I/O."""
        return sum(item.report.elapsed_ns for item in self.stages)


_MAGIC = b"AMG1"
_PREFIX = struct.Struct("<4s4sII")
_FRAME = 16 << 10


def encode(parts):
    """Concatenate unambiguous byte fields under little-endian 32-bit lengths."""
    return b"".join(struct.pack("<I", len(part)) + part for part in parts)


class Transaction:
    """Borrow one Group transaction for an entire multi-round operation."""

    def __init__(self, group, comm, call, budget, size):
        self.group = instance(group, Group, "group")
        self.comm = comm
        self.call = instance(call, Call, "call")
        self.budget = instance(budget, Budget, "budget")
        self.stages = []
        self.signature_bytes = 0
        if self.group.size != size:
            raise ValueError("group size differs from placement")

    @property
    def rank(self):
        return self.group.rank

    @property
    def size(self):
        return self.group.size

    @contextmanager
    def reserve(self, held_bytes):
        """Charge live parent arrays while a nested phase admits its own temporaries."""
        budget = self.budget
        amount = integer(held_bytes, "retained bytes", 1 << 63)
        budget.admit(amount + 1)
        self.budget = replace(budget, arrays=budget.arrays - amount)
        try:
            yield self.budget
        finally:
            self.budget = budget

    def _gather(self, kind, data):
        metadata = self.group.session._gather(self.comm, data, self.call)
        self.stages.append(Stage(kind, metadata.report))
        return metadata.records

    def _equal(self, kind, data):
        records = self._gather(kind, data)
        for rank, received in enumerate(records):
            if received != data:
                raise ValueError(f"{kind} differs between rank {self.rank} and rank {rank}")

    def agree(self, kind, *parts):
        """Agree first on frame count and then on every byte of operational metadata."""
        width = sum(len(block) + 4 for block in parts)
        if width > self.budget.signature:
            raise ValueError("operation signature exceeds the configured byte budget")
        limits = self.group.session.limits
        room = (limits.gathered_bytes - 4 * (self.size + 1)) // self.size
        chunk = min(_FRAME, limits.metadata_bytes, room, max(1, width))
        if min(limits.metadata_bytes, room) < _PREFIX.size:
            raise ValueError("insufficient metadata room for group operation")
        frames = (width + chunk - 1) // chunk
        if frames > 4096:
            raise ValueError("signature exceeds comparison frame count")
        self._equal("operation", _PREFIX.pack(_MAGIC, kind, width, frames))
        # Different local limits could otherwise lead to unequal
        # segmentations with the same number of frames. Exact length
        # comparison of the first payload rejects such a disagreement.
        data = encode(parts)
        for cursor in range(0, len(data), chunk):
            self._equal("signature", data[cursor:cursor + chunk])
        self.signature_bytes += width

    def admit_root(self, length):
        """Validate the metadata budget for a single nonempty sender before publication."""
        limits = self.group.session.limits
        if (length > limits.metadata_bytes
                or length + 4 * (self.size + 1) > limits.gathered_bytes):
            raise ValueError("insufficient metadata room for the leader record")

    def root(self, leader, payload):
        """Gather one leader's result while checking that every other sender sent no bytes."""
        if type(payload) is not bytes or (self.rank != leader and payload):
            raise ValueError("only the leader may supply the record")
        received = self._gather("record", payload)
        if any(data for i, data in enumerate(received) if i != leader):
            raise ValueError("expected a single leader record")
        return received[leader]

    def execute(self, request, source):
        """Use the owning group's topology, manifest cache and native backend."""
        with self.group._program(request) as program:
            result = program._execute(self.comm, self.rank, source, None, self.call)
        self.stages.append(Stage(request.operation, result.report, result.totals, result.local_saturated))
        return result.output

    def barrier(self, name="ready"):
        report = self.group.session._barrier(self.comm, self.call)
        self.stages.append(Stage(name, report))

    def receipt(self):
        records = tuple(self.stages)
        if not records:
            raise RuntimeError("incomplete group transaction")
        return Receipt(self.rank, self.size, records, self.signature_bytes)
