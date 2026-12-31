# SPDX-License-Identifier: Apache-2.0
"""Bounded byte windows shared by executable and debug-section readers."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import struct
import zlib


class DebugError(ValueError):
    """A malformed capture, an unsupported encoding, or an invalid query."""


def require(condition, message):
    if not condition:
        raise DebugError(message)


def read_bytes(path, limit=512 << 20):
    try:
        source = Path(path)
        require(source.is_file(), f"{source} must be a regular file")
        with source.open("rb") as handle:
            data = handle.read(limit + 1)
        require(len(data) <= limit, f"{source} exceeds {limit} bytes")
        return data
    except OSError as exc:
        raise DebugError(f"cannot read {path}: {exc}") from exc


def inflate(payload, expected, limit):
    require(0 <= expected <= limit, "compressed section exceeds expansion budget")
    decoder = zlib.decompressobj()
    try:
        data = decoder.decompress(payload, expected + 1)
    except zlib.error as exc:
        raise DebugError(f"invalid compressed section: {exc}") from exc
    require(decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail,
            "compressed section truncated, oversized or has trailing bytes")
    require(len(data) == expected, "compressed section size mismatch")
    return data


class Cursor:
    """A non-owning reader with a local end, absolute offsets and a byte order."""

    __slots__ = "buffer", "begin", "end", "pos", "order", "label"

    def __init__(self, buffer, order="<", start=0, size=None, label="data"):
        self.buffer = memoryview(buffer).cast("B")
        self.begin = self.pos = start
        self.end = len(self.buffer) if size is None else start + size
        self.label = label
        require(order in ("<", ">"), "unsupported byte order")
        require(0 <= start <= self.end <= len(self.buffer), f"{label} lies outside file")
        self.order = order

    @property
    def remaining(self):
        return self.end - self.pos

    def error(self, message):
        return DebugError(f"{self.label}+0x{self.pos - self.begin:x}: {message}")

    def seek(self, offset):
        if not self.begin <= offset <= self.end:
            raise self.error("invalid seek")
        self.pos = offset

    def advance(self, size):
        if size < 0 or size > self.remaining:
            raise self.error(f"need {size} bytes, only {self.remaining} available")
        start = self.pos
        self.pos += size
        return start

    def take(self, size):
        start = self.advance(size)
        return self.buffer[start:self.pos]

    def child(self, size, label=None):
        start = self.advance(size)
        return Cursor(self.buffer, self.order, start, size, label or self.label)

    def unpack(self, format):
        parser = struct.Struct(self.order + format)
        return parser.unpack_from(self.buffer, self.advance(parser.size))

    def uint(self, size):
        if size == 1:
            return self.buffer[self.advance(1)]
        if size not in (2, 3, 4, 8, 16):
            raise self.error(f"invalid integer width {size}")
        return int.from_bytes(self.take(size), "little" if self.order == "<" else "big")

    def u8(self):
        return self.uint(1)

    def u16(self):
        return self.uint(2)

    def u32(self):
        return self.uint(4)

    def u64(self):
        return self.uint(8)

    def uleb(self):
        result = 0
        for shift in range(0, 70, 7):
            byte = self.u8()
            result |= (byte & 127) << shift
            if byte < 128:
                if result >= 1 << 64:
                    raise self.error("ULEB128 overflows 64 bits")
                return result
        raise self.error("unterminated ULEB128")

    def sleb(self):
        result = 0
        for shift in range(0, 70, 7):
            byte = self.u8()
            result |= (byte & 127) << shift
            if byte < 128:
                if byte & 64:
                    result -= 1 << (shift + 7)
                if not -(1 << 63) <= result < 1 << 63:
                    raise self.error("SLEB128 overflows 64 bits")
                return result
        raise self.error("unterminated SLEB128")

    def string(self, limit=65536):
        start = self.pos
        last = min(self.end, start + limit + 1)
        while self.pos < last:
            if self.u8() == 0:
                return bytes(self.buffer[start:self.pos - 1]).decode("utf-8", "replace")
        raise self.error("unterminated or overlong string")

    def initial_length(self):
        size = self.u32()
        if size == 0xffffffff:
            return self.u64(), 8
        if size >= 0xfffffff0:
            raise self.error("reserved DWARF length")
        return size, 4

    @contextmanager
    def at(self, pos):
        saved = self.pos
        self.seek(pos)
        try:
            yield self
        finally:
            self.pos = saved

    def string_at(self, offset):
        with self.at(self.begin + offset):
            return self.string()
