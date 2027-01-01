# SPDX-License-Identifier: Apache-2.0
"""Durable retention rules and small, canonical revision catalogs for sharded checkpoints."""

from __future__ import annotations

from dataclasses import dataclass
import struct
from zlib import crc32

from aigpu_drm.store import Conflict, Corrupt, Full

from .._abi import MAX_RANKS
from .._util import instance, integer
from ..managed.checkpoint import _tag

MAX_U64 = (1 << 64) - 1
MAX_MANIFEST = 32 << 20
MAX_DATA = 4 << 30
MAX_ENTRIES = 1024
KINDS = ("tensor", "dense", "sparse")
_HEADER = struct.Struct("<8s16sQQHH")
_RECORD = struct.Struct("<QQQQQ16s16sIIBB64s")
_TRAILER = struct.Struct("<I")
_MAGIC = b"ACCLIDX1"
MAX_INDEX = _HEADER.size + MAX_ENTRIES * _RECORD.size + _TRAILER.size


@dataclass(frozen=True, slots=True)
class Retention:
    """Combined manifest and data-file bytes. The catalog and unpublished files are extra."""

    entries: int = 16
    bytes: int = 8 << 30

    def __post_init__(self):
        object.__setattr__(self, "entries", integer(self.entries, "revision count", MAX_ENTRIES, 1))
        object.__setattr__(self, "bytes", integer(self.bytes, "retention bytes", 1 << 50, 1))


def _nonce(value):
    if type(value) is not bytes or len(value) != 16:
        raise ValueError("expected a 16-byte checkpoint identifier")
    return value


@dataclass(frozen=True, slots=True)
class Revision:
    """An immutable, independently recoverable set of shard files."""

    number: int
    generation: int
    timestamp_ns: int
    bytes: int
    logical: int
    nonce: bytes
    owners: int
    manifest_bytes: int
    checksum: int
    kind: str
    ranks: int
    label: str

    def __post_init__(self):
        integer(self.number, "revision", MAX_U64, 1)
        integer(self.generation, "generation", MAX_U64, self.number)
        integer(self.timestamp_ns, "timestamp", MAX_U64)
        integer(self.manifest_bytes, "manifest size", MAX_MANIFEST, 1)
        integer(self.checksum, "checksum", 0xffffffff)
        integer(self.ranks, "rank count", MAX_RANKS, 1)
        integer(self.owners, "owner mask", (1 << self.ranks) - 1, 1)
        limit = self.owners.bit_count() * MAX_DATA
        integer(self.logical, "logical size", limit, 1)
        integer(self.bytes, "physical size", 2 * limit + self.manifest_bytes, self.manifest_bytes + 1)
        _nonce(self.nonce)
        _tag(self.label)
        if self.kind not in KINDS:
            raise ValueError("unrecognized checkpoint kind")

    @property
    def manifest(self):
        return f"manifest-{self.nonce.hex()}.ags"

    def parts(self):
        for rank in range(self.ranks):
            if self.owners & (1 << rank):
                yield rank

    def files(self):
        yield self.manifest
        for rank in self.parts():
            yield filename(self.nonce, rank)

    def encode(self):
        return _RECORD.pack(self.number, self.generation, self.timestamp_ns, self.bytes, self.logical,
                            self.nonce, self.owners.to_bytes(16, "little"), self.manifest_bytes,
                            self.checksum, KINDS.index(self.kind), self.ranks, _tag(self.label))


def filename(nonce, rank):
    return f"part-{_nonce(nonce).hex()}-{integer(rank, 'owner', MAX_RANKS - 1):02x}.ags"


def _decode_entry(values):
    number, generation, stamp, stored, logical, nonce, owners, length, checksum, code, size, raw = values
    label, terminator, pad = raw.partition(b"\0")
    if not terminator or any(pad) or code >= len(KINDS):
        raise Corrupt("invalid revision metadata")
    return Revision(number, generation, stamp, stored, logical, nonce, int.from_bytes(owners, "little"),
                    length, checksum, KINDS[code], size, label.decode("ascii"))


