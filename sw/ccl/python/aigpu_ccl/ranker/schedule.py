# SPDX-License-Identifier: Apache-2.0
"""Rank-count independent example order for chronological recommendation."""

from __future__ import annotations

from dataclasses import dataclass, field
import struct
from threading import Lock

import numpy as np

from .._abi import MAX_RANKS
from .._util import integer
from ..sparse.layout import LIMIT
from .dataset import _MAX_EVENTS


@dataclass(frozen=True, slots=True)
class Window:
    """Source assignment within one epoch. Start and stop address the epoch order."""

    epoch: int
    ordinal: int
    first: int
    end: int
    start: int
    stop: int

    @property
    def size(self):
        return self.end - self.first

    @property
    def local_size(self):
        return self.stop - self.start

    @property
    def local(self):
        """This source's slice of a full batch in global order."""
        return slice(self.start - self.first, self.stop - self.first)


def partition(count, rank, size):
    """Return a balanced half-open interval. Later ranks may have no inputs."""
    workers = integer(size, "worker count", MAX_RANKS, 1)
    index = integer(rank, "rank", workers - 1)
    each, extra = divmod(count, workers)
    start = index * each + min(index, extra)
    return start, start + each + int(index < extra)


def _shuffle(count, seed, epoch):
    # Fix the representation and pin the raw bit generator so changes
    # to the higher-level permutation algorithm cannot change a restart.
    # A stable sort breaks 64-bit key ties by original training ordinal.
    mask = (1 << 32) - 1
    values = (seed & mask, seed >> 32, epoch & mask, epoch >> 32)
    generator = np.random.PCG64(np.random.SeedSequence(values))
    keys = generator.random_raw(count)
    order = np.argsort(keys, kind="stable")
    return order.astype("<u4").tobytes()


class _Epoch:
    """One cache entry shared by callers of an immutable schedule."""

    def __init__(self, count, seed):
        self._count = count
        self._seed = seed
        self._lock = Lock()
        self._epoch = None
        self._order = None

    def read(self, window):
        with self._lock:
            if self._epoch != window.epoch:
                order = _shuffle(self._count, self._seed, window.epoch)
                self._order = order
                self._epoch = window.epoch
            # Copy only the requested bytes. A retained short window
            # should not keep old full-epoch permutations alive.
            part = self._order[window.start * 4:window.stop * 4]
            return np.frombuffer(part, dtype="<u4")


@dataclass(frozen=True, slots=True)
class Schedule:
    """Deterministic batches indexed by successful sparse updates.

    A short tail batch finishes each epoch. The worker count affects
    only the partition of a batch. The optional shuffle is reproducible
    without serializing per-rank generator states.
    """

    examples: int
    batch_size: int
    seed: int | None = None
    max_bytes: int = 256 << 20
    _cache: _Epoch | None = field(init=False, compare=False, repr=False)

    def __post_init__(self):
        count = integer(self.examples, "training examples", _MAX_EVENTS, 1)
        batch = integer(self.batch_size, "global batch size", 1 << 22, 1)
        limit = integer(self.max_bytes, "shuffle bytes", 1 << 32, 1)
        seed = None if self.seed is None else integer(self.seed, "shuffle seed", LIMIT)
        if seed is not None and 32 * count > limit:
            raise ValueError("epoch permutation exceeds the shuffle budget")
        object.__setattr__(self, "examples", count)
        object.__setattr__(self, "batch_size", batch)
        object.__setattr__(self, "max_bytes", limit)
        object.__setattr__(self, "seed", seed)
        object.__setattr__(self, "_cache", None if seed is None else _Epoch(count, seed))

    @property
    def batches(self):
        """Number of successful updates to complete one epoch."""
        return (self.examples + self.batch_size - 1) // self.batch_size

    @property
    def retained(self):
        """Maximum retained permutation storage after a call returns."""
        return 4 * self.examples if self._cache is not None else 0

    def encode(self):
        return struct.pack("<4sII?Q", b"PRM1", self.examples, self.batch_size,
                           self.seed is not None, self.seed or 0)

    def consumed(self, updates):
        """Total number of examples processed after this many successful steps."""
        epoch, within = divmod(integer(updates, "updates", LIMIT), self.batches)
        return epoch * self.examples + within * self.batch_size

    def window(self, updates, rank=0, size=1):
        """Return the next global batch and local source interval without shuffling."""
        epoch, within = divmod(integer(updates, "updates", LIMIT), self.batches)
        first = self.batch_size * within
        end = min(self.examples, first + self.batch_size)
        start, stop = partition(end - first, rank, size)
        return Window(epoch, within, first, end, first + start, first + stop)

    def ordinals(self, updates, rank=0, size=1):
        """Return a fresh read-only array of training example indices for one source."""
        window = self.window(updates, rank, size)
        if self._cache is not None and window.local_size:
            return self._cache.read(window)
        raw = np.arange(window.start, window.stop, dtype="<u4").tobytes()
        return np.frombuffer(raw, dtype="<u4")
