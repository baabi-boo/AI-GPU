# SPDX-License-Identifier: Apache-2.0
"""Ragged query distribution, bounded candidate replies and transparent traffic accounting."""

from __future__ import annotations

from dataclasses import dataclass
import struct

import numpy as np

from .._util import integer
from ..owner import Encoding
from ..request import Request
from . import operands
from .activity import Execution
from .request import Blocked
from .volume import Volume


_RECORD = struct.Struct("<QQ")
PAIR = np.dtype([("row", "<i8"), ("score", "<f8")])


@dataclass(frozen=True, slots=True)
class Work:
    """Logical work on one rank. Transport bytes count self traffic as well."""

    local_queries: int
    total_queries: int
    exclusions: int
    rows: int
    width: int
    blocks: int
    candidates_sent: int
    candidates_received: int
    arrays: int
    execution: Execution | None = None
    encoding: Encoding = Encoding()
    backend: str = "python"

    @property
    def products(self):
        """Worst-case coordinate products in a complete dot-product scan before exclusions."""
        return self.total_queries * self.rows * self.width

    @property
    def query_bytes(self):
        """Total query coordinates and exclusions available after the two gathers."""
        return self.total_queries * self.width * self.encoding.query_bytes + 8 * self.exclusions

    @property
    def reply_bytes(self):
        return PAIR.itemsize * self.candidates_sent

    @property
    def volume(self):
        """Directional payloads, reconciled with device traffic for completed scans."""
        record = Volume._predict(self)
        if self.execution is not None:
            record.check_device(self.execution.receipt)
        return record


def _gather(tx, lengths, source):
    total = sum(lengths)
    shape = (total, source.shape[1])
    if not total:
        return np.empty(shape, dtype=source.dtype)
    request = Request("all_gather", source.dtype, shape, lengths=lengths)
    result = tx.execute(request, source)
    if result.dtype != source.dtype or result.shape != shape:
        raise ValueError("invalid gathered query packet")
    return result


def _active(index, rank):
    first, end = index.table.interval(rank)
    padding = index.padding
    return end - first - int(padding is not None and first <= padding < end)


@dataclass(frozen=True, slots=True)
class Exchange:
    """Agreement for one query gather and an owner-to-source candidate shuffle."""

    counts: tuple[int, ...]
    blocked: tuple[int, ...]
    caps: tuple[int, ...]
    rank: int

    @property
    def local(self):
        return self.counts[self.rank]

    @property
    def first(self):
        return sum(self.counts[:self.rank])

    @property
    def total(self):
        return sum(self.counts)

    @property
    def cap(self):
        return self.caps[self.rank]

    @property
    def received(self):
        return self.local * sum(self.caps)

    @property
    def sent(self):
        return self.total * self.cap

    @classmethod
    def negotiate(cls, index, tx, batch, limits):
        packet = _RECORD.pack(batch.size, len(batch.pairs))
        records = tx._gather("query_counts", packet)
        if any(len(record) != _RECORD.size for record in records):
            raise ValueError("invalid retrieval count record")
        values = [_RECORD.unpack(part) for part in records]
        counts = tuple(count for count, _ in values)
        excluded = tuple(length for _, length in values)
        if counts[tx.rank] != batch.size or excluded[tx.rank] != len(batch.pairs):
            raise ValueError("local retrieval counts differ from agreement")
        integer(sum(counts), "total queries", limits.queries)
        integer(sum(excluded), "total exclusions", limits.exclusions)
        return cls.prepare(index, counts, excluded, tx.rank)

    @classmethod
    def prepare(cls, index, counts, excluded, rank):
        if len(counts) != index.table.size or len(excluded) != index.table.size:
            raise ValueError("one source count and exclusion count per owner are required")
        active = index.table.rows - (index.padding is not None)
        if any(n > active * q for q, n in zip(counts, excluded)):
            raise ValueError("exclusion count exceeds active catalog entries")
        caps = tuple(min(index.k, _active(index, i)) for i in range(index.table.size))
        return cls(counts, excluded, caps, rank)

    def work(self, index, *, tile=None):
        first, end = index.table.interval(self.rank)
        rows = end - first
        width = index.table.width
        if tile is None:
            tile = min(rows, index.block_rows) if self.total and self.cap else 0
        blocks = (rows + tile - 1) // tile if tile else 0
        encoding = index.encoding
        query_storage = encoding.query_bytes * width * (self.total + self.local)
        # The independent checker widens all gathered queries, but
        # only one tile of rows at a time. An unchecked direct scan
        # stages the frozen input, dense copy and transfer scratch in
        # the original storage type. The planner charges gaps in the
        # bounding span separately.
        tile_scalar = encoding.table_bytes
        if index.scorer is not None and index.scorer.verify:
            tile_scalar = 4
            if encoding.queries != "f32":
                query_storage += 4 * width * self.total
        # Gathered + local queries, filters and boundaries, decoded
        # tile, optional norms, owner heaps, packed replies, source
        # heap scratch, and independent public results.
        arrays = (query_storage
                  + 64 * (sum(self.blocked) + self.total + 1)
                  + tile * (4 * tile_scalar * width + 16)
                  + 48 * (self.received + self.sent + self.local * index.k)
                  + 128 * (self.sent + (index.k if self.local else 0)))
        backend = index.scorer.engine.backend if index.scorer is not None else "python"
        return Work(self.local, self.total, sum(self.blocked), rows, width, blocks,
                    self.sent, self.received, arrays, encoding=encoding, backend=backend)

    def gather(self, index, tx, batch):
        queries = _gather(tx, self.counts, batch.queries)
        operands.queries(queries, (self.total, index.table.width), index.encoding, "gathered queries")
        pairs = _gather(tx, self.blocked, batch.pairs.view(np.int8))
        blocked = Blocked.receive(index, self.counts, self.blocked, pairs)
        return queries, blocked

    def replies(self, tx, packed):
        if packed.shape != (self.total, self.cap) or packed.dtype != PAIR:
            raise ValueError("invalid owner candidate packet")
        if not self.total or not sum(self.caps):
            return np.empty(0, dtype=PAIR)
        lengths = tuple(tuple(size * count for count in self.counts) for size in self.caps)
        request = Request("all_to_all", np.int8, (0, PAIR.itemsize), lengths=lengths)
        result = tx.execute(request, packed.reshape(self.sent, 1).view(np.int8))
        if result.shape != (self.received, PAIR.itemsize) or result.dtype != np.int8:
            raise ValueError("invalid received candidate packet")
        return result.view(PAIR).reshape(-1)
