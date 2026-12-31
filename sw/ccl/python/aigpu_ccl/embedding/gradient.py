# SPDX-License-Identifier: Apache-2.0
"""Canonical owner-local sparse gradients with exact occurrence counts."""

from __future__ import annotations

from dataclasses import dataclass
import math
from numbers import Real

import numpy as np

from .._util import instance, integer, sequence
from .accumulation import Accumulator, publish
from .inputs import immutable, indices, numeric
from .table import Table


def _positive_size(value):
    return integer(value, "array byte limit", 1 << 32, 1)


def _factor(value):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, Real):
        raise TypeError("gradient multiplier must be real")
    multiplier = float(value)
    if not math.isfinite(multiplier) or abs(multiplier) > 1e100:
        raise ValueError("unsupported gradient multiplier")
    return multiplier


@dataclass(frozen=True, slots=True, eq=False, init=False)
class RowGradient:
    """Unique global row IDs in ascending order for one table owner.

    Counts are exact numbers of nonpadding occurrences, including
    copies with a zero weight or an unselected max. Values are already
    scaled according to the lookup's frequency and averaging options.
    """

    table: Table
    rank: int
    _ids: np.ndarray
    _values: np.ndarray
    _counts: np.ndarray

    def __init__(self, table, rank, ids, values, counts, *, max_bytes=256 << 20):
        spec = instance(table, Table, "table")
        owner = integer(rank, "rank", spec.size - 1)
        start, end = spec.interval(owner)
        identifiers = indices(ids, "gradient rows", spec.rows - 1)
        if identifiers.ndim != 1:
            raise ValueError("gradient rows must be a vector")
        size = identifiers.size
        if size * (12 + 4 * spec.width) > _positive_size(max_bytes):
            raise ValueError("sparse gradient exceeds byte limit")
        if size and (int(identifiers[0]) < start or int(identifiers[-1]) >= end):
            raise ValueError("sparse gradient belongs to another owner")
        if np.any(identifiers[1:] <= identifiers[:-1]):
            raise ValueError("sparse gradient rows must be strictly increasing")
        data = numeric(values, (size, spec.width), "gradient values")
        occurrences = indices(counts, "occurrence counts", (1 << 64) - 1)
        if occurrences.shape != (size,) or np.any(occurrences == 0):
            raise ValueError("expected one positive count per row")
        object.__setattr__(self, "table", spec)
        object.__setattr__(self, "rank", owner)
        object.__setattr__(self, "_ids", immutable(identifiers.astype(np.uint32)))
        object.__setattr__(self, "_counts", immutable(occurrences.astype(np.uint64)))
        object.__setattr__(self, "_values", immutable(data))

    @property
    def size(self):
        return self._ids.size

    @property
    def nbytes(self):
        return self._ids.nbytes + self._counts.nbytes + self._values.nbytes

    @property
    def ids(self):
        return self._ids.view()

    @property
    def values(self):
        return self._values.view()

    @property
    def counts(self):
        return self._counts.view()

    @property
    def local(self):
        start, _ = self.table.interval(self.rank)
        return self._ids.astype(np.intp) - start

    def norm(self):
        """Euclidean norm of this owner's values only, before any caller scaling."""
        flat = self._values.astype(np.float64).reshape(-1)
        return math.sqrt(float(np.einsum("i,i->", flat, flat, optimize=False)))

    def dense(self, *, max_bytes=256 << 20):
        """Expand the local shard, with zero rows for IDs absent from this lookup."""
        first, end = self.table.interval(self.rank)
        count = end - first
        if count * self.table.width * 4 > _positive_size(max_bytes):
            raise ValueError("dense gradient exceeds byte limit")
        result = np.zeros((count, self.table.width), dtype=np.float32)
        result[self.local] = self._values
        return result

    def scaled(self, multiplier):
        """Return a scaled independent result without changing row multiplicities."""
        with np.errstate(under="ignore"):
            data = publish(self._values.astype(np.float64) * _factor(multiplier), "scaled gradient")
        return RowGradient(self.table, self.rank, self._ids, data, self._counts,
                           max_bytes=max(1, self.nbytes))

    @staticmethod
    def combine(items, *, average=False, max_bytes=256 << 20):
        """Coalesce several owner gradients, optionally dividing by the number of inputs.

        Each input is taken as already scaled. Accumulation order is
        caller order. Absent rows contribute zero to an average.
        """
        if type(average) is not bool:
            raise TypeError("average must be bool")
        budget = _positive_size(max_bytes)
        parts = sequence(items, "gradients", maximum=65536, minimum=1)
        first = instance(parts[0], RowGradient, "gradient")
        table = first.table
        for part in parts:
            if instance(part, RowGradient, "gradient").table != table or part.rank != first.rank:
                raise ValueError("cannot combine different tables or owners")
        if sum(item.size for item in parts) * (64 + 32 * table.width) > budget:
            raise ValueError("sparse accumulation exceeds byte limit")
        ids = np.unique(np.concatenate([part._ids for part in parts]))
        counts = np.zeros(ids.size, dtype="u8")
        sums = Accumulator(ids.size, table.width)
        for part in parts:
            mapping = np.searchsorted(ids, part._ids)
            previous = counts[mapping]
            added = previous + part._counts
            if np.any(added < previous):
                raise OverflowError("combined row occurrence count overflow")
            counts[mapping] = added
            for row, value in zip(mapping, part._values):
                sums.add(row, value.astype(np.float64))
        total = sums.result()
        if average:
            total /= len(parts)
        return RowGradient(table, first.rank, ids, publish(total, "combined gradient"), counts,
                           max_bytes=budget)


def reduce(options, owner, rank, packets, limit):
    table = options.table
    accum = Accumulator(owner.identifiers.size, table.width)
    accum.merge(owner.rows, packets)
    values = accum.result()
    if options.frequency:
        values /= owner.frequencies[:, None]
    if options.average:
        values /= table.size
    return RowGradient(table, rank, owner.identifiers, publish(values, "owner gradient"),
                       owner.frequencies, max_bytes=limit)
