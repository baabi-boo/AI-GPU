# SPDX-License-Identifier: Apache-2.0
"""Portable striped pass boundaries for repeated evaluation of the same source sizes."""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
import struct

import numpy as np

from .. import _abi
from .._util import instance, integer, sequence
from ..managed import Budget, Receipt
from ..transport import Call
from . import activity
from .batching import Batches, _retained
from .exchange import Work, _gather
from .packing import _execute
from .program import Matches
from .request import Limits
from .stripes import Offer
from .volume import Volume


_MAGIC = b"RPS1"
_HEADER = struct.Struct("<4sII")
_MAX_ROUNDS = 65536
_MAX_ENTRIES = 1 << 22


@dataclass(frozen=True, slots=True, eq=False)
class Replay:
    """One successfully re-admitted schedule, including its actual owner forecasts."""

    matches: Matches
    stripes: Stripes
    offers: tuple[Offer, ...]
    retained: int
    planning_bytes: int
    rounds: tuple[Work, ...]
    receipt: Receipt
    context: bytes

    @property
    def volume(self):
        return Volume.summarize(self.rounds)

    def profile(self, *, group=False):
        return activity.Profile.summarize(self.rounds, group=group)


def _entries(size, passes):
    members = integer(size, "striped worker count", _abi.MAX_RANKS, 1)
    intervals = integer(passes, "striped pass count", _MAX_ROUNDS)
    return members, intervals


def _prefix(counts, end):
    from ..evaluation.settings import _prefix as fair

    return fair(counts, end)


@dataclass(frozen=True, slots=True)
class Stripes:
    """An immutable partition of the fair query sequence.

    Counts describe the sizes of the input matrices, not row
    ownership of the catalog. Each end is an exclusive global
    position. This contains no query contents, optimizer state,
    file paths or references to an engine, group or previous run.
    """

    counts: tuple[int, ...]
    ends: tuple[int, ...]

    def __post_init__(self):
        sizes = sequence(self.counts, "source counts", minimum=1)
        counts = tuple(integer(n, "source queries", _MAX_ENTRIES) for n in sizes)
        total = integer(sum(counts), "total queries", _MAX_ENTRIES)
        raw = sequence(self.ends, "striped endpoints", _MAX_ROUNDS)
        ends = []
        position = 0
        for value in raw:
            position = integer(value, "next striped endpoint", total, position + 1)
            ends.append(position)
        if position != total:
            raise ValueError("striped endpoints must cover every query")
        object.__setattr__(self, "counts", counts)
        object.__setattr__(self, "ends", tuple(ends))

    @property
    def total(self):
        return self.ends[-1] if self.ends else 0

    @property
    def passes(self):
        return len(self.ends)

    @property
    def size(self):
        return len(self.counts)

    def encode(self):
        """Produce a little-endian shape record for a future collective."""
        body = self.counts + self.ends
        return _HEADER.pack(_MAGIC, self.size, self.passes) + struct.pack(f"<{len(body)}I", *body)

    @classmethod
    def decode(cls, data):
        """Validate exact wire size and coverage before constructing a plan."""
        if type(data) is not bytes:
            raise TypeError("striped schedule requires a bytes object")
        if len(data) < _HEADER.size:
            raise ValueError("truncated striped schedule header")
        magic, size, passes = _HEADER.unpack_from(data)
        _entries(size, passes)
        count = size + passes
        if magic != _MAGIC or len(data) != _HEADER.size + 4 * count:
            raise ValueError("invalid striped schedule version or length")
        values = struct.unpack_from(f"<{count}I", data, _HEADER.size)
        return cls(values[:size], values[size:])

    def windows(self, rank):
        """Generate local slices and per-member counts for this source."""
        from ..evaluation.settings import Window

        rank = integer(rank, "source rank", self.size - 1)
        first = (0,) * self.size
        for ordinal, endpoint in enumerate(self.ends):
            last = _prefix(self.counts, endpoint)
            counts = tuple(b - a for a, b in zip(first, last))
            yield Window(ordinal, first[rank], last[rank], counts)
            first = last

    def _rows(self, tx, requests):
        """Count fresh exclusions only at pass boundaries, in local source order."""
        if requests.size != self.counts[tx.rank]:
            raise ValueError("local queries changed the striped source count")
        values = np.empty(self.passes, dtype="<u4")
        indices = requests.pairs[:, 0]
        previous = 0
        for window in self.windows(tx.rank):
            end = bisect_left(indices, window.stop, previous)
            values[window.ordinal] = end - previous
            previous = end
        if previous != len(indices):
            raise ValueError("exclusion rows lie outside the schedule")
        # All ranks contribute one count per pass, including zeros.
        payload = values.reshape(-1, 1).view(np.int8)
        flattened = _gather(tx, (self.passes,) * self.size, payload)
        matrix = flattened.view("<u4").reshape(self.size, self.passes)
        if memoryview(matrix[tx.rank]) != memoryview(values):
            raise ValueError("local replay count vector changed at the collective")
        return matrix

    def _admit(self, batches, tx, frozen, requests, limits):
        index = batches.index
        rank = tx.rank
        first, stop = index.table.interval(rank)
        integer(self.total * (stop - first) * index.table.width, "owner products", batches.products)
        retained = _retained(index, requests.size, len(requests.pairs))
        matrix_bytes = self.size * self.passes * 4
        tx.budget.admit(retained + matrix_bytes + 4 * self.passes)
        lengths = self._rows(tx, requests)
        integer(int(lengths.sum(dtype=np.uint64)), "replay exclusions", batches.exclusions)
        with frozen.capture(limits=tx.budget.image) as image:
            layout = None if image is None else image.schema[index.table.name]
        forecasts = []
        # Reserve only the shape matrix and retained answers during
        # planning, then use the identical admission on execution.
        retained += matrix_bytes
        with tx.reserve(retained):
            position = 0
            for window in self.windows(rank):
                exclusions = tuple(map(int, lengths[:, window.ordinal]))
                planned = index.forecast(rank, window.counts, exclusions=exclusions,
                                         layout=layout, limits=limits, budget=tx.budget)
                forecasts.append(Offer(position, window.start, window.counts, exclusions, planned))
                position += window.size
        tx.barrier("replay_admitted")
        return tuple(forecasts), retained

    def replay(self, batches, group, source, queries, *, exclude=None, versions=None,
               context=b"", limits=Limits(), budget=Budget(), call=Call()):
        """Recheck every boundary against fresh source, placement and resource limits.

        Replaying fixes the order and number of passes. Exclusions,
        scalar formats, tile heights, engine and table data may all
        change. A failure in admission aborts without engine work.
        """
        instance(batches, Batches, "batches")
        record = self.encode()
        with batches._open(group, source, queries, exclude, versions, context, limits, budget,
                           call, schedule=record) as session:
            tx, frozen, requests, identity = session
            if tx.size != self.size:
                raise ValueError("incorrect group size for striped replay")
            integer(self.total, "replayed query count", batches.queries)
            integer(self.passes, "replayed pass count", batches.rounds)
            offers, retained = self._admit(batches, tx, frozen, requests, limits)
            answers, work = _execute(batches.index, tx, frozen, requests, limits, retained, offers)
        planning = len(record) + self.size * self.passes * 4
        return Replay(answers, self, offers, retained, planning, work, tx.receipt(), identity)
