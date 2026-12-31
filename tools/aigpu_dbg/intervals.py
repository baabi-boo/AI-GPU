# SPDX-License-Identifier: Apache-2.0
"""Lookup over possibly overlapping half-open ranges with stable tie breaking."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from typing import Generic, Iterable, TypeVar

from .binary import require

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class Interval(Generic[T]):
    start: int
    stop: int
    value: T

    def __post_init__(self):
        require(0 <= self.start < self.stop, "empty or negative interval")

    @property
    def size(self):
        return self.stop - self.start

    def contains(self, address):
        return self.start <= address < self.stop


class Index(Generic[T]):
    """An interval tree storing each item once in the center it crosses."""

    def __init__(self, items: Iterable[Interval[T]] = ()):
        ordered = sorted(items, key=lambda item: item.start)
        self._root = self._build(ordered)
        self._size = len(ordered)

    def __len__(self):
        return self._size

    @staticmethod
    def _build(items):
        if not items:
            return None
        center = items[len(items) // 2].start
        left = []
        right = []
        crossing = []
        for item in items:
            if item.stop <= center:
                left.append(item)
            elif item.start > center:
                right.append(item)
            else:
                crossing.append(item)
        by_end = sorted(crossing, key=lambda item: -item.stop)
        return (center, crossing, by_end, Index._build(left), Index._build(right))

    def at(self, address):
        node = self._root
        while node:
            center, by_start, by_end, left, right = node
            if address < center:
                for item in by_start:
                    if item.start > address:
                        break
                    yield item
                node = left
            else:
                for item in by_end:
                    if item.stop <= address:
                        break
                    yield item
                node = right

    def overlapping(self, start, stop):
        require(0 <= start < stop, "invalid range query")
        work = [self._root]
        while work:
            node = work.pop()
            if not node:
                continue
            center, by_start, by_end, left, right = node
            if stop <= center:
                for item in by_start:
                    if item.start >= stop:
                        break
                    yield item
                work.append(left)
            elif start > center:
                for item in by_end:
                    if item.stop <= start:
                        break
                    yield item
                work.append(right)
            else:
                yield from by_start
                work.extend((left, right))


class Ranges:
    """Canonical union of ranges, used when collecting sparse memory slices."""

    def __init__(self, items):
        merged = []
        for lo, hi in sorted(items):
            require(0 <= lo < hi, "invalid region bounds")
            if merged and lo <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(hi, merged[-1][1]))
            else:
                merged.append((lo, hi))
        self.items = tuple(merged)
        self.starts = tuple(item[0] for item in merged)

    def contains(self, start, size):
        require(start >= 0 and size > 0, "invalid memory request")
        index = bisect_right(self.starts, start) - 1
        return index >= 0 and self.items[index][1] >= start + size

    def holes(self, start, stop):
        require(0 <= start < stop, "invalid memory query")
        index = max(0, bisect_right(self.starts, start) - 1)
        for lo, hi in self.items[index:]:
            if lo >= stop:
                break
            if lo > start:
                yield start, lo
            start = max(start, hi)
            if start >= stop:
                return
        yield start, stop
