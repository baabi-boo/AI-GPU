# SPDX-License-Identifier: Apache-2.0
"""Owner-scoped metadata and reconstruction of validated optimizer state."""

from __future__ import annotations

from dataclasses import dataclass

from .. import sparse, training
from .._util import instance
from ..training import arithmetic
from ..training.layout import PACKING, unpack
from ..training.state import lineage


class Owners:
    """Present a subset's metadata records in the optimizer's logical order.

    Every rank on the bridge participates, including those absent
    from this subset. Only owners contribute metadata. Earlier and
    later groups may have different logical rank zero workers.
    """

    def __init__(self, tx, workers):
        self._tx = tx
        self._workers = workers
        self.rank = workers.index(tx.rank) if tx.rank in workers else None

    def admit_root(self, length):
        self._tx.admit_root(length)

    def root(self, leader, payload):
        return self._tx.root(self._workers[leader], payload)

    def _gather(self, kind, payload):
        data = self._tx._gather(kind, payload if self.rank is not None else b"")
        if any(block and i not in self._workers for i, block in enumerate(data)):
            raise ValueError("unexpected optimizer metadata on a nonowner")
        return tuple(data[i] for i in self._workers)


def program(value):
    if type(value) not in (sparse.Optimizer, training.Optimizer):
        raise TypeError("expected a dense or sparse optimizer")
    return value


def require_state(plan, rank, state):
    if rank is None:
        if state is not None:
            raise ValueError("joining worker expects no optimizer state")
        return None
    expected = sparse.State if type(plan) is sparse.Optimizer else training.State
    instance(state, expected, "optimizer state")._check(plan.layout, rank)
    return state._data


def progress(state):
    if type(state) is sparse.State:
        return state.updates
    return state.clock


def verify_source(tx, plan, state, values):
    identity = lineage(tx, plan.layout, values)
    if state is not None and identity != state.identity:
        raise ValueError("source workers do not hold the same optimizer history")
    return identity


def charge(plan, rank):
    """Extra allowance beyond the raw stage for validation and model reconstruction."""
    if rank is None:
        return 0
    local = plan.layout.storage.local(rank)
    weights = plan.layout.placement.local(rank)
    return 2 * local.logical_bytes + 2 * weights.logical_bytes


@dataclass(frozen=True, slots=True)
class History:
    """Host-side reconstruction. No owner is published until the caller commits."""

    fields: dict
    position: int | training.Clock
    identity: bytes

    @classmethod
    def decode(cls, owners, plan, raw):
        layout = plan.layout
        if type(plan) is sparse.Optimizer:
            values = layout.unpack(raw)
            position = layout.restore(owners, values)
        else:
            values = unpack(raw)
            position = layout.read(owners, values)
            layout.validate(values, position)
        identity = lineage(owners, layout, values)
        return cls(values, position, identity)

    def upload(self, plan, rank, lease, library):
        if rank is None:
            return None
        layout = plan.layout
        local = layout.storage.local(rank)
        with local.upload(lease, self.fields, options=PACKING) as slots:
            if type(plan) is training.Optimizer:
                return training.State._new(layout, self.position, self.identity, slots)
            weights = arithmetic.weights(layout, self.fields, library)
            model = plan.table.local(rank)
            with model.upload(lease, weights, options=PACKING, bits=True) as shard:
                return sparse.State._new(layout, self.position, self.identity, slots, shard)
