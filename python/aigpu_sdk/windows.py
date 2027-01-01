# SPDX-License-Identifier: Apache-2.0
"""Rank-independent, byte-preserving IO for rectangular tensor subdomains.

A Window describes logical indices in a C-order tensor. The run count is
analytical, including partially selected innermost dimensions. This allows
planning large disk-backed transformations before opening a scratch file.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import prod
from typing import BinaryIO, Iterator

from .safetensors_io import DTYPE_SIZES
from .weights import CheckpointError, WeightStore, _readable


_MAX_OFFSET = (1 << 63) - 1
_MAX_RANK = 64


def _index(value, name, lower=0):
    if type(value) is not int or not lower <= value <= _MAX_OFFSET:
        raise CheckpointError(f"invalid {name}, expected integer in [{lower},{_MAX_OFFSET}]")
    return value


def _axes(values, role):
    if type(values) not in (tuple, list) or len(values) > _MAX_RANK:
        raise CheckpointError(f"expected up to {_MAX_RANK} axes in {role}")
    return tuple(_index(item, role) for item in values)


@dataclass(frozen=True, slots=True)
class Window:
    """Three equal-length vectors, with half-open intervals [start,stop).

    Empty dimensions are allowed. Empty vectors describe the one possible
    selection from a scalar. Byte displacements are relative to the origin
    of the containing tensor, never to the first selected value.
    """

    shape: tuple[int, ...]
    start: tuple[int, ...]
    stop: tuple[int, ...]

    def __post_init__(self):
        for name in ("shape", "start", "stop"):
            object.__setattr__(self, name, _axes(getattr(self, name), name))
        if not len(self.start) == len(self.stop) == len(self.shape):
            raise CheckpointError("window coordinates do not match the tensor rank")
        for axis, (size, first, end) in enumerate(zip(self.shape, self.start, self.stop)):
            if first > end or end > size:
                raise CheckpointError(f"interval [{first},{end}) exceeds axis {axis} of size {size}")
        _index(prod(self.shape), "tensor element count")

    @classmethod
    def full(cls, shape):
        sizes = _axes(shape, "shape")
        return cls(sizes, (0,)*len(sizes), sizes)

    @property
    def extents(self):
        return tuple(b-a for a, b in zip(self.start, self.stop))

    @property
    def elements(self):
        return prod(self.extents)

    @property
    def _prefix(self):
        # Starting at the last partial dimension, the slice forms a
        # single run for each tuple of coordinates in earlier dimensions.
        for i in reversed(range(len(self.shape))):
            if self.start[i] or self.stop[i] < self.shape[i]:
                return i
        return 0

    @property
    def runs(self):
        if not self.elements:
            return 0
        return prod(self.extents[:self._prefix])

    def _validate(self, itemsize, offset, max_runs):
        _index(itemsize, "itemsize", 1)
        _index(offset, "tensor byte offset")
        _index(offset+prod(self.shape)*itemsize, "tensor end")
        if self.runs > _index(max_runs, "max_runs"):
            raise CheckpointError(f"selection needs {self.runs} independent runs, exceeds max_runs")

    def _spans(self, itemsize, offset):
        extents = self.extents
        if 0 in extents:
            return
        prefix = self._prefix
        strides = [0]*prefix
        stride = itemsize
        for i in reversed(range(len(self.shape))):
            if i < prefix:
                strides[i] = stride
            offset += self.start[i]*stride
            stride *= self.shape[i]
        length = prod(extents[prefix:])*itemsize
        # A bounded odometer avoids retaining pools for indices of
        # billion-element dimensions when only a few values are visited.
        current = [0]*prefix
        while True:
            yield offset, length
            for i in reversed(range(prefix)):
                current[i] += 1
                offset += strides[i]
                if current[i] < extents[i]:
                    break
                current[i] = 0
                offset -= extents[i]*strides[i]
            else:
                return

    def spans(self, itemsize, *, offset=0, max_runs=1 << 20) -> Iterator[tuple[int, int]]:
        """Absolute byte offsets and lengths in packed-array order, coalesced."""
        self._validate(itemsize, offset, max_runs)
        return self._spans(itemsize, offset)

    def gather(self, stream: BinaryIO, itemsize, *, offset=0, max_runs=1 << 20,
               max_bytes=256 << 20) -> bytes:
        """Copy the window out of a seekable blocking stream."""
        spans = self.spans(itemsize, offset=offset, max_runs=max_runs)
        size = self.elements*itemsize
        if size > _index(max_bytes, "max_bytes"):
            raise CheckpointError(f"selection of {size} bytes exceeds max_bytes")
        payload = bytearray(size)
        with memoryview(payload) as target:
            cursor = 0
            for address, amount in spans:
                if stream.seek(address) != address:
                    raise CheckpointError("failed to seek to input window")
                if stream.readinto(target[cursor:cursor+amount]) != amount:
                    raise CheckpointError("short tensor window read")
                cursor += amount
        return bytes(payload)

    def scatter(self, stream: BinaryIO, data, itemsize, *, offset=0, max_runs=1 << 20):
        """Overwrite exactly the selection in private, seekable scratch storage.

        Check the entire source length and run budget before writing. A stream
        error may leave a prefix written, so use a disposable file until commit.
        """
        spans = self.spans(itemsize, offset=offset, max_runs=max_runs)
        if type(data) not in (bytes, bytearray) or len(data) != self.elements*itemsize:
            raise CheckpointError("window write requires packed bytes of the exact size")
        with memoryview(data) as source:
            cursor = 0
            for address, amount in spans:
                if stream.seek(address) != address:
                    raise CheckpointError("failed to seek to output window")
                if stream.write(source[cursor:cursor+amount]) != amount:
                    raise CheckpointError("short tensor window write")
                cursor += amount


def read_window(store: WeightStore, name: str, window: Window, *, max_runs=1 << 20) -> bytes:
    """Bounded raw safetensors read with the store's normal identity checks.

    Raw payload bits, including storage NaNs, match WeightStore.raw(). The
    maximum read length applies to the selection alone, not the enclosing
    tensor or its bounding interval.
    """
    if type(window) is not Window or not isinstance(store, WeightStore):
        raise TypeError("expected a WeightStore and a Window")
    store._ensure_open()
    region = store.region(name)
    if region.shape != window.shape:
        raise CheckpointError(f"window source shape does not match {name!r}")
    shard = store._shards[region.shard]
    with _readable(shard.path, shard.identity) as (stream, _):
        return window.gather(stream, DTYPE_SIZES[region.dtype], offset=region.offset,
                             max_runs=max_runs, max_bytes=store._limits.max_read)
