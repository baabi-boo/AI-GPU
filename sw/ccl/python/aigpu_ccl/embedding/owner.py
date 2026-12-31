# SPDX-License-Identifier: Apache-2.0
"""Coalesced immutable reads of selected rows on one table owner."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from aigpu_drm.tensor.transfer import frozen_array

from .._util import instance, integer
from ..conversions import decode
from ..managed import Shard
from ..replicated.buckets import scalar_dtype
from .inputs import immutable


def _ordered(start, stop, ids, counts, incoming, padding):
    if ids.size != sum(incoming):
        raise ValueError("wrong number of row requests")
    if ids.size and (int(ids.min()) < start or int(ids.max()) >= stop):
        raise ValueError("received a request for another table shard")
    if padding is not None and np.any(ids == padding):
        raise ValueError("padding reached the table owner")
    if np.any(counts == 0):
        raise ValueError("zero-frequency row request")
    cursor = 0
    for amount in incoming:
        part = ids[cursor:cursor + amount]
        if np.any(part[1:] <= part[:-1]):
            raise ValueError("per-source row requests must be strictly increasing")
        cursor += amount


@dataclass(frozen=True, slots=True, eq=False)
class Incoming:
    """Owner index mapping. The transport order retains the requester's rank."""

    identifiers: np.ndarray
    local: np.ndarray
    frequencies: np.ndarray
    rows: np.ndarray
    boundaries: tuple[int, ...]

    @classmethod
    def receive(cls, options, rank, data, incoming, limits):
        start, stop = options.table.interval(rank)
        values = data.view("<u4")
        identifiers = values[:, 0]
        counts = values[:, 1]
        _ordered(start, stop, identifiers, counts, incoming, options.padding)
        ids, inverse = np.unique(identifiers, return_inverse=True)
        inverse = inverse.reshape(-1)
        total = np.zeros(ids.size, dtype="u8")
        np.add.at(total, inverse, counts)
        offsets = ids.astype(np.intp) - start
        boundaries = [0]
        if ids.size:
            split = np.flatnonzero(offsets[1:] != offsets[:-1] + 1)
            integer(split.size + 1, "table read runs", limits.runs)
            boundaries.extend(map(int, split + 1))
            boundaries.append(ids.size)
        return cls(immutable(ids), immutable(offsets), immutable(total), immutable(inverse),
                   tuple(boundaries))

    @property
    def runs(self):
        return len(self.boundaries) - 1

    def blocks(self):
        """Yield pairs of local table ranges and dense request-result intervals."""
        for a, b in zip(self.boundaries, self.boundaries[1:]):
            first = int(self.local[a])
            yield slice(first, first + b - a), slice(a, b)

    def fetch(self, tx, table, source, versions):
        """Read only accessed affine rows from a coherent typed snapshot."""
        expected = table.local(tx.rank)
        if instance(source, Shard, "table shard").local != expected:
            raise ValueError("table source belongs to another placement or rank")
        values = np.empty((self.local.size, table.width), dtype="f4")
        with source.capture(versions=versions, limits=tx.budget.image) as image:
            if not self.local.size:
                return values
            spec = image.schema[table.name]
            with image.native() as data:
                for local, target in self.blocks():
                    raw = frozen_array(data, table.name, spec[local], True, tx.budget.tensor)
                    rows = raw.view(scalar_dtype(table.scalar))
                    values[target] = decode(rows, library=tx.group.session._api.path)
        return values
