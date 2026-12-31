# SPDX-License-Identifier: Apache-2.0
"""Random-access owner files. Each bounded frame is independently decodable and checked."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
import stat
import struct
import zlib

from aigpu_drm.store import Corrupt
from aigpu_drm.store.directory import _READ, _WRITE

from .._util import integer
from .catalog import MAX_DATA, filename

_HEADER = struct.Struct("<8s16sIQII")
_BLOCK = struct.Struct("<III")
_RECORD = struct.Struct("<QQI32s")
_FORMAT = struct.Struct("<IB")
_MAGIC = b"ACCLPRT1"
_MAX_COUNT = 65536
_EMPTY = hashlib.sha256().digest()


@dataclass(frozen=True, slots=True)
class Encoding:
    """Nonzero level permits zlib if the compressed frame occupies fewer bytes."""

    frame: int = 256 << 10
    level: int = 1

    def __post_init__(self):
        width = integer(self.frame, "frame length", 16 << 20, 4096)
        if width & (width - 1):
            raise ValueError("frame size must be a power of two")
        object.__setattr__(self, "frame", width)
        object.__setattr__(self, "level", integer(self.level, "compression level", 9))

    def count(self, logical):
        extent = integer(logical, "owner bytes", MAX_DATA)
        total = (extent + self.frame - 1) // self.frame
        if total > _MAX_COUNT:
            raise ValueError("too many frames for a single owner, increase the frame size")
        return total

    def overhead(self, logical):
        return _HEADER.size + _BLOCK.size * self.count(logical) if logical else 0

    def encode(self):
        return _FORMAT.pack(self.frame, self.level)

    @classmethod
    def decode(cls, data):
        return cls(*_FORMAT.unpack(data))


@dataclass(frozen=True, slots=True)
class Part:
    """The owner file length, table checksum and logical content identifier."""

    logical: int
    stored: int
    checksum: int
    digest: bytes

    def check(self, encoding, logical):
        if self.logical != logical:
            raise Corrupt("owner file and placement have different logical lengths")
        if not self.logical:
            if self != ABSENT:
                raise Corrupt("unexpected payload for an empty shard")
        else:
            overhead = encoding.overhead(logical)
            payload = self.stored - overhead
            if not encoding.count(logical) <= payload <= logical:
                raise Corrupt("invalid owner file length")
            if not encoding.level and payload != logical:
                raise Corrupt("compressed owner with raw-only encoding")

    def encode(self):
        return _RECORD.pack(self.logical, self.stored, self.checksum, self.digest)

    @classmethod
    def decode(cls, data):
        return cls(*_RECORD.unpack(data))


ABSENT = Part(0, 0, 0, _EMPTY)


@dataclass(frozen=True, slots=True)
class Frame:
    """One independent byte range within an owner file."""

    offset: int
    size: int
    start: int
    logical: int
    stored_crc: int
    raw_crc: int

    @property
    def end(self):
        return self.start + self.logical

    @property
    def compressed(self):
        return self.size < self.logical


def _pwrite(fd, data, offset):
    view = memoryview(data)
    while view:
        count = os.pwrite(fd, view, offset)
        if count == 0:
            raise OSError("short write of owner data")
        view = view[count:]
        offset += count


def _pread(fd, size, offset):
    first = os.pread(fd, size, offset)
    if len(first) == size:
        return first
    output = bytearray(first)
    while len(output) < size:
        part = os.pread(fd, size - len(output), offset + len(output))
        if not part:
            raise Corrupt("short read of owner data")
        output.extend(part)
    return bytes(output)


def _blocks(local, values, width):
    """Yield borrowed memoryviews. Allocate staging only where a frame crosses a field."""
    staging = None
    used = 0
    for name, spec in local.layouts.items():
        matrix = values[name]
        if (matrix.shape != spec.shape or not matrix.flags.c_contiguous
                or matrix.nbytes != spec.nbytes or matrix.dtype != spec.scalar.bits):
            raise ValueError(f"checkpoint field {name} must be a dense bit array")
        source = memoryview(matrix.reshape(-1)).cast("B")
        while source:
            if not used and len(source) >= width:
                yield source[:width]
                source = source[width:]
                continue
            if staging is None:
                staging = bytearray(min(width, local.logical_bytes))
            n = min(width - used, len(source))
            staging[used:used + n] = source[:n]
            source = source[n:]
            used += n
            if used == width:
                yield memoryview(staging)
                used = 0
    if used:
        yield memoryview(staging)[:used]


def _emit(fd, offset, block, level):
    raw_crc = zlib.crc32(block)
    if level:
        small = zlib.compress(block, level)
        if len(small) < len(block):
            _pwrite(fd, small, offset)
            return len(small), zlib.crc32(small), raw_crc
    _pwrite(fd, block, offset)
    return len(block), raw_crc, raw_crc


def write(directory, nonce, local, values, encoding):
    """Stream dense logical bytes in canonical field order with one completion fsync."""
    logical = local.logical_bytes
    count = encoding.count(logical)
    if not count:
        return ABSENT
    index = bytearray(_HEADER.pack(_MAGIC, nonce, local.rank, logical, encoding.frame, count))
    written = encoding.overhead(logical)
    digest = hashlib.sha256()
    fd = os.open(filename(nonce, local.rank), _WRITE, 0o600, dir_fd=directory.fd)
    try:
        position = 0
        for block in _blocks(local, values, encoding.frame):
            if len(block) != min(logical - position, encoding.frame):
                raise ValueError("inconsistent owner frame boundary")
            digest.update(block)
            row = _emit(fd, written, block, encoding.level)
            index.extend(_BLOCK.pack(*row))
            written += row[0]
            position += len(block)
        if position != logical or len(index) != encoding.overhead(logical):
            raise ValueError("incomplete checkpoint owner payload")
        _pwrite(fd, index, 0)
        os.fsync(fd)
    finally:
        os.close(fd)
    return Part(logical, written, zlib.crc32(index), digest.digest())


def _decode(data, length):
    """Limit decoded output even for malformed streams and reject concatenated frames."""
    decoder = zlib.decompressobj()
    try:
        decoded = decoder.decompress(data, length + 1)
    except zlib.error as error:
        raise Corrupt("invalid compressed owner frame") from error
    if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail or len(decoded) != length:
        raise Corrupt("invalid owner frame expansion")
    return decoded


class Reader:
    """Borrow the descriptor of an open, pinned shard. Read a frame only when selected."""

    def __init__(self, fd, part, encoding, nonce, rank):
        self.fd = fd
        self.part = part
        self.encoding = encoding
        self.overhead = encoding.overhead(part.logical)
        table = _pread(fd, self.overhead, 0)
        if zlib.crc32(table) != part.checksum:
            raise Corrupt("owner frame table checksum mismatch")
        total = self.encoding.count(part.logical)
        if _HEADER.unpack_from(table) != (_MAGIC, nonce, rank, part.logical, encoding.frame, total):
            raise Corrupt("owner frame table and manifest disagree")
        self.table = table
        self.count = total

    def frames(self):
        start = 0
        offset = self.overhead
        for row in _BLOCK.iter_unpack(memoryview(self.table)[_HEADER.size:]):
            size, stored, raw = row
            logical = min(self.encoding.frame, self.part.logical - start)
            if not 1 <= size <= logical or size + offset > self.part.stored:
                raise Corrupt("invalid owner frame offset")
            if size == logical and stored != raw:
                raise Corrupt("conflicting raw owner frame checksums")
            if size != logical and not self.encoding.level:
                raise Corrupt("compression disabled for this revision")
            yield Frame(offset, size, start, logical, stored, raw)
            offset += size
            start += logical
        if offset != self.part.stored or start != self.part.logical:
            raise Corrupt("incomplete owner file coverage")

    def read(self, frame):
        value = _pread(self.fd, frame.size, frame.offset)
        if zlib.crc32(value) != frame.stored_crc:
            raise Corrupt("stored frame checksum mismatch")
        if frame.compressed:
            value = _decode(value, frame.logical)
            if zlib.crc32(value) != frame.raw_crc:
                raise Corrupt("decoded frame checksum mismatch")
        return value

    def audit(self):
        """Verify all logical bytes independently of any desired destination shape."""
        compressed = 0
        digest = hashlib.sha256()
        for frame in self.frames():
            compressed += int(frame.compressed)
            digest.update(self.read(frame))
        if digest.digest() != self.part.digest:
            raise Corrupt("owner payload digest mismatch")
        return compressed


@contextmanager
def opened(directory, manifest, rank):
    part = manifest.parts[rank]
    if not part.logical:
        raise ValueError("an empty owner has no data file")
    name = filename(manifest.nonce, rank)
    try:
        fd = os.open(name, _READ, dir_fd=directory.fd)
    except FileNotFoundError as error:
        raise Corrupt(f"missing owner file {name}") from error
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size != part.stored:
            raise Corrupt(f"invalid owner file {name}")
        yield Reader(fd, part, manifest.encoding, manifest.nonce, rank)
        if os.fstat(fd).st_size != part.stored:
            raise Corrupt("owner file size changed during read")
    finally:
        os.close(fd)
