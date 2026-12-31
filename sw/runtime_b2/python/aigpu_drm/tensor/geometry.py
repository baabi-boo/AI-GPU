# SPDX-License-Identifier: Apache-2.0
"""Lower two affine address functions to a bounded sequence of copy boxes."""

from __future__ import annotations

from dataclasses import dataclass
from math import prod

from .._base import checked, flag, number
from .layout import Layout


@dataclass(frozen=True, slots=True)
class Box:
    """One pair of linear or pitched ranges. All positions and pitches use bytes."""

    destination: int
    source: int
    width: int
    rows: int = 1
    planes: int = 1
    dst_row: int = 0
    src_row: int = 0
    dst_plane: int = 0
    src_plane: int = 0

    @property
    def linear(self):
        return self.rows == 1 and self.planes == 1

    @property
    def dst_bytes(self):
        return self.width + (self.rows - 1) * self.dst_row + (self.planes - 1) * self.dst_plane

    @property
    def src_bytes(self):
        return self.width + (self.rows - 1) * self.src_row + (self.planes - 1) * self.src_plane

    @property
    def payload(self):
        return self.width * self.rows * self.planes


@dataclass(frozen=True, slots=True)
class _Step:
    count: int
    dst: int
    src: int

    def fits(self, dst, src):
        return self.dst >= dst and self.src >= src


_SINGLE = _Step(1, 0, 0)


def _axes(destination, source):
    """Choose the increasing destination orientation for each varying dimension."""
    to = destination.offset
    origin = source.offset
    result = []
    for count, dst, src in zip(destination.shape, destination.strides, source.strides):
        if count == 1:
            continue
        if dst < 0:
            to += (count - 1) * dst
            origin += (count - 1) * src
            dst = -dst
            src = -src
        result.append(_Step(count, dst, src))
    result.sort(key=lambda item: (item.dst, item.src))
    return to, origin, result


def _choose(width, steps):
    """Find the largest legal pair of pitched dimensions.

    Crossing stride orders, repeated source addresses and reverse-only
    axes can still be represented as outer iterations. A plane may use
    the last row's padding instead of a multiple of the full pitch.
    """
    best = 1
    choice = (_SINGLE, _SINGLE)
    for i, row in enumerate(steps):
        if not row.fits(width, width):
            continue
        if row.count > best:
            choice = row, _SINGLE
            best = row.count
        dst_span = width + row.dst * (row.count - 1)
        src_span = width + row.src * (row.count - 1)
        for plane in steps[i+1:]:
            area = row.count * plane.count
            if area > best and plane.fits(dst_span, src_span):
                best = area
                choice = row, plane
    return choice


@dataclass(frozen=True, slots=True, init=False)
class Geometry:
    """Dimension factorization independent of the selected page and queue budgets.

    Destination uniqueness and source/destination overlap are separate
    admission checks performed against concrete storage by CopyPlan.
    """

    destination: Layout
    source: Layout
    width: int
    boxes: int
    rows: int
    planes: int
    _dst: int
    _src: int
    _outer: tuple[_Step, ...]
    _row: _Step
    _plane: _Step

    def __init__(self, destination, source, *, linear_only=False, max_boxes=4096):
        if checked(destination, Layout).shape != checked(source, Layout).shape:
            raise ValueError("copy operands require identical shapes")
        if destination.scalar is not source.scalar:
            raise TypeError("copy operands require identical scalar encodings")
        maximum = number(max_boxes, "max_boxes", 65536, 1)
        width = destination.scalar.width
        dst, src, steps = _axes(destination, source)
        while steps and steps[0].dst == steps[0].src == width:
            width *= steps.pop(0).count
        row, plane = (_SINGLE, _SINGLE) if flag(linear_only, "linear_only") else _choose(width, steps)
        outer = tuple(axis for axis in reversed(steps) if axis is not row and axis is not plane)
        boxes = prod(axis.count for axis in outer)
        if boxes > maximum:
            raise ValueError("tensor copy exceeds box limit")
        if boxes * row.count * plane.count * width != destination.nbytes:
            raise RuntimeError("inconsistent tensor box decomposition")
        object.__setattr__(self, "destination", destination)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "width", width)
        object.__setattr__(self, "boxes", boxes)
        object.__setattr__(self, "rows", row.count)
        object.__setattr__(self, "planes", plane.count)
        object.__setattr__(self, "_dst", dst)
        object.__setattr__(self, "_src", src)
        object.__setattr__(self, "_outer", outer)
        object.__setattr__(self, "_row", row)
        object.__setattr__(self, "_plane", plane)

    @property
    def linear(self):
        """Whether one memmove spans the entire transfer, including through aliases."""
        return self.boxes == self.rows == self.planes == 1

    @property
    def runs(self):
        """Number of row copies before native page and byte splitting."""
        return self.boxes * self.rows * self.planes

    def box(self, index):
        """Retrieve one box in lexicographic order of the remaining dimensions."""
        cursor = number(index, "box", self.boxes - 1)
        dst = self._dst
        src = self._src
        for axis in reversed(self._outer):
            cursor, position = divmod(cursor, axis.count)
            dst += position * axis.dst
            src += position * axis.src
        return Box(dst, src, self.width, self.rows, self.planes,
                   self._row.dst, self._row.src, self._plane.dst, self._plane.src)

    def __iter__(self):
        for i in range(self.boxes):
            yield self.box(i)
