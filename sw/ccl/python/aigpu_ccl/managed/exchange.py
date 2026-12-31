# SPDX-License-Identifier: Apache-2.0
"""Compound rank operations over immutable reads and newly allocated tensor results."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from aigpu_drm import Lease
from aigpu_drm.tensor import Packing

from .._util import instance, integer
from ..group import Group
from ..transport import Call
from .protocol import Budget, Receipt, Transaction
from .schedule import Footprint, Schedule, Select
from .shard import Shard, bit_view, dense


@dataclass(frozen=True, slots=True)
class Delivery:
    """Fresh rank-private output and measured native activity for one exchange."""

    shard: Shard
    work: Footprint
    receipt: Receipt

    def close(self):
        self.shard.close()

    def retain(self):
        return type(self)(self.shard.retain(), self.work, self.receipt)

    def __copy__(self):
        return self.retain()

    def __enter__(self):
        self.shard.__enter__()
        return self

    def __exit__(self, *args):
        self.close()


def _read(image, fields, budget):
    """Decode the requested names once, even for multiple target projections."""
    if image is None:
        if fields:
            raise ValueError("input rank is missing fields")
        return {}
    for name in fields:
        budget.tensor.admit(image.schema[name])
    return {name: image.read(name, bits=True, limits=budget.tensor) for name in sorted(fields)}


def _pack(schedule, rank, image, size, budget):
    moves = schedule.outgoing[rank]
    sources = _read(image, {item.source for item in moves}, budget)
    packed = np.empty(size, dtype=np.int8)
    for move in moves:
        spec = schedule.source[move.source]
        axes = schedule.selection[move.destination].axes
        array = sources[move.source]
        transposed = array.reshape(1) if spec.single else array.transpose(axes)
        view = transposed[move.read.slices]
        output = bit_view(packed[move.sent], move.read.shape, spec.scalar)
        np.copyto(output, view, casting="no")
    return packed


def _unpack(schedule, rank, packed):
    local = schedule.destination.local(rank)
    fields = {name: dense(layout.shape, layout.scalar) for name, layout in local.layouts.items()}
    for move in schedule.incoming[rank]:
        spec = schedule.destination[move.destination]
        source = bit_view(packed[move.received], move.write.shape, spec.scalar)
        output = fields[move.destination]
        if spec.single:
            output = output.reshape(1)
        np.copyto(output[move.write.slices], source, casting="no")
    return fields


@dataclass(frozen=True, slots=True, init=False)
class Exchange:
    """Move a set of sharded fields in one all-to-all.

    Select can reorder, rename and duplicate a field. Fields omitted by
    the destination remain local to their current owners. Each output
    has independent logical storage even if two sources were aliases.
    """

    schedule: Schedule
    pairs: int
    blocks: int

    def __init__(self, source, destination, selection=None, *, pairs=1 << 20, blocks=1 << 17):
        schedule = Schedule.compile(source, destination, selection, pairs=pairs, blocks=blocks)
        object.__setattr__(self, "schedule", schedule)
        object.__setattr__(self, "pairs", integer(pairs, "pairs"))
        object.__setattr__(self, "blocks", integer(blocks, "blocks"))

    @property
    def source(self):
        return self.schedule.source

    @property
    def destination(self):
        return self.schedule.destination

    def inverse(self):
        """Invert a bijection of field names and axis orders."""
        reverse = {}
        for output, item in self.schedule.selection.items():
            if item.name in reverse:
                raise ValueError("duplicated fields have no unique inverse")
            order = tuple(item.axes.index(i) for i in range(len(item.axes)))
            reverse[item.name] = Select(output, order)
        if len(reverse) != len(self.source):
            raise ValueError("a projection has no complete inverse")
        return Exchange(self.destination, self.source, reverse, pairs=self.pairs, blocks=self.blocks)

    def _move(self, transaction, source, lease, versions, packing):
        rank = transaction.rank
        local = self.destination.local(rank)
        if instance(source, Shard, "source").local != self.source.local(rank):
            raise ValueError("shard belongs to a different input placement or rank")
        if lease is not None or local.names:
            instance(lease, Lease, "destination lease")
        local.packing(packing)
        work = self.schedule.work(rank)
        transaction.budget.admit(work.arrays)
        with source.capture(versions=versions, limits=transaction.budget.image) as image:
            data = _pack(self.schedule, rank, image, work.packed, transaction.budget)
        received = transaction.execute(self.schedule.request(), data)
        if received.nbytes != work.received:
            raise ValueError("native transport returned an inconsistent output size")
        outputs = _unpack(self.schedule, rank, received)
        shard = local.upload(lease, outputs, options=packing, bits=True)
        try:
            transaction.barrier()
            return shard
        except BaseException:
            shard.close()
            raise

    def run(self, group, source, lease, *, versions=None, packing=Packing(), budget=Budget(), call=Call()):
        """All ranks participate. Return only after every private upload succeeds.

        A local error after entry aborts the session. The source is
        never modified. A missing destination lease is allowed only when
        this rank receives no fields.
        """
        with instance(group, Group, "group")._transaction() as comm:
            tx = Transaction(group, comm, call, budget, self.schedule.size)
            tx.agree(b"MOVE", self.schedule.signature())
            with self._move(tx, source, lease, versions, packing) as shard:
                return Delivery(shard.retain(), self.schedule.work(tx.rank), tx.receipt())
