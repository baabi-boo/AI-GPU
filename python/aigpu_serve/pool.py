# SPDX-License-Identifier: Apache-2.0
"""Paged KV storage with generation-checked handles and reference counts."""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass

import numpy as np

from .errors import ResourceLimit, array, check, integer, readonly, state
from .geometry import MAX_PAGES, Geometry, decode_bf16, encode_bf16, encode_symmetric


@dataclass(frozen=True, slots=True, order=True)
class Page:
    slot: int
    generation: int


@dataclass(frozen=True, slots=True)
class Contents:
    geometry: Geometry
    keys: np.ndarray
    values: np.ndarray
    key_scales: np.ndarray | None = None
    value_scales: np.ndarray | None = None

    @property
    def size(self):
        parts = (self.keys, self.values, self.key_scales, self.value_scales)
        return sum(item.nbytes for item in parts if item is not None)

    def validate(self, geometry):
        check(self.geometry == geometry, "snapshot geometry mismatch")
        for is_value, data, scale in ((False, self.keys, self.key_scales),
                                      (True, self.values, self.value_scales)):
            shape = geometry.storage_shape(1, value=is_value)[1:]
            array(data, shape, "page", exact_dtype=geometry.storage_type)
            if geometry.dtype == "i8":
                array(scale, (*shape[:-1], 1), "scale", exact_dtype="<f4")
                check(np.all(scale > 0), "invalid scale")
                check(not np.any(data == -128), "asymmetric int8 code")
                peak = np.max(np.abs(data), axis=-1, keepdims=True)
                check(np.all(peak * scale.astype(np.float64) <= np.finfo(np.float32).max),
                      "int8 checkpoint overflow")
            else:
                check(scale is None, "unexpected scale metadata")
            if geometry.dtype == "bf16":
                check(np.isfinite(decode_bf16(data)).all(), "invalid bfloat16 snapshot")


@dataclass(frozen=True, slots=True)
class PoolStats:
    total: int
    free: int
    high_water: int
    allocated: int
    released: int
    shared: int
    references: int
    copied_pages: int
    bytes_read: int
    bytes_written: int
    resident_bytes: int


class VectorStore:
    """One key or value arena. Only the touched tile is widened on a read."""

    def __init__(self, geometry, pages, *, value):
        self.geometry = geometry
        self.value = value
        shape = geometry.storage_shape(pages, value=value)
        self.words = np.zeros(shape, dtype=geometry.storage_type)
        self.scales = np.ones((*shape[:-1], 1), dtype="<f4") if geometry.dtype == "i8" else None

    @property
    def storage_bytes(self):
        return self.words.nbytes + (self.scales.nbytes if self.scales is not None else 0)

    def clear(self, slot):
        self.words[slot].fill(0)
        if self.scales is not None:
            self.scales[slot].fill(1)

    def encode(self, values):
        shape = self.geometry.vector_shape(len(values), value=self.value)
        array(values, shape, "values" if self.value else "keys")
        if self.geometry.dtype == "bf16":
            return encode_bf16(values), None
        if self.geometry.dtype == "i8":
            return encode_symmetric(values)
        with np.errstate(over="ignore"):
            result = values.astype(self.geometry.storage_type, copy=False)
        check(np.isfinite(result).all(), f"{self.geometry.dtype} cache overflow")
        return result, None

    def write(self, slot, layer, offset, encoded):
        data, scales = encoded
        stop = offset + len(data)
        target = slot, layer, slice(offset, stop)
        self.words[target] = data
        if scales is not None:
            self.scales[target] = scales
        return data.nbytes + (0 if scales is None else scales.nbytes)

    def read(self, slot, layer, lo, hi):
        index = slot, layer, slice(lo, hi)
        data = self.words[index]
        if self.geometry.dtype == "bf16":
            return readonly(decode_bf16(data))
        if self.scales is not None:
            return readonly(data.astype(np.float32) * self.scales[index])
        return readonly(data.astype(np.float32, copy=False))

    def copy(self, source, target, count):
        self.words[target, :, :count] = self.words[source, :, :count]
        if self.scales is not None:
            self.scales[target, :, :count] = self.scales[source, :, :count]

    def snapshot(self, slot, count):
        data = self.words[slot].copy()
        data[:, count:].fill(0)
        scale = None
        if self.scales is not None:
            scale = self.scales[slot].copy()
            scale[:, count:].fill(1)
        return data, scale

    def restore(self, slot, words, scales):
        self.words[slot] = words
        if scales is not None:
            self.scales[slot] = scales


