# SPDX-License-Identifier: Apache-2.0
"""Immutable rank-private optimizer states and their independent model replicas."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib

from ..managed import Budget, Receipt, Shard, Token
from ..replicated import buffers
from .layout import Layout, unpack
from .progress import Clock, Observation


def lineage(tx, layout, values):
    """Give replicas of the same distributed snapshot a common content identifier.

    The policy and placement are agreed separately. For fixed policy
    and placement, the byte layout is canonical in sorted slot order.
    No placeholder bytes are needed on an empty worker.
    """
    digest = hashlib.sha256()
    for key in sorted(values):
        digest.update(memoryview(values[key]).cast("B"))
    local = digest.digest()
    # Keep each metadata contribution within Transaction's 16-byte
    # minimum. Every participant hashes the same rank-ordered vector.
    groups = (tx._gather("lineage", part) for part in (local[:16], local[16:]))
    return snapshot_identity(layout.definition, layout.placement, groups)


def snapshot_identity(definition, placement, groups):
    """Reproduce the same identifier from live collectives or persisted owner digests."""
    result = hashlib.sha256(definition)
    result.update(placement.encode())
    for half in groups:
        if len(half) != placement.size:
            raise ValueError("invalid snapshot owner count")
        for data in half:
            if len(data) != 16:
                raise ValueError("invalid snapshot identifier")
            result.update(data)
    return result.digest()


@dataclass(frozen=True, slots=True, init=False)
class State:
    """A retained optimizer history at one rank. Methods never expose writable backing storage."""

    layout: Layout
    clock: Clock
    identity: bytes
    _data: Shard

    def __init__(self, *args, **kwargs):
        raise TypeError("create a state via initialize, restore or step")

    @classmethod
    def _new(cls, layout, clock, identity, data):
        result = object.__new__(cls)
        object.__setattr__(result, "layout", layout)
        object.__setattr__(result, "clock", clock)
        object.__setattr__(result, "identity", identity)
        object.__setattr__(result, "_data", data.retain())
        return result

    @property
    def rank(self):
        return self._data.local.rank

    @property
    def closed(self):
        return self._data.closed

    def retain(self):
        return State._new(self.layout, self.clock, self.identity, self._data)

    def __copy__(self):
        return self.retain()

    def close(self):
        self._data.close()

    def __enter__(self):
        self._data.__enter__()
        return self

    def __exit__(self, *args):
        self.close()

    def _check(self, layout, rank):
        if self.closed:
            raise RuntimeError("optimizer state is closed")
        if self.rank != rank or self.layout != layout:
            raise ValueError("optimizer state belongs to another program or rank")

    def _read(self, budget):
        local = self._data.local
        budget.admit(local.logical_bytes)
        return unpack(buffers.capture(self._data, local, None, budget))

    def inspect(self, *, budget=Budget()):
        """Return fresh FP32 arrays keyed by parameter and role, including only local slots."""
        values = self._read(budget)
        result = {}
        for name, roles in self.layout.slots.items():
            if roles["master"] in values:
                result[name] = {role: values[key] for role, key in roles.items()}
        return result


@dataclass(frozen=True, slots=True)
class Step:
    """Two independent owned results of one collective optimizer call."""

    state: State
    weights: Shard
    observation: Observation
    receipt: Receipt
    restored: Token | None = None

    @property
    def clock(self):
        return self.state.clock

    def retain(self):
        state = self.state.retain()
        try:
            return Step(state, self.weights.retain(), self.observation, self.receipt, self.restored)
        except BaseException:
            state.close()
            raise

    def __copy__(self):
        return self.retain()

    def close(self):
        try:
            self.state.close()
        finally:
            self.weights.close()

    def __enter__(self):
        self.state.__enter__()
        self.weights.__enter__()
        return self

    def __exit__(self, *args):
        self.close()
