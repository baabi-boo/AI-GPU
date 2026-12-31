# SPDX-License-Identifier: Apache-2.0
"""Row sharding and exact lookup semantics for distributed embeddings."""

from __future__ import annotations

from dataclasses import dataclass
import struct

import numpy as np

from aigpu_drm.tensor import Scalar

from .._util import choice, instance, integer, sequence
from ..managed import Field, Placement
from ..replicated.buckets import scalar_dtype


_FLOATS = (Scalar.F32, Scalar.F16, Scalar.BF16, Scalar.E4M3FN, Scalar.E5M2)
_POOLS = ("none", "sum", "mean", "max")


@dataclass(frozen=True, slots=True, init=False)
class Table:
    """One floating point table with disjoint full-row owners.

    Ownership can be permuted across the communicator. Every row has
    exactly one owner. An idle rank needs no table allocation.
    """

    name: str
    placement: Placement
    stops: tuple[int, ...]
    owners: tuple[int, ...]

    def __init__(self, field, name="embedding"):
        instance(field, Field, "table field")
        if len(field.shape) != 2:
            raise ValueError("embedding tables require [rows, width]")
        if field.scalar not in _FLOATS:
            raise TypeError("table requires a CCL floating point scalar")
        scalar_dtype(field.scalar)
        segments = []
        for rank, box in enumerate(field.mapping.boxes):
            if not box.volume:
                continue
            if box.shape[1] != field.shape[1]:
                raise ValueError("every table shard must cover whole rows")
            segments.append((box.stop[0], rank))
        segments.sort()
        placement = Placement({name: field})
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "placement", placement)
        object.__setattr__(self, "stops", tuple(stop for stop, _ in segments))
        object.__setattr__(self, "owners", tuple(rank for _, rank in segments))

    @classmethod
    def balanced(cls, rows, width, size, *, dtype="float32", name="embedding"):
        """Split rows evenly, putting any extra rows on earlier workers."""
        return cls(Field.balanced((rows, width), dtype, size), name)

    @classmethod
    def split(cls, lengths, width, *, dtype="float32", name="embedding"):
        """Specify exact local row counts, including zero."""
        values = sequence(lengths, "local lengths", minimum=1)
        parts = tuple(integer(value, "local rows", (1 << 31) - 1) for value in values)
        return cls(Field.split((sum(parts), width), dtype, 0, parts), name)

    def permute(self, ranks):
        return Table(self.field.permute(ranks), self.name)

    @property
    def field(self):
        return self.placement[self.name]

    @property
    def rows(self):
        return self.field.shape[0]

    @property
    def width(self):
        return self.field.shape[1]

    @property
    def size(self):
        return self.field.size

    @property
    def scalar(self):
        return self.field.scalar

    def local(self, rank):
        return self.placement.local(rank)

    def interval(self, rank):
        """Return the half-open global row range. A rank with no cells has an empty interval."""
        box = self.field.mapping.local(rank)
        start = box.origin[0]
        return start, box.stop[0] if box.volume else start

    def owner(self, row):
        """Return the owner of a single validated global row index."""
        from bisect import bisect_right

        value = integer(row, "global row", self.rows - 1)
        return self.owners[bisect_right(self.stops, value)]

    def _destinations(self, ids):
        positions = np.searchsorted(self.stops, ids, side="right")
        return np.asarray(self.owners, dtype=np.intp)[positions]


@dataclass(frozen=True, slots=True)
class Semantics:
    """Lookup or bag mode with independent table-gradient scaling options."""

    table: Table
    pool: str = "none"
    weighted: bool = False
    padding: int | None = None
    frequency: bool = False
    average: bool = False

    def __post_init__(self):
        instance(self.table, Table, "table")
        if type(self.pool) is not str:
            raise TypeError("pool must be a string")
        choice(self.pool, _POOLS, "pool")
        for name in ("weighted", "frequency", "average"):
            if type(getattr(self, name)) is not bool:
                raise TypeError(f"{name} must be bool")
        if self.weighted and self.pool not in ("none", "sum"):
            raise ValueError("sample weights are supported for lookups and sum pooling")
        if self.padding is not None:
            value = integer(self.padding, "padding", self.table.rows - 1)
            object.__setattr__(self, "padding", value)

    def _encode(self):
        padding = self.padding if self.padding is not None else -1
        return struct.pack("<4sB???i", b"EMB1", _POOLS.index(self.pool), self.weighted,
                           self.frequency, self.average, padding)


@dataclass(frozen=True, slots=True)
class Limits:
    """Local lookup admission before host arrays or data packets are allocated."""

    tokens: int = 1 << 20
    bags: int = 1 << 20
    requests: int = 1 << 20
    runs: int = 65536

    def __post_init__(self):
        for name in ("tokens", "bags", "requests", "runs"):
            number = integer(getattr(self, name), name, 1 << 26, 1)
            object.__setattr__(self, name, number)