class PagePool:
    """Single scheduler owner. External users retain pages before publishing aliases."""

    def __init__(self, geometry, pages, *, byte_limit=1 << 30, clear_on_release=True):
        check(isinstance(geometry, Geometry), "expected cache geometry")
        self.geometry = geometry
        self.total = integer(pages, "pages", 1, MAX_PAGES)
        self.byte_limit = integer(byte_limit, "byte limit", 1)
        capacity = geometry.resident(self.total)
        check(capacity <= self.byte_limit, f"KV cache needs {capacity} bytes", ResourceLimit)
        self.clear_on_release = clear_on_release
        try:
            self._keys = VectorStore(geometry, self.total, value=False)
            self._values = VectorStore(geometry, self.total, value=True)
        except (MemoryError, ValueError) as exc:
            raise ResourceLimit("KV storage allocation failed") from exc
        self.resident_bytes = self._keys.storage_bytes + self._values.storage_bytes
        state(self.resident_bytes == capacity, "unaccounted page storage")
        self._generation = [0] * self.total
        self._refs = [0] * self.total
        self._free = deque(range(self.total))
        self.high_water = self.allocated = self.released = self.copies = 0
        self.bytes_read = self.bytes_written = 0

    @property
    def available(self):
        return len(self._free)

    def acquire(self, count=1):
        count = integer(count, "reservation count", 0, self.total)
        check(count <= self.available, f"need {count} pages, {self.available} free", ResourceLimit)
        result = []
        for _ in range(count):
            slot = self._free.popleft()
            state(self._refs[slot] == 0, "referenced page on free list")
            self._generation[slot] += 1
            self._refs[slot] = 1
            self.allocated += 1
            result.append(Page(slot, self._generation[slot]))
        self.high_water = max(self.high_water, self.total - self.available)
        return tuple(result)

    def validate(self, page):
        state(isinstance(page, Page) and 0 <= page.slot < self.total, "invalid page handle")
        state(self._generation[page.slot] == page.generation and self._refs[page.slot] > 0,
              "released or stale KV page")
        return page.slot

    def references(self, page):
        return self._refs[self.validate(page)]

    def retain(self, pages):
        pages = tuple(pages)
        for page in pages:
            self.validate(page)
        for page in pages:
            self._refs[page.slot] += 1
        return pages

    def release(self, pages):
        counts = Counter(pages)
        for page, count in counts.items():
            state(self.references(page) >= count, "page reference underflow")
        for page, count in counts.items():
            slot = page.slot
            self._refs[slot] -= count
            if not self._refs[slot]:
                if self.clear_on_release:
                    self._keys.clear(slot)
                    self._values.clear(slot)
                self.released += 1
                self._free.append(slot)

    def _exclusive(self, page):
        state(self.references(page) == 1, "attempt to modify shared KV page")
        return page.slot

    def clone_into(self, source, destination, count):
        source_slot = self.validate(source)
        slot = self._exclusive(destination)
        state(slot != source_slot, "copy source equals destination")
        count = integer(count, "copy length", 1, self.geometry.page_size)
        self._keys.copy(source_slot, slot, count)
        self._values.copy(source_slot, slot, count)
        self.copies += 1
        self.bytes_read += self.geometry.token_bytes * count
        self.bytes_written += self.geometry.token_bytes * count

    def append(self, page, layer, offset, keys, values):
        slot = self._exclusive(page)
        layer = integer(layer, "layer", 0, self.geometry.layers - 1)
        offset = integer(offset, "offset", 0, self.geometry.page_size - 1)
        check(isinstance(keys, np.ndarray) and isinstance(values, np.ndarray)
              and keys.ndim == values.ndim == 3, "expected two rank-three KV arrays")
        check(len(keys) == len(values) and 0 < len(keys) <= self.geometry.page_size - offset,
              "invalid KV write length")
        key_words = self._keys.encode(keys)
        value_words = self._values.encode(values)
        self.bytes_written += self._keys.write(slot, layer, offset, key_words)
        self.bytes_written += self._values.write(slot, layer, offset, value_words)

    def read(self, page, layer, lo, hi):
        slot = self.validate(page)
        layer = integer(layer, "layer", 0, self.geometry.layers - 1)
        lo = integer(lo, "page start", 0, self.geometry.page_size - 1)
        hi = integer(hi, "page end", lo + 1, self.geometry.page_size)
        self.bytes_read += (hi - lo) * self.geometry.token_bytes // self.geometry.layers
        return self._keys.read(slot, layer, lo, hi), self._values.read(slot, layer, lo, hi)

    def snapshot(self, page, count=None):
        slot = self.validate(page)
        n = self.geometry.page_size if count is None else integer(count, "length", 1, self.geometry.page_size)
        keys, ks = self._keys.snapshot(slot, n)
        values, vs = self._values.snapshot(slot, n)
        self.bytes_read += self.geometry.page_bytes
        return Contents(self.geometry, keys, values, ks, vs)

    def restore(self, page, snapshot):
        slot = self._exclusive(page)
        snapshot.validate(self.geometry)
        self._keys.restore(slot, snapshot.keys, snapshot.key_scales)
        self._values.restore(slot, snapshot.values, snapshot.value_scales)
        self.bytes_written += self.geometry.page_bytes

    def stats(self):
        return PoolStats(self.total, self.available, self.high_water, self.allocated, self.released,
                         sum(n > 1 for n in self._refs), sum(self._refs), self.copies,
                         self.bytes_read, self.bytes_written, self.resident_bytes)

    def audit(self, owners=None):
        free = set(self._free)
        state(len(free) == len(self._free), "duplicate free pages")
        state(self.allocated - self.released == self.total - self.available, "page ledger imbalance")
        expected = Counter(owners) if owners is not None else None
        if expected is not None:
            for page in expected:
                self.validate(page)
        for slot, count in enumerate(self._refs):
            state((slot in free) == (count == 0), "page/free list disagreement")
            if expected is not None:
                page = Page(slot, self._generation[slot])
                state(expected[page] == count, f"reference mismatch for page {slot}")
