# SPDX-License-Identifier: Apache-2.0
"""Byte-exact comparisons between full replicas without publishing their values."""

from __future__ import annotations

from dataclasses import dataclass
import struct

import numpy as np

from ..managed.protocol import Receipt
from .buffers import _receive, capture, pack, view


_RECORD = struct.Struct("<QIIQ")


@dataclass(frozen=True, slots=True)
class Difference:
    """Number of different storage bytes and the first differing element in bucket order."""

    rank: int
    bytes: int
    name: str
    coordinate: tuple[int, ...]
    byte: int


@dataclass(frozen=True, slots=True)
class Comparison:
    """Comparisons of every rank with one selected full replica."""

    root: int
    logical_bytes: int
    differences: tuple[Difference, ...]
    receipt: Receipt

    @property
    def equal(self):
        return not self.differences

    def check(self):
        """Raise locally after successful communication, leaving the session usable."""
        if self.differences:
            raise Diverged(self)
        return self


class Diverged(ValueError):
    """At least one replica differs from the selected reference."""

    def __init__(self, report):
        self.report = report
        mismatch = report.differences[0]
        super().__init__(f"rank {mismatch.rank} differs from rank {report.root} in "
                         f"{mismatch.name}{mismatch.coordinate} at byte {mismatch.byte}")


class _Counter:
    """Compact discrepancy metadata with no raw operand bytes."""

    def __init__(self):
        self.bytes = 0
        self.bucket = 0
        self.piece = 0
        self.offset = 0

    def compare(self, index, bucket, values, result):
        expected = _receive(bucket, result, bucket.bytes)
        for number, item in enumerate(bucket.pieces):
            region = view(values[item.name], item, False)
            raw = region.flat[item.elements].view(np.int8)
            changes = raw != expected[item.interval()]
            count = int(np.count_nonzero(changes))
            if count:
                if not self.bytes:
                    self.bucket = index
                    self.piece = number
                    self.offset = int(np.argmax(changes))
                self.bytes += count
            del raw, changes

    def encode(self):
        return _RECORD.pack(self.bytes, self.bucket, self.piece, self.offset)


def _decode(plan, rank, record):
    if len(record) != _RECORD.size:
        raise ValueError("invalid replica comparison record length")
    changed, index, number, offset = _RECORD.unpack(record)
    if not changed:
        if index or number or offset:
            raise ValueError("nonempty location for identical replica")
        return None
    if rank == plan.root or changed > plan.placement.logical_bytes or index >= len(plan.buckets):
        raise ValueError("invalid replica mismatch header")
    bucket = plan.buckets[index]
    if number >= len(bucket.pieces) or offset >= bucket.pieces[number].bytes:
        raise ValueError("invalid replica mismatch location")
    item = bucket.pieces[number]
    spec = plan.placement[item.name]
    relative, byte = divmod(offset, spec.scalar.width)
    coordinate = ()
    if not spec.single:
        position = np.unravel_index(relative + item.index, item.box.shape)
        coordinate = tuple(base + int(i) for base, i in zip(item.box.origin, position))
    return Difference(rank, changed, item.name, coordinate, byte)


def _compare_bucket(tx, plan, index, bucket, values, counter):
    source = pack(plan.ownership, tx.rank, bucket, values, tx.group.session._api.path)
    result = tx.execute(bucket.request, source)
    counter.compare(index, bucket, values, result)


def compare(tx, plan, source, versions):
    """Compare all fields on every rank, including after an early mismatch."""
    if plan.operation != "broadcast":
        raise ValueError("replica comparison requires a broadcast plan")
    tx.agree(b"VRFY", plan.signature())
    local = plan.output(tx.rank)
    # Charge a full packed input and broadcast result, one dense
    # comparison slice, and a byte mask of the same upper bound.
    tx.budget.admit(local.logical_bytes + 4 * max(bucket.bytes for bucket in plan.buckets))
    values = capture(source, local, versions, tx.budget)
    counter = _Counter()
    for index, bucket in enumerate(plan.buckets):
        _compare_bucket(tx, plan, index, bucket, values, counter)
    records = tx._gather("differences", counter.encode())
    reports = tuple(_decode(plan, rank, entry) for rank, entry in enumerate(records))
    return Comparison(plan.root, local.logical_bytes, tuple(item for item in reports if item), tx.receipt())
