# SPDX-License-Identifier: Apache-2.0
"""Bounded, checksummed catalog for local typed checkpoint retention."""

from __future__ import annotations

from dataclasses import dataclass
import struct
from zlib import crc32

from .._base import MAX_SIZE, checked, number
from ..config import ImageLimits
from ..images import _name
from ..tensor import wire


class Corrupt(ValueError):
    """An on-disk catalog, record or dependency chain failed validation."""


class Conflict(RuntimeError):
    """A requested publication condition was no longer true at the lock boundary."""


class Full(RuntimeError):
    """Even the full image of the newest revision cannot fit the configured quota."""


class CommitUncertain(OSError):
    """The catalog rename succeeded, but a subsequent directory sync failed.

    Reopen the store and inspect the catalog before taking any further
    action. Retrying blindly could publish the same state twice.
    """

    def __init__(self, catalog, error):
        self.catalog = catalog
        super().__init__(error.errno, f"generation {catalog.generation} visible but durability uncertain")


@dataclass(frozen=True, slots=True)
class Policy:
    """Limits on visible history. Transient publication and orphan bytes are extra."""

    bytes: int = 512 << 20
    entries: int = 32
    max_deltas: int = 7

    def __post_init__(self):
        object.__setattr__(self, "bytes", number(self.bytes, "retention bytes", 1 << 40, 1))
        object.__setattr__(self, "entries", number(self.entries, "retention entries", 1024, 1))
        object.__setattr__(self, "max_deltas", number(self.max_deltas, "maximum dependency depth", 1023))


def _label(name):
    if type(name) is not str:
        raise TypeError("expected a plain string label")
    return _name(name) if name else b""


@dataclass(frozen=True, slots=True)
class Entry:
    """Metadata for one immutable stored record."""

    number: int
    generation: int
    dependency: int
    depth: int
    bytes: int
    expanded: int
    checksum: int
    state: int
    timestamp_ns: int
    label: str = ""

    @property
    def filename(self):
        return f"r{self.number:016x}-g{self.generation:016x}.agt"

    @property
    def incremental(self):
        return self.dependency != 0


@dataclass(frozen=True, slots=True)
class Catalog:
    """An immutable observation of one publication, possibly superseded on disk."""

    generation: int
    policy: Policy
    entries: tuple[Entry, ...]

    @property
    def latest(self):
        return self.entries[-1].number if self.entries else 0

    @property
    def earliest(self):
        return self.entries[0].number if self.entries else 0

    @property
    def retained_bytes(self):
        return sum(record.bytes for record in self.entries)

    @property
    def full_bytes(self):
        return sum(record.expanded for record in self.entries)

    def lookup(self, revision=0):
        """Find an exact revision, latest (0) or a retained named label."""
        if not self.entries:
            raise KeyError("the store is empty")
        if isinstance(revision, str):
            if not _label(revision):
                raise ValueError("an empty label cannot select a revision")
            for entry in self.entries:
                if entry.label == revision:
                    return entry
            raise KeyError(revision)
        selected = number(revision, "revision") or self.latest
        if selected < self.earliest or selected > self.latest:
            raise KeyError(revision)
        return self.entries[selected - self.earliest]

    def chain(self, revision=0):
        """The complete dependency chain, oldest first, beginning at a full image."""
        entry = self.lookup(revision)
        last = entry.number - self.earliest
        return self.entries[last-entry.depth:last+1]

    def next_generation(self):
        if self.generation == MAX_SIZE:
            raise OverflowError("store generation exhausted")
        return self.generation + 1

    def guard(self, *, expected=None, generation=None):
        """Check publication and metadata changes under the same directory lock."""
        if expected is not None and number(expected, "expected") != self.latest:
            raise Conflict(f"expected revision {expected}, observed {self.latest}")
        if generation is not None and number(generation, "generation") != self.generation:
            raise Conflict(f"expected generation {generation}, observed {self.generation}")

    def validate(self):
        checked(self.policy, Policy)
        number(self.generation, "generation")
        if len(self.entries) > self.policy.entries or self.retained_bytes > self.policy.bytes:
            raise ValueError("catalog exceeds retention policy")
        if (not self.entries) != (self.generation == 0):
            raise ValueError("empty catalog must be generation zero")
        seen = set()
        previous = None
        limit = wire.maximum_size(ImageLimits())
        for item in self.entries:
            checked(item, Entry)
            number(item.number, "record number", self.generation, 1)
            number(item.generation, "record generation", self.generation, item.number)
            number(item.depth, "dependency depth", self.policy.max_deltas)
            number(item.bytes, "record bytes", limit, wire.HEADER.size + wire.TRAILER.size + 1)
            number(item.expanded, "expanded bytes", limit, item.bytes)
            number(item.state, "native checksum", 0xffffffff)
            number(item.checksum, "envelope checksum", 0xffffffff)
            number(item.timestamp_ns, "timestamp")
            _label(item.label)
            if item.label:
                if item.label in seen:
                    raise ValueError("duplicate retained label")
                seen.add(item.label)
            if previous and item.number != previous.number + 1:
                raise ValueError("catalog revisions are not consecutive")
            if item.incremental:
                if (previous is None or item.dependency != previous.number
                        or item.depth != previous.depth + 1 or item.expanded == item.bytes):
                    raise ValueError("invalid delta dependency")
            elif item.depth or item.expanded != item.bytes:
                raise ValueError("invalid full checkpoint entry")
            previous = item


