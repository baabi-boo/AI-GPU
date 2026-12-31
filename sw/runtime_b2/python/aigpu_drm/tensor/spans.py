# SPDX-License-Identifier: Apache-2.0
"""Exact byte and page footprint of a bounded affine view, including aliased reads."""

from __future__ import annotations

from dataclasses import dataclass

from .._base import checked, number
from ..config import PAGE_BYTES
from .layout import Layout


@dataclass(frozen=True, slots=True)
class Limits:
    """Host per-operation caps, applied before allocating arrays or touching the lease.

    The run budget bounds candidate intervals per axis, including intervals
    that later coalesce. The other caps bound dense output and bounding span.
    """

    bytes: int = 128 << 20
    span: int = 16 << 20
    runs: int = 65536

    def __post_init__(self):
        for key, maximum in (("bytes", 1 << 30), ("span", 128 << 20), ("runs", 1 << 20)):
            object.__setattr__(self, key, number(getattr(self, key), key, maximum, 1))

    def admit(self, layout):
        if layout.nbytes > self.bytes:
            raise ValueError("logical tensor exceeds transfer byte limit")
        if layout.span > self.span:
            raise ValueError("tensor bounding interval exceeds transfer span limit")


@dataclass(frozen=True, slots=True, order=True)
class Segment:
    """Half-open range of bytes relative to storage, or absolute page indices."""

    start: int
    end: int

    @property
    def length(self):
        return self.end - self.start


def _merge(sorted_intervals):
    result = []
    for start, end in sorted_intervals:
        if not result or start > result[-1].end:
            result.append(Segment(start, end))
        elif end > result[-1].end:
            result[-1] = Segment(result[-1].start, end)
    return tuple(result)


def _segments(layout, cap):
    # Normalize negative directions to the lowest address first. One
    # interval per element would be prohibitive for large dense views.
    origin = layout.bounds[0]
    runs = (Segment(origin, origin + layout.scalar.width),)
    for step, count in layout._ordered():
        if step == 0:
            continue
        if len(runs) == 1 and step <= runs[0].length:
            runs = (Segment(origin, runs[0].end + (count - 1) * step),)
            continue
        if count > cap // len(runs):
            raise ValueError("strided tensor exceeds interval expansion limit")
        pieces = ((part.start + bias, part.end + bias)
                  for index in range(count) for bias in (index * step,) for part in runs)
        runs = _merge(pieces if step >= runs[-1].end - origin else sorted(pieces))
    return runs


@dataclass(frozen=True, slots=True, init=False)
class Footprint:
    """Union of all bytes touched by one affine view.

    Distinct segments are ordered and disjoint. Repeated addresses from
    broadcast or intersecting windows only contribute once.
    """

    layout: Layout
    segments: tuple[Segment, ...]
    bytes: int

    def __init__(self, layout, limits=Limits()):
        checked(limits, Limits).admit(checked(layout, Layout))
        segments = _segments(layout, limits.runs)
        total = sum(piece.length for piece in segments)
        if total > layout.nbytes or total > layout.span:
            raise RuntimeError("invalid tensor interval union")
        object.__setattr__(self, "layout", layout)
        object.__setattr__(self, "segments", segments)
        object.__setattr__(self, "bytes", total)

    @property
    def unique(self):
        """Exact alias test after interval expansion."""
        return self.bytes == self.layout.nbytes

    @property
    def gaps(self):
        return self.layout.span - self.bytes

    def pages(self, offset=0):
        """Absolute page intervals, adding the containing region's backing offset."""
        base = number(offset, "backing offset")
        return _merge(((base + p.start) // PAGE_BYTES, (base + p.end - 1) // PAGE_BYTES + 1)
                      for p in self.segments)

    def intersects(self, other, *, delta=0):
        """Test two occupied byte sets when the other origin is delta bytes later."""
        shift = number(delta, "other origin delta", (1 << 63) - 1, -(1 << 63))
        right = checked(other, Footprint).segments
        j = 0
        for left in self.segments:
            while j < len(right) and right[j].end + shift <= left.start:
                j += 1
            if j == len(right):
                return False
            if right[j].start + shift < left.end:
                return True
        return False

    def writes(self, backing_offset=0):
        """Generate upload slices with a predictable native version increment.

        The software board accepts 1024 inline bytes per transaction. Its
        working-set mode can shorten a leading transaction to finish at a
        natural boundary. Split that prefix here under every policy so that
        a successful span advances the version by ceil(length / 1024).
        """
        base = number(backing_offset, "backing offset")
        for piece in self.segments:
            prefix = -(base + piece.start) % IO_BYTES
            if 0 < prefix < piece.length:
                yield Segment(piece.start, piece.start + prefix)
                yield Segment(piece.start + prefix, piece.end)
            else:
                yield piece


# DRM_AIGPU_IO_BYTES in uapi/drm/aigpu_memory.h
IO_BYTES = 1024
