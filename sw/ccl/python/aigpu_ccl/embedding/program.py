# SPDX-License-Identifier: Apache-2.0
"""Differentiable row dispatch over real private CCL sessions."""

from __future__ import annotations

from dataclasses import dataclass
import struct

import numpy as np

from .._util import instance
from ..group import Group
from ..managed import Budget, Receipt
from ..managed.protocol import Transaction
from ..transport import Call
from . import accounting, gradient
from .accounting import Work
from .gradient import RowGradient
from .inputs import Batch, Outbound
from .owner import Incoming
from .pooling import Adjoint
from .table import Limits, Semantics
from .transport import Schedule


def _context(value):
    if type(value) is not bytes or len(value) > 1024:
        raise ValueError("embedding context must be at most 1024 bytes")
    return value


@dataclass(frozen=True, slots=True, eq=False)
class Backward:
    """One unique gradient per accessed owner row and optional local sample-weight derivatives."""

    gradient: RowGradient
    sample_weights: np.ndarray | None
    receipt: Receipt
    context: bytes
    lookup: int


@dataclass(frozen=True, slots=True, eq=False)
class Tape:
    """Reusable transpose of a completed, rank-specific lookup on its original group.

    A tape owns host routing data. It borrows the group and does not
    retain the table or any live software-board references. Releasing
    or modifying the original table cannot affect its gradients.
    """

    _group: Group
    _adjoint: Adjoint
    _owner: Incoming
    options: Semantics
    schedule: Schedule
    work: Work
    epoch: int
    sequence: int
    context: bytes

    @property
    def rank(self):
        return self._group.rank

    @property
    def shape(self):
        return self._adjoint.batch.shape.output

    def _begin(self, tx):
        if self._group is not tx.group:
            raise ValueError("embedding tape belongs to another group")
        stamp = struct.pack("<QQ", self.epoch, self.sequence)
        tx.agree(b"EMBW", stamp, self.context, self.options.table.placement.encode(),
                 self.options._encode())
        tx.budget.admit(self.work.backward_bytes)

    def _backward(self, tx, upstream):
        self._begin(tx)
        packets, samples = self._adjoint.backward(upstream)
        incoming = self.schedule.gradients(tx, packets)
        rows = gradient.reduce(self.options, self._owner, tx.rank, incoming, tx.budget.arrays)
        return rows, samples

    def backward(self, upstream, *, budget=Budget(), call=Call()):
        """Route a full local FP32 upstream to table owners, coalescing all duplicates."""
        with self._group._transaction() as comm:
            tx = Transaction(self._group, comm, call, budget, self.options.table.size)
            rows, samples = self._backward(tx, upstream)
            tx.barrier("gradients")
            return Backward(rows, samples, tx.receipt(), self.context, self.sequence)


@dataclass(frozen=True, slots=True, eq=False)
class Forward:
    """Fresh FP32 activations. The tape remains independent of writes to the returned array."""

    output: np.ndarray
    tape: Tape
    receipt: Receipt

    @property
    def work(self):
        return self.tape.work

    def backward(self, upstream, *, budget=Budget(), call=Call()):
        return self.tape.backward(upstream, budget=budget, call=call)


@dataclass(frozen=True, slots=True, init=False)
class Embedding:
    """A row-sharded lookup with optional ragged reduction and a sparse table transpose.

    Pass an indices array for unpooled lookup. Bags take flat indices
    and an offsets array with one final sentinel. Sources may submit
    different token counts, different bag counts and empty batches.
    Padding is excluded from both the values and the occurrence counts.
    """

    options: Semantics

    def __init__(self, table, *, pool="none", weighted=False, padding=None, frequency=False,
                 average=False):
        options = Semantics(table, pool, weighted, padding, frequency, average)
        object.__setattr__(self, "options", options)

    @property
    def table(self):
        return self.options.table

    def _lookup(self, tx, source, ids, offsets, weights, versions, context, limits):
        table = self.table
        tx.agree(b"EMBF", table.placement.encode(), self.options._encode(), _context(context))
        identity = tx.stages[-1].report
        limits = instance(limits, Limits, "routing limits")
        batch = Batch.prepare(self.options, ids, offsets, weights, limits, tx.budget)
        outbound = Outbound.build(batch, table, limits)
        schedule = Schedule.negotiate(tx, outbound, table.width, limits)
        traffic = schedule.traffic(tx.rank)
        tx.budget.admit(accounting.forward(batch.shape, traffic))
        queries = schedule.queries(tx, outbound.packets())
        owner = Incoming.receive(self.options, tx.rank, queries, schedule.incoming(tx.rank), limits)
        work = accounting.measure(table, batch, outbound, owner, traffic)
        rows = owner.fetch(tx, table, source, versions)
        received = schedule.replies(tx, rows[owner.rows])
        output, saved = Adjoint.forward(self.options.pool, batch, outbound, received)
        tape = Tape(tx.group, saved, owner, self.options, schedule, work,
                    identity.epoch, identity.sequence, context)
        return output, tape

    def lookup(self, group, source, ids, *, offsets=None, weights=None, versions=None,
               context=b"", limits=Limits(), budget=Budget(), call=Call()):
        """Read an owned table shard and return values for this rank's requested IDs.

        The optional context is agreed exactly and retained in the
        backward result for application-defined version checking.
        """
        with instance(group, Group, "group")._transaction() as comm:
            tx = Transaction(group, comm, call, budget, self.table.size)
            output, tape = self._lookup(tx, source, ids, offsets, weights, versions, context, limits)
            tx.barrier("embeddings")
            return Forward(output, tape, tx.receipt())