_MAGIC = b"AGTCAT01"
_HEADER = struct.Struct("<8sQQHHI")
_RECORD = struct.Struct("<QQQQQQIIHH64s")
_CRC = struct.Struct("<I")
MAX_CATALOG = _HEADER.size + 1024 * _RECORD.size + _CRC.size


def encode(catalog):
    """Encode a canonical catalog. Every unused label byte must be zero."""
    checked(catalog, Catalog).validate()
    policy = catalog.policy
    result = bytearray(_HEADER.pack(_MAGIC, catalog.generation, policy.bytes, policy.entries,
                                    policy.max_deltas, len(catalog.entries)))
    for item in catalog.entries:
        result.extend(_RECORD.pack(item.number, item.generation, item.dependency, item.bytes,
                                    item.expanded, item.timestamp_ns, item.checksum, item.state,
                                    item.depth, 0, _label(item.label)))
    result.extend(_CRC.pack(crc32(result)))
    return bytes(result)


def decode(data):
    """Check file bounds, CRC, reserved fields, names and dependency topology."""
    if not _HEADER.size + _CRC.size <= len(data) <= MAX_CATALOG:
        raise Corrupt("invalid catalog size")
    magic, generation, quota, entries, depth, count = _HEADER.unpack_from(data)
    if magic != _MAGIC or count > 1024:
        raise Corrupt("unknown catalog header")
    end = _HEADER.size + _RECORD.size * count
    if end + _CRC.size != len(data):
        raise Corrupt("catalog count and length disagree")
    if _CRC.unpack_from(data, end)[0] != crc32(data[:end]):
        raise Corrupt("catalog checksum mismatch")
    try:
        policy = Policy(quota, entries, depth)
        result = []
        cursor = _HEADER.size
        for _ in range(count):
            row = _RECORD.unpack_from(data, cursor)
            cursor += _RECORD.size
            index, serial, base, length, expanded, stamp, checksum, state, levels, reserved, raw = row
            text, terminator, padding = raw.partition(b"\0")
            if reserved or not terminator or any(padding):
                raise ValueError("noncanonical catalog fields")
            result.append(Entry(index, serial, base, levels, length, expanded, checksum, state,
                                stamp, text.decode("ascii")))
        catalog = Catalog(generation, policy, tuple(result))
        catalog.validate()
        return catalog
    except (ValueError, TypeError, OverflowError) as error:
        raise Corrupt(f"invalid catalog layout: {error}") from error
