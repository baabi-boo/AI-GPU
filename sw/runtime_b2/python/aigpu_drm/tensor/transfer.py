# SPDX-License-Identifier: Apache-2.0
"""Guarded host transfers over a set of byte runs without modifying gaps."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .._base import MAX_SIZE, DriverError, flag, number
from .scalar import checked_array
from .spans import IO_BYTES, Footprint


@dataclass(frozen=True, slots=True)
class Write:
    """Versions and bytes confirmed by all inline upload transactions."""

    before: int
    after: int
    bytes: int
    calls: int

    @property
    def transactions(self):
        return self.after - self.before


class TransferError(DriverError):
    """A failure with the confirmed transfer prefix and unsatisfied storage offset.

    completed counts distinct bytes in physical address order. Offset is
    relative to this tensor's storage region. The underlying progress, if
    present, belongs to the one native call that stopped.
    """

    def __init__(self, cause, *, version, completed, offset):
        partial = cause.progress.completed if cause.progress else 0
        self.version = version
        self.completed = completed + partial
        self.offset = offset + partial
        super().__init__(cause.operation, cause.status, cause.detail, cause.progress)


def _dtype(layout, bits):
    return layout.scalar.bits if flag(bits, "bits") else layout.dtype


def _staging(layout, dtype):
    first, end = layout.bounds
    raw = bytearray(end - first)
    array = np.ndarray(layout.shape, dtype=dtype, buffer=raw, strides=layout.strides,
                       offset=layout.offset - first)
    return first, raw, array


def check_shape(value, layout, *, bits=False, writable=False):
    array = checked_array(value, writable=writable)
    dtype = _dtype(layout, bits)
    if array.shape != layout.shape:
        raise ValueError(f"expected shape {layout.shape}, got {array.shape}")
    if array.dtype != dtype:
        raise TypeError(f"expected dtype {dtype}, got {array.dtype}")
    return array


def _unpack(footprint, fetch, bits):
    """Build a dense independent result, requesting each physical byte only once."""
    layout = footprint.layout
    first, raw, staged = _staging(layout, _dtype(layout, bits))
    done = 0
    for piece in footprint.segments:
        data = fetch(piece, done)
        if len(data) != piece.length:
            raise RuntimeError("short tensor read")
        raw[piece.start-first:piece.end-first] = data
        done += piece.length
    return staged.copy(order="C")


def frozen_array(image, key, layout, bits, limits):
    return _unpack(Footprint(layout, limits), lambda p, _: image.read(key, p.start, p.length), bits)


def read(storage, layout, *, faulting, expected, bits, limits):
    occupied = Footprint(layout, limits)
    version = number(expected, "expected") or storage.info.version

    def fetch(piece, done):
        with storage.slice(piece.start, piece.length) as view:
            try:
                operation = view.read if faulting else view.inspect
                return operation(expected=version)
            except DriverError as error:
                raise TransferError(error, version=version, completed=done, offset=piece.start) from error

    return _unpack(occupied, fetch, bits)


def write(storage, layout, value, *, expected, bits, limits):
    occupied = Footprint(layout, limits)
    if not occupied.unique:
        raise ValueError("cannot upload to intersecting tensor elements")
    source = check_shape(value, layout, bits=bits)
    first, raw, staged = _staging(layout, source.dtype)
    np.copyto(staged, source, casting="no")

    # Snapshot the caller's complete source before starting the first I/O.
    info = storage.info
    version = number(expected, "expected") or info.version
    spans = tuple(occupied.writes(info.offset))
    total = sum((p.length + IO_BYTES - 1) // IO_BYTES for p in spans)
    if version + total > MAX_SIZE:
        raise OverflowError("tensor upload would exhaust storage versions")
    current = version
    done = 0
    with memoryview(raw) as data:
        for piece in spans:
            with storage.slice(piece.start, piece.length) as target:
                try:
                    target.write(data[piece.start-first:piece.end-first], expected=current)
                except DriverError as error:
                    raise TransferError(error, version=version, completed=done, offset=piece.start) from error
            current += (piece.length + IO_BYTES - 1) // IO_BYTES
            done += piece.length
    return Write(version, current, done, len(spans))