@dataclass(frozen=True, slots=True)
class Catalog:
    repository: bytes
    generation: int
    policy: Retention
    entries: tuple[Revision, ...]

    def __post_init__(self):
        _nonce(self.repository)
        integer(self.generation, "generation", MAX_U64)
        instance(self.policy, Retention, "retention")
        if type(self.entries) is not tuple or len(self.entries) > self.policy.entries:
            raise ValueError("revision count exceeds retention")
        prior = None
        unique = set()
        labels = set()
        for record in self.entries:
            instance(record, Revision, "revision")
            if record.generation > self.generation or record.nonce in unique:
                raise ValueError("future or duplicate checkpoint publication")
            if prior and (record.number != prior.number + 1 or record.generation <= prior.generation):
                raise ValueError("revisions must be consecutive and generations strictly increasing")
            if record.label:
                if record.label in labels:
                    raise ValueError("duplicate retained label")
                labels.add(record.label)
            prior = record
            unique.add(record.nonce)
        if self.bytes > self.policy.bytes:
            raise ValueError("committed files exceed byte retention")

    @property
    def bytes(self):
        return sum(item.bytes for item in self.entries)

    @property
    def latest(self):
        return self.entries[-1].number if self.entries else 0

    @property
    def earliest(self):
        return self.entries[0].number if self.entries else 0

    def lookup(self, revision=0):
        if isinstance(revision, str):
            if not _tag(revision):
                raise ValueError("a revision label cannot be empty")
            for item in self.entries:
                if item.label == revision:
                    return item
        else:
            number = integer(revision, "revision", MAX_U64) or self.latest
            if self.entries and self.earliest <= number <= self.latest:
                return self.entries[number - self.earliest]
        raise KeyError(revision)

    def guard(self, generation=None):
        if generation is not None and integer(generation, "generation", MAX_U64) != self.generation:
            raise Conflict(f"expected generation {generation}, observed {self.generation}")

    def check_new(self, expected, label):
        if integer(expected, "expected tip", MAX_U64 - 1) != self.latest:
            raise Conflict(f"expected revision {expected}, observed {self.latest}")
        if _tag(label) and any(label == entry.label for entry in self.entries):
            raise Conflict(f"label {label!r} is already retained")
        self.next_generation()

    def next_generation(self):
        if self.generation == MAX_U64:
            raise OverflowError("checkpoint generation exhausted")
        return self.generation + 1

    def _retain(self, policy, entries):
        """Keep the longest allowed suffix, requiring space for the newest record."""
        remaining = policy.bytes
        count = 0
        for record in reversed(entries):
            if record.bytes > remaining or count == policy.entries:
                break
            remaining -= record.bytes
            count += 1
        if entries and not count:
            raise Full("newest sharded checkpoint exceeds retention bytes")
        start = len(entries) - count
        return Catalog(self.repository, self.next_generation(), policy, entries[start:])

    def resize(self, policy):
        return self._retain(instance(policy, Retention, "retention"), self.entries)

    def append(self, entry):
        instance(entry, Revision, "publication")
        if entry.number != self.latest + 1 or entry.generation != self.next_generation():
            raise ValueError("unexpected publication sequence")
        self.check_new(self.latest, entry.label)
        if any(entry.nonce == item.nonce for item in self.entries):
            raise ValueError("publication nonce collides with a retained revision")
        return self._retain(self.policy, (*self.entries, entry))

    def encode(self):
        body = _HEADER.pack(_MAGIC, self.repository, self.generation, self.policy.bytes,
                            self.policy.entries, len(self.entries))
        body += b"".join(item.encode() for item in self.entries)
        return body + _TRAILER.pack(crc32(body))


def decode(data):
    if not _HEADER.size + _TRAILER.size <= len(data) <= MAX_INDEX:
        raise Corrupt("invalid sharded catalog size")
    tag, uuid, serial, quota, entries, count = _HEADER.unpack_from(data)
    end = _HEADER.size + count * _RECORD.size
    if tag != _MAGIC or end + _TRAILER.size != len(data):
        raise Corrupt("bad sharded catalog header")
    if crc32(data[:end]) != _TRAILER.unpack_from(data, end)[0]:
        raise Corrupt("sharded catalog checksum mismatch")
    try:
        policy = Retention(entries, quota)
        rows = tuple(_decode_entry(row) for row in _RECORD.iter_unpack(data[_HEADER.size:end]))
        return Catalog(uuid, serial, policy, rows)
    except (TypeError, ValueError, OverflowError) as error:
        raise Corrupt(f"invalid sharded catalog: {error}") from error
