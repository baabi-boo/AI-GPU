# SPDX-License-Identifier: Apache-2.0
"""Byte-preserving page transport for FP32, FP16, BF16 and symmetric INT8 caches."""

from __future__ import annotations

import math
import zlib

import numpy as np

from ..errors import InvalidRequest, NumericalError, check
from ..pool import Contents
from .format import DEFLATE, PAGE, PLAIN, InvalidArchive, require


def _layout(geometry):
    for value in (False, True):
        shape = geometry.storage_shape(1, value=value)[1:]
        yield shape, geometry.storage_type
    if geometry.dtype == "i8":
        scales = (geometry.layers, geometry.page_size, geometry.heads, 1)
        yield scales, np.dtype("<f4")
        yield scales, np.dtype("<f4")


def _verify(contents, geometry, used):
    try:
        contents.validate(geometry)
    except (InvalidRequest, NumericalError) as exc:
        raise InvalidArchive("invalid KV page data") from exc
    if used == geometry.page_size:
        return
    for part in (contents.keys, contents.values):
        # Numeric equality alone would allow the sign bit of floating
        # point zero to transport stale bits in a supposedly empty slot.
        require(not np.any(part[:, used:].view(np.dtype(f"u{part.itemsize}"))),
                "nonzero padding in unused KV positions")
    if geometry.dtype == "i8":
        for part in (contents.key_scales, contents.value_scales):
            require(np.all(part[:, used:] == 1.), "invalid padding scale")


def _pack(contents, geometry, used):
    check(isinstance(contents, Contents), "expected KV page contents")
    _verify(contents, geometry, used)
    planes = contents.keys, contents.values, contents.key_scales, contents.value_scales
    return b"".join(part.tobytes(order="C") for part in planes if part is not None)


def _unpack(raw, geometry, used):
    offset = 0
    planes = []
    for shape, dtype in _layout(geometry):
        size = math.prod(shape)
        view = np.frombuffer(raw, count=size, dtype=dtype, offset=offset).reshape(shape)
        view.flags.writeable = False
        planes.append(view)
        offset += size * dtype.itemsize
    require(offset == len(raw), "invalid KV plane dimensions")
    page = Contents(geometry, *planes)
    _verify(page, geometry, used)
    return page


def _inflate(data, expected):
    inflater = zlib.decompressobj()
    try:
        raw = inflater.decompress(data, expected + 1)
    except zlib.error as exc:
        raise InvalidArchive("invalid compressed KV data") from exc
    require(len(raw) == expected and inflater.eof and not inflater.unused_data
            and not inflater.unconsumed_tail, "compressed KV data length differs")
    return raw


def write_page(target, manifest, index, page, compression):
    raw = _pack(page, manifest.geometry, manifest.occupied(index))
    require(len(raw) == manifest.geometry.page_bytes, "inconsistent KV page size")
    kind = PLAIN
    data = raw
    if compression:
        packed = zlib.compress(raw, level=compression)
        if len(packed) < len(raw):
            data = packed
            kind = DEFLATE
    target.put(PAGE.pack(index, kind, len(data)))
    target.put(data)
    return int(kind == DEFLATE)


def read_page(source, manifest, index):
    position, kind, size = PAGE.unpack(source.take(PAGE.size))
    require(position == index, "out-of-order KV page")
    length = manifest.geometry.page_bytes
    if kind == PLAIN:
        require(size == length, "invalid KV frame size")
        raw = source.take(size)
    elif kind == DEFLATE:
        require(0 < size < length, "invalid compressed KV frame size")
        raw = _inflate(source.take(size), length)
    else:
        raise InvalidArchive("unsupported KV codec")
    return _unpack(raw, manifest.geometry, manifest.occupied(index)), int(kind == DEFLATE)
