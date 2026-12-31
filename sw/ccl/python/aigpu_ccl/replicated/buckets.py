# SPDX-License-Identifier: Apache-2.0
"""Bounded fusion of whole and partial tensor boxes into collective calls."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from aigpu_drm.tensor import Scalar

from ..request import Request
from ..shards import Box
from .rules import BucketLimits, Ownership


def scalar_dtype(scalar):
    """Native CCL interprets uint16 as BF16 storage. Other raw integers stay opaque."""
    return scalar.bits if scalar == Scalar.BF16 else scalar.dtype


@dataclass(frozen=True, slots=True)
class Piece:
    """Consecutive C-order elements in one rectangular ownership box.

    Index and count refer to tensor elements. Offset and bytes refer
    to the dense global bucket after any precision change.
    """

    name: str
    owner: int
    box: Box
    index: int
    count: int
    offset: int
    bytes: int

    @property
    def elements(self):
        return slice(self.index, self.index + self.count)

    def interval(self, start=0):
        return slice(self.offset - start, self.offset + self.bytes - start)


@dataclass(frozen=True, slots=True)
class Bucket:
    """One data call. Owner ranges use bytes, including for numeric requests."""

    request: Request
    pieces: tuple[Piece, ...]
    ends: tuple[int, ...]

    @property
    def bytes(self):
        return self.ends[-1]

    def begin(self, rank):
        return self.ends[rank - 1] if rank else 0

    def length(self, rank):
        return self.ends[rank] - self.begin(rank)

    def source_bytes(self, ownership, rank):
        if not ownership.reads(rank):
            return 0
        return self.length(rank) if ownership.partitioned_input else self.bytes

    def result_bytes(self, ownership, rank):
        if not ownership.writes(rank):
            return 0
        return self.length(rank) if ownership.partitioned_output else self.bytes


@dataclass(frozen=True, slots=True)
class _Family:
    """The published scalar alone determines the numeric storage of a bucket."""

    scalar: Scalar | None = None
    reduction: str = "sum"
    overflow: str = "saturate"

    @property
    def dtype(self):
        return np.dtype(np.int8) if self.scalar is None else scalar_dtype(self.scalar)

    def request(self, ownership, lengths):
        itemsize = self.dtype.itemsize
        if any(n % itemsize for n in lengths):
            raise RuntimeError("incomplete numeric element in bucket")
        units = tuple(n // itemsize for n in lengths)
        partitioned = ownership.partitioned_input or ownership.partitioned_output
        return Request(ownership.operation, self.dtype, (sum(units),), root=ownership.root,
                       lengths=units if partitioned else None, reduction=self.reduction,
                       overflow=self.overflow)


def _groups(ownership):
    """Preserve the first occurrence of each family in sorted field order."""
    result = {}
    for name in ownership.placement:
        if ownership.rules:
            rule = ownership.rules[name]
            key = _Family(ownership.result[name].scalar, rule.operation, rule.overflow)
        else:
            key = _Family()
        result.setdefault(key, []).append(name)
    return result


class _Builder:
    """Build one owner-contiguous bucket at a time and charge limits incrementally."""

    def __init__(self, ownership, limits):
        self.ownership = ownership
        self.limits = limits
        self.buckets = []
        self.total = 0
        self.pieces = []
        self.used = 0

    def flush(self, family):
        if not self.pieces:
            return
        if len(self.buckets) == self.limits.buckets:
            raise ValueError("operation exceeds bucket count limit")
        lengths = [0] * self.ownership.size
        for item in self.pieces:
            lengths[item.owner] += item.bytes
        ends = []
        offset = 0
        for length in lengths:
            offset += length
            ends.append(offset)
        request = family.request(self.ownership, lengths)
        self.buckets.append(Bucket(request, tuple(self.pieces), tuple(ends)))
        self.pieces = []
        self.used = 0

    def append(self, family, rank, name):
        field = self.ownership.result[name]
        box = field.mapping.local(rank)
        if not box.volume:
            return
        width = field.scalar.width
        if width > self.limits.bytes:
            raise ValueError(f"one element of {name} exceeds bucket byte limit")
        cursor = 0
        while cursor < box.volume:
            room = (self.limits.bytes - self.used) // width
            if not room:
                self.flush(family)
                room = self.limits.bytes // width
            length = min(room, box.volume - cursor)
            if self.total == self.limits.pieces:
                raise ValueError("operation exceeds piece count limit")
            self.pieces.append(Piece(name, rank, box, cursor, length, self.used, length * width))
            self.total += 1
            cursor += length
            self.used += length * width

    def build(self):
        for family, names in _groups(self.ownership).items():
            # Rank first makes each owner's bytes an uninterrupted interval
            # for both all-gather and reduce-scatter, without padding.
            for rank in range(self.ownership.size):
                for name in names:
                    self.append(family, rank, name)
            self.flush(family)
        return tuple(self.buckets)


def compile_buckets(ownership: Ownership, limits: BucketLimits):
    result = _Builder(ownership, limits).build()
    if sum(bucket.bytes for bucket in result) != ownership.result.logical_bytes:
        raise RuntimeError("bucket payload does not cover every result element")
    return result
