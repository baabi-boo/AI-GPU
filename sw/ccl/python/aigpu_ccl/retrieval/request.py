# SPDX-License-Identifier: Apache-2.0
"""Bounded query validation and canonical per-query exclusion lists."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .._util import instance, integer, sequence
from ..embedding.inputs import indices
from ..owner import Encoding
from . import operands
from .volume import Links


@dataclass(frozen=True, slots=True)
class Limits:
    """Per-worker admission limits in addition to managed storage and session budgets."""

    queries: int = 65536
    exclusions: int = 1 << 20
    products: int = 1 << 26
    links: Links = Links()

    def __post_init__(self):
        instance(self.links, Links, "links")
        for name, bound in (("queries", 1 << 24), ("exclusions", 1 << 27),
                            ("products", 1 << 40)):
            value = integer(getattr(self, name), name, bound, 1)
            object.__setattr__(self, name, value)


def _exclusions(exclude, rows, queries, limits):
    if exclude is None:
        return None
    offsets, ids = sequence(exclude, "exclusion arrays", 2, 2)
    blocked = indices(ids, "excluded ids", rows - 1)
    if blocked.ndim != 1:
        raise ValueError("excluded ids must be a vector")
    integer(blocked.size, "excluded count", limits.exclusions)
    bounds = indices(offsets, "exclusion offsets", blocked.size)
    if bounds.shape != (queries + 1,):
        raise ValueError("expected one exclusion offset per query and a final sentinel")
    if bounds[0] or bounds[-1] != blocked.size or np.any(bounds[1:] < bounds[:-1]):
        raise ValueError("exclusion offsets must be nondecreasing and cover all excluded ids")
    return bounds, blocked


def _labels(values, rows, queries, padding):
    valid = indices(values, "target rows", rows - 1)
    if valid.shape != (queries,):
        raise ValueError("one target is required per training query")
    if padding is not None and np.any(valid == padding):
        raise ValueError("a positive target cannot be the padding row")
    return valid


def _pairs(count, supplied, labels, padding, maximum):
    """Send only distinct (query, global id) pairs, removing padding and adding any target."""
    packed = np.empty((maximum, 2), dtype="<u4")
    used = 0
    for i in range(count):
        start = used
        if supplied is not None:
            bounds, blocked = supplied
            part = blocked[int(bounds[i]):int(bounds[i + 1])]
            packed[used:used + part.size, 1] = part
            used += part.size
        if labels is not None:
            packed[used, 1] = labels[i]
            used += 1
        if used == start:
            continue
        ids = np.unique(packed[start:used, 1])
        if padding is not None:
            ids = ids[ids != padding]
        used = start + ids.size
        packed[start:used, 0] = i
        packed[start:used, 1] = ids
    return packed[:used].copy()


@dataclass(frozen=True, slots=True, eq=False)
class Batch:
    """One worker's queries and the rows it excludes from the ranking."""

    queries: np.ndarray
    pairs: np.ndarray
    labels: np.ndarray | None

    @property
    def size(self):
        return self.queries.shape[0]

    @classmethod
    def prepare(cls, table, padding, queries, exclude, labels, train, limits, budget,
                encoding=Encoding()):
        instance(limits, Limits, "retrieval limits")
        if type(queries) is not np.ndarray or queries.ndim != 2:
            raise TypeError("queries must be a two-dimensional NumPy array")
        count = integer(queries.shape[0], "queries", limits.queries)
        supplied = _exclusions(exclude, table.rows, count, limits)
        maximum = 0 if supplied is None else supplied[1].size
        target = None
        if train:
            target = _labels(labels, table.rows, count, padding)
            maximum += count
        integer(maximum, "exclusions including targets", limits.exclusions)
        budget.admit(queries.nbytes + 40 * maximum + 8 * count)
        operands.queries(queries, (count, table.width), encoding)
        blocked = _pairs(count, supplied, target, padding, maximum)
        return cls(queries, blocked, target)


@dataclass(frozen=True, slots=True, eq=False)
class Blocked:
    """Sorted and deduplicated row filters for a rank-ordered batch of queries."""

    offsets: np.ndarray
    rows: np.ndarray

    @staticmethod
    def receive(index, counts, records, packet):
        if packet.shape != (sum(records), 8) or packet.dtype != np.int8:
            raise ValueError("invalid exclusion packet shape")
        data = packet.view("<u4")
        lengths = np.zeros(sum(counts), dtype=np.intp)
        first_query = 0
        start = 0
        for count, length in zip(counts, records):
            part = data[start:start + length]
            queries, ids = part[:, 0], part[:, 1]
            unordered = (queries[1:] == queries[:-1]) & (ids[1:] <= ids[:-1])
            if np.any(queries >= count) or np.any(ids >= index.table.rows):
                raise ValueError("invalid query or row in exclusion packet")
            if np.any(queries[1:] < queries[:-1]) or np.any(unordered):
                raise ValueError("exclusions must be strictly ordered within each source")
            if index.padding is not None and np.any(ids == index.padding):
                raise ValueError("padding must not be transmitted as an exclusion")
            lengths[first_query:first_query + count] = np.bincount(
                queries.astype(np.intp), minlength=count)
            first_query += count
            start += length
        offsets = np.empty(lengths.size + 1, dtype=np.intp)
        offsets[0] = 0
        np.cumsum(lengths, out=offsets[1:])
        return Blocked(offsets, data[:, 1].copy())

    def for_query(self, ordinal):
        return self.rows[self.offsets[ordinal]:self.offsets[ordinal + 1]]

    def interval(self, ordinal, first, end):
        row = self.for_query(ordinal)
        begin = int(np.searchsorted(row, first))
        stop = int(np.searchsorted(row, end))
        return row[begin:stop]
