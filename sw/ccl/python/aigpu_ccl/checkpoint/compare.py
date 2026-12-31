# SPDX-License-Identifier: Apache-2.0
"""Exact logical state comparison across revisions with different ownership maps."""

from __future__ import annotations

from dataclasses import dataclass
from math import prod

import numpy as np

from aigpu_drm.tensor import Scalar

from .._util import instance
from ..managed import Budget
from ..replicated.buffers import allocate
from . import manifest
from .catalog import Revision
from .recover import Cost, Restore

_ELEMENTS = 65536


@dataclass(frozen=True, slots=True)
class Difference:
    """Changes by stored bit pattern. Coordinates are in global logical C order."""

    name: str
    shape: tuple[int, ...]
    scalar: Scalar
    changed: int
    bytes: int
    first: tuple[int, ...] | None
    last: tuple[int, ...] | None

    @property
    def elements(self):
        return prod(self.shape)

    @property
    def equal(self):
        return self.changed == 0


@dataclass(frozen=True, slots=True)
class Comparison:
    """Differences in canonical field order, with frame I/O for each comparison partition."""

    left: Revision
    right: Revision
    fields: tuple[Difference, ...]
    reads: tuple[tuple[Cost, Cost], ...]
    arrays: int

    @property
    def equal(self):
        return all(item.equal for item in self.fields)

    @property
    def changed(self):
        return sum(item.changed for item in self.fields)

    @property
    def bytes(self):
        return sum(item.bytes for item in self.fields)

    @property
    def io(self):
        return sum(a.bytes + b.bytes for a, b in self.reads)


def _coordinate(box, key, scalar):
    if scalar:
        return ()
    local = np.unravel_index(key, box.shape)
    return tuple(int(i) + base for i, base in zip(local, box.origin, strict=True))


class _Counter:
    def __init__(self, name, field):
        self.name = name
        self.field = field
        self.changed = self.bytes = 0
        self.first = self.last = None

    def update(self, rank, left, right):
        box = self.field.mapping.local(rank)
        width = self.field.scalar.width
        a = left.reshape(-1).view(np.uint8).reshape(-1, width)
        b = right.reshape(-1).view(np.uint8).reshape(-1, width)
        for at in range(0, len(a), _ELEMENTS):
            end = min(len(a), at + _ELEMENTS)
            self._count(box, at, a[at:end], b[at:end])

    def _count(self, box, start, left, right):
        delta = left != right
        count = int(np.count_nonzero(delta))
        if not count:
            return
        bits = np.any(delta, axis=1)
        self.bytes += count
        self.changed += int(np.count_nonzero(bits))
        low = start + int(bits.argmax())
        high = start + len(bits) - 1 - int(bits[::-1].argmax())
        first = _coordinate(box, low, self.field.single)
        last = _coordinate(box, high, self.field.single)
        self.first = first if self.first is None else min(first, self.first)
        self.last = last if self.last is None else max(last, self.last)

    def result(self):
        return Difference(self.name, self.field.shape, self.field.scalar, self.changed, self.bytes,
                          self.first, self.last)


def _owner(directory, destination, a, b, counters, budget):
    rank = destination.rank
    masks = 0
    for spec in destination.layouts.values():
        budget.tensor.admit(spec)
        elements = min(_ELEMENTS, prod(spec.shape))
        # One boolean per byte, plus element flags and their possible
        # contiguous copy when finding the last true flag in reverse.
        masks = max(masks, elements * (spec.scalar.width + 2))
    needed = 2 * destination.logical_bytes + max(masks, a.demand(rank), b.demand(rank))
    budget.admit(needed)
    left = allocate(destination)
    right = allocate(destination)
    before = a.walk(directory, rank, left)
    after = b.walk(directory, rank, right)
    for name in left:
        counters[name].update(rank, left[name], right[name])
    return before, after, needed


def compare(directory, left, right, placement, limits, budget):
    instance(budget, Budget, "comparison budget")
    source = manifest.load(directory, left)
    target = manifest.load(directory, right)
    source.schema.check(target.schema)
    if placement is None:
        placement = target.schema.storage
    a = Restore(source, placement, limits)
    b = Restore(target, placement, limits)
    counters = {name: _Counter(name, field) for name, field in placement.items()}
    charges = []
    peak = 0
    for rank in range(placement.size):
        local = placement.local(rank)
        read, updated, demand = _owner(directory, local, a, b, counters, budget)
        charges.append((read, updated))
        peak = max(peak, demand)
    fields = tuple(item.result() for item in counters.values())
    return Comparison(left, right, fields, tuple(charges), peak)
