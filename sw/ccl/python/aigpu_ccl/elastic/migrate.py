# SPDX-License-Identifier: Apache-2.0
"""Move live optimizer histories across a change in layout or process membership."""

from __future__ import annotations

from dataclasses import dataclass

from .. import sparse, training
from .._util import instance
from ..group import Group
from ..managed import Budget
from ..managed.protocol import Transaction
from ..training.layout import PACKING
from ..transport import Call
from . import history
from .schedule import Limits, Ownership, Schedule
from .transfer import Operation


def _ownership(before, after, limits):
    if type(history.program(before)) is not type(history.program(after)):
        raise TypeError("cannot migrate between dense and sparse optimizers")
    if before.layout.definition != after.layout.definition:
        raise ValueError("optimizer rules and logical model types must match")
    return Ownership(before.layout.storage, after.layout.storage, limits=limits)


@dataclass(frozen=True, slots=True, init=False)
class Migration:
    """One direct, collective handoff of all slots and counters.

    Dense outputs own the optimizer state only. Call evaluate on
    the new group if a full model replica is needed. Sparse outputs
    also hold their narrowed owner-local weights for lookup.
    """

    before: sparse.Optimizer | training.Optimizer
    after: sparse.Optimizer | training.Optimizer
    schedule: Schedule

    def __init__(self, before, after, bridge=None, *, limits=Limits()):
        ownership = _ownership(before, after, limits)
        self._bind(before, after, ownership.bind(bridge))

    def _bind(self, before, after, schedule):
        object.__setattr__(self, "before", before)
        object.__setattr__(self, "after", after)
        object.__setattr__(self, "schedule", schedule)

    @classmethod
    def optimized(cls, before, after, *, workers=None, hosts=None, allowed=None, limits=Limits()):
        """Assign target ranks to available workers to maximize retained slot bytes."""
        ownership = _ownership(before, after, limits)
        bridge = ownership.choose(before=workers, hosts=hosts, allowed=allowed)
        result = object.__new__(cls)
        result._bind(before, after, ownership.bind(bridge))
        return result

    @property
    def bridge(self):
        return self.schedule.bridge

    def arrays(self, rank):
        """Host array budget for one physical worker during this migration."""
        member = self.bridge.member(rank)
        return self.schedule.work(rank).arrays + history.charge(self.after, member.destination)

    def storage(self, rank):
        """Fresh page-rounded output charge. Existing state is retained separately."""
        target = self.bridge.member(rank).destination
        if target is None:
            return 0
        demand = self.after.storage(target)
        if type(self.after) is training.Optimizer:
            return demand.slots_storage
        return demand.output_storage

    def _read(self, tx, operation, state):
        shard = history.require_state(self.before, operation.member.source, state)
        values = operation.read(shard)
        old = history.Owners(tx, self.bridge.before)
        history.verify_source(old, self.before, state, values)
        return values

    def _result(self, tx, operation, state, raw):
        new = history.Owners(tx, self.bridge.after)
        restored = history.History.decode(new, self.after, raw)
        if state is not None and restored.position != history.progress(state):
            raise ValueError("optimizer progress differs from the source history")
        return restored.upload(self.after, new.rank, operation.lease, tx.group.session._api.path)

    def run(self, group, state, lease, *, call=Call(), budget=Budget()):
        """All union workers participate. Use None for absent physical roles.

        The caller owns the prior states throughout. On success every
        destination worker owns a fresh optimizer state. Dropped
        workers obtain only a receipt. No checkpoint file or full
        additional replica is required on any worker.
        """
        with instance(group, Group, "group")._transaction() as comm:
            tx = Transaction(group, comm, call, budget, self.bridge.size)
            tx.agree(b"EMIG", self.schedule.signature(), self.before.layout.definition)
            operation = Operation(tx, self.schedule, lease, PACKING)
            tx.budget.admit(self.arrays(tx.rank))
            values = operation.exchange(self._read(tx, operation, state))
            return operation.publish(self._result(tx, operation, state, values))
