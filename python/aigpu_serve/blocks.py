# SPDX-License-Identifier: Apache-2.0
"""Coordinate transforms and lifetime-checked views over non-contiguous KV pages."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .errors import ResourceLimit, check, integer, state
from .pool import Page


@dataclass(frozen=True, slots=True)
class Segment:
    page: Page
    position: int
    offset: int
    count: int

    @property
    def end(self):
        return self.position + self.count

    @property
    def stop(self):
        return self.offset + self.count

    def relative_slice(self, start):
        return slice(self.position - start, self.end - start)


def segments(pages, stride, start, stop):
    """Visit exactly the slots intersecting a half-open logical token range."""
    if start == stop:
        return
    index, offset = divmod(start, stride)
    while start < stop:
        count = min(stop - start, stride - offset)
        yield Segment(pages[index], start, offset, count)
        start += count
        index += 1
        offset = 0


@dataclass(frozen=True, slots=True)
class Tile:
    start: int
    keys: np.ndarray
    values: np.ndarray

    @property
    def count(self):
        return len(self.keys)

    @property
    def stop(self):
        return self.start + self.count

    def slice(self, start, stop):
        lo = integer(start, "tile start", self.start, self.stop)
        hi = integer(stop, "tile stop", lo, self.stop)
        span = slice(lo - self.start, hi - self.start)
        return Tile(lo, self.keys[span], self.values[span])


class View:
    """Borrow a committed sequence or a layer completed inside a reservation.

    Returned tiles are read-only for as long as the owner remains live.
    Call materialize to detach a snapshot from scheduler mutations.
    """

    def __init__(self, pool, pages, length, validate):
        self.pool = pool
        self.geometry = pool.geometry
        self._pages = tuple(pages)
        self.length = length
        self._validate = validate
        state(len(self._pages) == self.geometry.pages_for(length), "incomplete page table")

    def _range(self, start, stop):
        lo = integer(start, "start", 0, self.length)
        hi = self.length if stop is None else integer(stop, "stop", lo, self.length)
        return lo, hi

    def table(self, layer):
        layer = integer(layer, "layer", 0, self.geometry.layers - 1)
        self._validate(layer)
        return self._pages

    def tiles(self, layer, *, start=0, stop=None):
        lo, hi = self._range(start, stop)
        table = self.table(layer)
        for piece in segments(table, self.geometry.page_size, lo, hi):
            self._validate(layer)
            keys, values = self.pool.read(piece.page, layer, piece.offset, piece.stop)
            yield Tile(piece.position, keys, values)

    def materialize(self, layer, *, start=0, stop=None, byte_limit=1 << 28):
        lo, hi = self._range(start, stop)
        n = hi - lo
        size = n * 4 * self.geometry.heads * (self.geometry.key_width + self.geometry.value_width)
        check(size <= integer(byte_limit, "dense byte limit"), "dense KV slice too large", ResourceLimit)
        self.table(layer)
        keys = np.empty(self.geometry.vector_shape(n), dtype=np.float32)
        values = np.empty(self.geometry.vector_shape(n, value=True), dtype=np.float32)
        for tile in self.tiles(layer, start=lo, stop=hi):
            region = slice(tile.start - lo, tile.stop - lo)
            keys[region] = tile.keys
            values[region] = tile.values
        return Tile(lo, keys, values)

    def gather(self, layer, positions, *, byte_limit=1 << 28):
        """Gather arbitrary slots in caller order, grouping adjacent reads per page."""
        self.table(layer)
        width = self.geometry.heads * (self.geometry.key_width + self.geometry.value_width)
        limit = integer(byte_limit, "gather limit") // (4 * width)
        requests = {}
        count = 0
        for position in positions:
            check(count < limit, "KV gather too large", ResourceLimit)
            pos = integer(position, "position", 0, self.length - 1)
            requests.setdefault(pos, []).append(count)
            count += 1
        keys = np.empty(self.geometry.vector_shape(count), dtype=np.float32)
        values = np.empty(self.geometry.vector_shape(count, value=True), dtype=np.float32)
        order = sorted(requests)
        start = 0
        while start < len(order):
            end = start + 1
            while end < len(order) and order[end] == order[end - 1] + 1:
                end += 1
            for tile in self.tiles(layer, start=order[start], stop=order[end - 1] + 1):
                for offset in range(tile.count):
                    indices = requests[tile.start + offset]
                    keys[indices] = tile.keys[offset]
                    values[indices] = tile.values[offset]
            start = end
        return keys, values
