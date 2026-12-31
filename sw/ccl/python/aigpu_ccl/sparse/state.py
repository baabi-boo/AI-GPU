# SPDX-License-Identifier: Apache-2.0
"""Immutable rank-private sparse states and collective update observations."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass

import numpy as np

from .._util import instance
from ..managed import Budget, Receipt, Shard, Token
from ..replicated import buffers
from .layout import CONTROL, Layout


@dataclass(frozen=True, slots=True)
class Failure:
    """A numerical veto by one table owner. The previous state remains current."""

    rank: int
    stage: str


@dataclass(frozen=True, slots=True)
class Observation:
    """Shared result on all ranks, excluding rank-local receipts and sample derivatives."""

    status: str
    before: int
    after: int
    batches: int = 0
    touched: int = 0
    occurrences: int = 0
    norm: float = 0.0
    factor: float = 1.0
    rate: float = 0.0
    failures: tuple[Failure, ...] = ()

    @property
    def applied(self):
        return self.status == "updated"


@dataclass(frozen=True, slots=True, init=False)
class State:
    """Independent sealed model and slot allocations, or an idle rank's empty bindings."""

    layout: Layout
    updates: int
    identity: bytes
    _data: Shard
    _weights: Shard

    def __init__(self, *args, **kwargs):
        raise TypeError("sparse states are created by initialize, step or restore")

    @classmethod
    def _new(cls, layout, updates, identity, data, weights):
        result = object.__new__(cls)
        object.__setattr__(result, "layout", layout)
        object.__setattr__(result, "updates", updates)
        object.__setattr__(result, "identity", identity)
        with ExitStack() as stack:
            object.__setattr__(result, "_data", stack.enter_context(data.retain()))
            object.__setattr__(result, "_weights", stack.enter_context(weights.retain()))
            stack.pop_all()
        return result

    @property
    def rank(self):
        return self._data.local.rank

    @property
    def interval(self):
        return self.layout.table.interval(self.rank)

    @property
    def closed(self):
        return self._data.closed or self._weights.closed

    def retain(self):
        return State._new(self.layout, self.updates, self.identity, self._data, self._weights)

    def __copy__(self):
        return self.retain()

    def close(self):
        try:
            self._weights.close()
        finally:
            self._data.close()

    def __enter__(self):
        self._data.__enter__()
        self._weights.__enter__()
        return self

    def __exit__(self, *args):
        self.close()

    def _check(self, layout, rank):
        if self.closed:
            raise RuntimeError("sparse optimizer state is closed")
        if self.rank != rank or self.layout != layout:
            raise ValueError("state belongs to another sparse optimizer or owner")

    def _read(self, budget):
        local = self._data.local
        instance(budget, Budget, "budget").admit(local.logical_bytes)
        return self.layout.unpack(buffers.capture(self._data, local, None, budget))

    def model(self):
        """Retain this owner's model shard for independent evaluation or checkpointing."""
        return self._weights.retain()

    def inspect(self, *, budget=Budget()):
        """Read fresh CPU copies of the local FP32 fields and uint64 visit histories."""
        fields = self._read(budget)
        fields.pop(CONTROL, None)
        return fields


@dataclass(frozen=True, slots=True)
class Step:
    """A new owned state, or another reference to the previous state for an empty or vetoed step.

    Sample-weight derivatives correspond to each input seed before
    optimizer-specific reductions and clipping. Unweighted inputs
    occupy a None entry. There are no entries for initialize or restore.
    """

    state: State
    observation: Observation
    receipt: Receipt
    sample_weights: tuple[np.ndarray | None, ...] = ()
    restored: Token | None = None

    def retain(self):
        return Step(self.state.retain(), self.observation, self.receipt, self.sample_weights,
                    self.restored)

    def __copy__(self):
        return self.retain()

    def close(self):
        self.state.close()

    def __enter__(self):
        self.state.__enter__()
        return self

    def __exit__(self, *args):
        self.close()
