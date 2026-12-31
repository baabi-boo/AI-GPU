# SPDX-License-Identifier: Apache-2.0
"""Per-bucket staging. Inputs and outputs use raw storage dtypes at the tensor boundary."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from aigpu_drm import Lease

from .._util import instance
from ..conversions import decode
from ..managed import Shard
from ..managed.exchange import _read
from ..managed.shard import dense
from .buckets import scalar_dtype


@dataclass(frozen=True, slots=True)
class Work:
    """Logical local array charges and dense tensor traffic before native scheduling.

    A reusable operation holds the decoded source fields and private
    results while processing one bucket at a time. The packing bound
    includes one dense source slice and one possible FP32 conversion.
    """

    read: int
    write: int
    inputs: int
    outputs: int
    largest_input: int
    largest_output: int
    scratch: int

    @property
    def arrays(self):
        return self.read + self.write + self.largest_input + self.largest_output + self.scratch


def _scratch(ownership, rank, buckets):
    if not ownership.reads(rank):
        return 0
    peak = 0
    for bucket in buckets:
        for item in bucket.pieces:
            if ownership.partitioned_input and item.owner != rank:
                continue
            before = ownership.placement[item.name].scalar
            after = ownership.result[item.name].scalar
            charge = before.width + (after.width if before != after else 0)
            peak = max(peak, item.count * charge)
    return peak


def cost(ownership, rank, buckets):
    source = ownership.source(rank)
    target = ownership.target(rank)
    inputs = [b.source_bytes(ownership, rank) for b in buckets]
    outputs = [b.result_bytes(ownership, rank) for b in buckets]
    return Work(source.logical_bytes, target.logical_bytes, sum(inputs), sum(outputs),
                max(inputs), max(outputs), _scratch(ownership, rank, buckets))


def capture(source, local, versions, budget):
    """Take an immutable local read, honoring storage, span and version limits."""
    if instance(source, Shard, "source").local != local:
        raise ValueError("input belongs to another rank or replica layout")
    with source.capture(versions=versions, limits=budget.image) as image:
        return _read(image, local.names, budget)


def allocate(local):
    return {name: dense(spec.shape, spec.scalar) for name, spec in local.layouts.items()}


def admit(local, lease, packing):
    """Validate result storage before data movement, including absent root operands."""
    if lease is not None or local.names:
        instance(lease, Lease, "output lease")
    local.packing(packing)


def view(array, item, partitioned):
    # Scalars are published as 0-D tensors but have one transport
    # element. Keep this path as an ndarray even for scalar writes.
    if array.ndim == 0:
        return array.reshape(1)
    return array if partitioned else array[item.box.slices]


def _source(ownership, item, fields, library):
    source = view(fields[item.name], item, ownership.partitioned_input)
    raw = source.flat[item.elements]
    before = ownership.placement[item.name].scalar
    after = ownership.result[item.name].scalar
    if before != after:
        # Only requested low precision -> FP32 promotion reaches here.
        # Use the same native finite check and exact scalar conversion
        # as the CCL endpoint. BF16 is represented by uint16 words.
        numeric = raw.view(scalar_dtype(before))
        return decode(numeric, library=library).view(np.int8)
    return raw.view(np.int8)


def pack(ownership, rank, bucket, fields, library):
    """Allocate one dense native request. An absent operand differs from a zero length."""
    if not ownership.reads(rank):
        return None
    local = ownership.partitioned_input
    start = bucket.begin(rank) if local else 0
    count = bucket.source_bytes(ownership, rank)
    data = np.empty(count, dtype=np.int8)
    for item in bucket.pieces:
        if not local or item.owner == rank:
            data[item.interval(start)] = _source(ownership, item, fields, library)
    return data.view(bucket.request.dtype)


def _receive(bucket, result, length):
    if (type(result) is not np.ndarray or result.dtype != bucket.request.dtype
            or result.nbytes != length or result.ndim != 1 or not result.flags.c_contiguous):
        raise ValueError("inconsistent native bucket result")
    return result.view(np.int8)


def unpack(ownership, rank, bucket, result, target):
    """Scatter dense result bytes into independent, possibly strided box views."""
    if not ownership.writes(rank):
        if result is not None:
            raise ValueError("unexpected result on a non-receiving rank")
        return
    data = _receive(bucket, result, bucket.result_bytes(ownership, rank))
    local = ownership.partitioned_output
    start = bucket.begin(rank) if local else 0
    for item in bucket.pieces:
        if not local or item.owner == rank:
            output = view(target[item.name], item, local)
            raw = data[item.interval(start)].view(output.dtype)
            output.flat[item.elements] = raw


def transfer(tx, ownership, bucket, fields, target):
    """Keep both dense operands local to this call, releasing them before the next bucket."""
    source = pack(ownership, tx.rank, bucket, fields, tx.group.session._api.path)
    result = tx.execute(bucket.request, source)
    unpack(ownership, tx.rank, bucket, result, target)
