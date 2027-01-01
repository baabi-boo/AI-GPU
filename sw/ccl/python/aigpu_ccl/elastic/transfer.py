# SPDX-License-Identifier: Apache-2.0
"""Collective typed field migration and atomic publication of fresh local shards."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
from typing import Generic, TypeVar

from aigpu_drm.tensor import Packing

from .._util import instance
from ..group import Group
from ..managed import Budget, Receipt
from ..managed.protocol import Transaction
from ..replicated import buffers
from ..transport import Call
from . import streams
from .membership import Member
from .schedule import Schedule, Work

_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class Handoff(Generic[_T]):
    """A retained result on destination workers and a receipt on every worker."""

    member: Member
    output: _T | None
    work: Work
    receipt: Receipt

    def close(self):
        if self.output is not None:
            self.output.close()

    def retain(self):
        output = self.output.retain() if self.output is not None else None
        return Handoff(self.member, output, self.work, self.receipt)

    def __copy__(self):
        return self.retain()

    def __enter__(self):
        if self.output is not None:
            self.output.__enter__()
        return self

    def __exit__(self, *args):
        self.close()


class Operation:
    """Rank-local staging and admission inside one reserved Group transaction."""

    def __init__(self, tx, plan, lease, packing):
        self.tx = tx
        self.plan = plan
        self.lease = lease
        self.packing = instance(packing, Packing, "packing")
        self.member = plan.bridge.member(tx.rank)
        self.work = plan.work(tx.rank)
        self.target = None
        if self.member.leaving:
            if lease is not None:
                raise ValueError("departing worker expects no output lease")
        else:
            self.target = plan.destination.local(self.member.destination)
            buffers.admit(self.target, lease, packing)
        tx.budget.admit(self.work.arrays)

    def read(self, source, versions=None):
        if self.member.joining:
            if source is not None or versions is not None:
                raise ValueError("joining worker expects no input or version guards")
            return {}
        local = self.plan.source.local(self.member.source)
        return buffers.capture(source, local, versions, self.tx.budget)

    def exchange(self, values):
        output = buffers.allocate(self.target) if self.target is not None else {}
        streams.run(self.tx, self.plan, values, output)
        return output

    def upload(self, values):
        if self.target is None:
            return None
        return self.target.upload(self.lease, values, options=self.packing, bits=True)

    def publish(self, output):
        with ExitStack() as refs:
            if output is not None:
                refs.enter_context(output)
            self.tx.barrier("handoff")
            result = Handoff(self.member, output, self.work, self.tx.receipt())
            refs.pop_all()
            return result


def transfer(group, schedule, source, lease, *, versions=None, packing=Packing(),
             budget=Budget(), call=Call()):
    """Move typed tensors directly from their old to their new owners.

    All workers call on a group of schedule.size physical ranks.
    Joining workers supply None for source and versions. Departing
    workers supply None for lease. A logical owner with no fields
    supplies or receives an empty Shard instead of None.
    """
    with instance(group, Group, "group")._transaction() as comm:
        plan = instance(schedule, Schedule, "handoff schedule")
        tx = Transaction(group, comm, call, budget, plan.size)
        tx.agree(b"EHND", plan.signature())
        operation = Operation(tx, plan, lease, packing)
        target = operation.exchange(operation.read(source, versions))
        return operation.publish(operation.upload(target))
