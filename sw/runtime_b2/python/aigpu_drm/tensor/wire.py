# SPDX-License-Identifier: Apache-2.0
"""Portable typed envelope around exactly one native image or page delta."""

from __future__ import annotations

from enum import IntEnum
import struct
from zlib import crc32

from .._base import checked, number, payload
from ..config import ImageLimits
from .layout import Layout, MAX_RANK
from .scalar import Scalar
from .schema import Schema

MAGIC = b"AGTENSOR"
VERSION = 1
HEADER = struct.Struct("<8sBBHIII")
FIELD = struct.Struct("<BBBBQ")
AXIS = struct.Struct("<Iq")
TRAILER = struct.Struct("<I")
MAX_FIELD = FIELD.size + 63 + MAX_RANK * AXIS.size
# Type identifiers are part of the external format, independent of enum order.
_TYPES = {
    1: Scalar.BOOL,
    2: Scalar.I8,
    3: Scalar.I16,
    4: Scalar.I32,
    5: Scalar.I64,
    6: Scalar.U8,
    7: Scalar.U16,
    8: Scalar.U32,
    9: Scalar.U64,
    10: Scalar.F16,
    11: Scalar.F32,
    12: Scalar.F64,
    13: Scalar.C64,
    14: Scalar.C128,
    15: Scalar.BF16,
    16: Scalar.E4M3FN,
    17: Scalar.E5M2,
}
_TAGS = {value: key for key, value in _TYPES.items()}


class Kind(IntEnum):
    IMAGE = 1
    DELTA = 2


def maximum_size(limits):
    settings = checked(limits, ImageLimits)._record()
    cap = ImageLimits()
    count = min(settings.bindings, cap.bindings)
    archive = min(settings.encoded_bytes, cap.encoded_bytes)
    return HEADER.size + MAX_FIELD * count + archive + TRAILER.size


def _fields(schema):
    result = bytearray()
    for name, layout in schema.items():
        name_bytes = name.encode("ascii")
        result.extend(FIELD.pack(len(name_bytes), _TAGS[layout.scalar], layout.rank, 0, layout.offset))
        result.extend(name_bytes)
        for extent, stride in zip(layout.shape, layout.strides):
            result.extend(AXIS.pack(extent, stride))
    return result


def encode(kind, schema, content):
    """Both native content and outer metadata have independent checksums."""
    checked(kind, Kind)
    checked(schema, Schema)
    checked(content, bytes)
    table = _fields(schema)
    header = HEADER.pack(MAGIC, VERSION, kind, len(schema), len(table), len(content), 0)
    checksum = crc32(content, crc32(table, crc32(header)))
    return b"".join((header, table, content, TRAILER.pack(checksum)))


def _schema(table, count):
    pos = 0
    previous = ""
    layouts = {}
    for _ in range(count):
        if len(table) - pos < FIELD.size:
            raise ValueError("truncated tensor field")
        length, tag, rank, reserved, base = FIELD.unpack_from(table, pos)
        pos += FIELD.size
        if not 1 <= length <= 63 or rank > MAX_RANK or reserved or tag not in _TYPES:
            raise ValueError("invalid tensor field header")
        if length + rank * AXIS.size > len(table) - pos:
            raise ValueError("truncated tensor name or axis")
        name = table[pos:pos+length].tobytes().decode("ascii")
        if name <= previous:
            raise ValueError("tensor fields must be unique and strictly ordered")
        previous = name
        pos += length
        shape = []
        steps = []
        for _ in range(rank):
            extent, stride = AXIS.unpack_from(table, pos)
            shape.append(extent)
            steps.append(stride)
            pos += AXIS.size
        layouts[name] = Layout(shape, _TYPES[tag], strides=steps, offset=base)
    if pos != len(table):
        raise ValueError("trailing tensor metadata")
    return Schema(layouts)


def decode(kind, source, limits):
    """Reject malformed lengths and counts before parsing any variable fields."""
    checked(kind, Kind)
    if limits is None:
        limits = ImageLimits()
    data = payload(source, maximum=maximum_size(limits))
    if len(data) < HEADER.size + TRAILER.size:
        raise ValueError("truncated tensor archive")
    magic, version, tag, count, size, length, reserved = HEADER.unpack_from(data)
    if magic != MAGIC or version != VERSION or tag != kind or reserved:
        raise ValueError("unknown tensor archive header")
    ceiling = ImageLimits()
    policy = limits._record()
    number(count, "tensor count", min(policy.bindings, ceiling.bindings), 1)
    number(size, "tensor metadata", count * MAX_FIELD, count * (FIELD.size + 1))
    number(length, "native image length", min(policy.encoded_bytes, ceiling.encoded_bytes), 1)
    start = HEADER.size + size
    end = start + length
    if end + TRAILER.size != len(data):
        raise ValueError("tensor archive length mismatch")
    with memoryview(data) as raw:
        if TRAILER.unpack_from(raw, end)[0] != crc32(raw[:end]):
            raise ValueError("invalid tensor archive checksum")
        schema = _schema(raw[HEADER.size:start], count)
    return schema, data[start:end]
