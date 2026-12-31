# SPDX-License-Identifier: Apache-2.0
"""Reusable bucket schedules over sharded or replicated software-board tensors."""

from __future__ import annotations

from dataclasses import dataclass

from aigpu_drm.tensor import Packing

from .._util import instance
from ..group import Group
from ..managed import Budget, Placement, Receipt, Shard
from ..managed.protocol import Transaction
from ..request import Options
from ..transport import Call
from . import buffers, verify
from .buckets import Bucket, compile_buckets
from .rules import BucketLimits, Ownership


@dataclass(frozen=True, slots=True)
class Result:
    """An owned local shard or replica, its array charges and measured native operations."""

    shard: Shard
    work: buffers.Work
    receipt: Receipt

    def retain(self):
        return type(self)(self.shard.retain(), self.work, self.receipt)

    def __copy__(self):
        return self.retain()

    def close(self):
        self.shard.close()

    def __enter__(self):
        self.shard.__enter__()
        return self

    def __exit__(self, *args):
        self.close()


@dataclass(frozen=True, slots=True, init=False)
class ReplicaPlan:
    """Fuse fields into owner-major buckets and execute them in a single session transaction.

    For all_gather and gather the input is distributed according to
    placement. For scatter and reduce_scatter it is the result that
    is distributed. Every other present operand is a full replica.
    The layout of each rank, including absent operands, is available
    before any allocation via input(rank) and output(rank).
    """

    ownership: Ownership
    limits: BucketLimits
    buckets: tuple[Bucket, ...]

    def __init__(self, placement: Placement, operation: str, *, root=0, reductions=None,
                 limits=BucketLimits()):
        ownership = Ownership(placement, operation, root, reductions)
        buckets = compile_buckets(ownership, instance(limits, BucketLimits, "bucket limits"))
        object.__setattr__(self, "ownership", ownership)
        object.__setattr__(self, "limits", limits)
        object.__setattr__(self, "buckets", buckets)

    @property
    def placement(self):
        return self.ownership.placement

    @property
    def result(self):
        """Ownership boxes with the post-reduction scalar type of every tensor."""
        return self.ownership.result

    @property
    def root(self):
        return self.ownership.root

    @property
    def size(self):
        return self.ownership.size

    @property
    def operation(self):
        return self.ownership.operation

    def input(self, rank):
        return self.ownership.source(rank)

    def output(self, rank):
        return self.ownership.target(rank)

    def work(self, rank):
        """Dense array charges. The native program uses additional packet and endpoint storage."""
        return buffers.cost(self.ownership, self.input(rank).rank, self.buckets)

    def signature(self):
        return self.ownership.signature(self.limits.bytes)

    def predict(self, topology, options=Options(), *, launch_ns=0):
        """Compile the actual requests and forecast costs for a proposed topology."""
        from .forecast import predict

        return predict(self, topology, options, launch_ns)

    def _exchange(self, tx, fields):
        target = buffers.allocate(self.output(tx.rank))
        for bucket in self.buckets:
            buffers.transfer(tx, self.ownership, bucket, fields, target)
        return target

    def run(self, group, source, lease=None, *, versions=None, packing=Packing(), budget=Budget(),
            call=Call()):
        """Return freshly allocated results after every upload succeeds.

        Use input(rank).bind() for absent root-only inputs. The output
        lease may be omitted only when the result rank has no tensors.
        """
        with instance(group, Group, "group")._transaction() as comm:
            tx = Transaction(group, comm, call, budget, self.size)
            tx.agree(b"RPLC", self.signature())
            local = self.output(tx.rank)
            buffers.admit(local, lease, packing)
            work = self.work(tx.rank)
            budget.admit(work.arrays)
            values = buffers.capture(source, self.input(tx.rank), versions, budget)
            output = self._exchange(tx, values)
            with local.upload(lease, output, bits=True, options=packing) as shard:
                tx.barrier()
                return Result(shard.retain(), work, tx.receipt())

    def compare(self, group, replica, *, versions=None, budget=Budget(), call=Call()):
        """Compare full replicas with this broadcast plan's root, without any writes.

        Supply the same full layout as output(rank) on every rank. A
        successfully observed difference leaves the session usable.
        """
        with instance(group, Group, "group")._transaction() as comm:
            tx = Transaction(group, comm, call, budget, self.size)
            return verify.compare(tx, self, replica, versions)
