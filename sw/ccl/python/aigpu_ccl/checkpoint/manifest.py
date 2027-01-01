# SPDX-License-Identifier: Apache-2.0
"""Versioned placement metadata and ownership-bound identities for checkpoint revisions."""

from __future__ import annotations

from dataclasses import dataclass
import struct
from zlib import crc32

from aigpu_drm import ImageLimits
from aigpu_drm.store import Corrupt
from aigpu_drm.tensor import Scalar

from .. import sparse
from .._abi import MAX_DIMENSIONS, MAX_RANKS
from .._util import instance
from ..elastic import history
from ..managed import Field, Placement
from ..managed.protocol import encode
from ..shards import Box, ShardMap
from ..training.state import snapshot_identity
from .catalog import KINDS, MAX_MANIFEST, Revision
from .frames import ABSENT, Encoding, Part

_MAGIC = b"ACCLSET1"
_HEADER = struct.Struct("<8s16sBB")
_LENGTH = struct.Struct("<I")
_LAYOUT = struct.Struct("<4sHH")


class Cursor:
    """Consume exactly the declared fields without letting component lengths overlap."""

    def __init__(self, data):
        self.data = data
        self.offset = 0

    def take(self, length):
        end = self.offset + length
        if end > len(self.data):
            raise Corrupt("truncated checkpoint metadata")
        value = self.data[self.offset:end]
        self.offset = end
        return value

    def byte(self):
        return self.take(1)[0]

    def field(self):
        length, = _LENGTH.unpack(self.take(_LENGTH.size))
        return self.take(length)

    def finish(self):
        if self.offset != len(self.data):
            raise Corrupt("excess checkpoint metadata")


def _field(cursor, size):
    rank = cursor.byte()
    width = cursor.byte()
    if rank > MAX_DIMENSIONS or width > 32:
        raise Corrupt("invalid placement field header")
    dtype = Scalar(cursor.take(width).decode("ascii"))
    extents = struct.Struct(f"<{rank or 1}Q")

    def coordinate():
        return extents.unpack(cursor.take(extents.size))

    shape = coordinate()
    boxes = tuple(Box(coordinate(), coordinate()) for _ in range(size))
    return Field(dtype, ShardMap(shape, boxes), not rank)


def placement(data):
    """Decode only canonical PLM1, including disjointness and full-volume checks."""
    cursor = Cursor(data)
    magic, size, count = _LAYOUT.unpack(cursor.take(_LAYOUT.size))
    if (magic != b"PLM1" or not 1 <= size <= MAX_RANKS
            or not 1 <= count <= ImageLimits().bindings or size * count > 32768):
        raise Corrupt("invalid placement header")
    values = {}
    for _ in range(count):
        key = cursor.take(cursor.byte()).decode("ascii")
        if key in values:
            raise Corrupt("duplicate placement field")
        values[key] = _field(cursor, size)
    cursor.finish()
    result = Placement(values)
    if result.encode() != data:
        raise Corrupt("noncanonical placement encoding")
    return result


@dataclass(frozen=True, slots=True)
class Schema:
    """The fields stored on disk and, for training, their model and update definition."""

    storage: Placement
    kind: str = "tensor"
    model: Placement | None = None
    definition: bytes = b""

    def __post_init__(self):
        instance(self.storage, Placement, "stored placement")
        if self.kind not in KINDS:
            raise ValueError("unknown checkpoint kind")
        if self.kind == "tensor":
            if self.model is not None or self.definition:
                raise ValueError("unexpected optimizer metadata")
        elif self.model is None or not self.definition or self.model.size != self.storage.size:
            raise ValueError("missing or inconsistent optimizer metadata")

    @classmethod
    def optimizer(cls, program):
        plan = history.program(program)
        mode = "sparse" if type(plan) is sparse.Optimizer else "dense"
        return cls(plan.layout.storage, mode, plan.layout.placement, plan.layout.definition)

    @property
    def size(self):
        return self.storage.size

    def fields(self):
        owner = self.model.encode() if self.model is not None else b""
        return self.storage.encode(), owner, self.definition

    def signature(self):
        return encode((self.kind.encode("ascii"), *self.fields()))

    def manifest_bytes(self, encoding):
        """Exact metadata length before any owner creates or encodes its payload."""
        codec = instance(encoding, Encoding, "frame encoding")
        fixed = len(codec.encode()) + sum(len(field) for field in self.fields())
        # Both the owner content digest and the two-half collective
        # optimizer identity are fixed-width SHA-256 values in format v1.
        identity = 0 if self.kind == "tensor" else len(ABSENT.digest)
        data = fixed + identity + self.size * len(ABSENT.encode())
        total = _HEADER.size + (5 + self.size) * _LENGTH.size + data
        if total > MAX_MANIFEST:
            raise ValueError("checkpoint manifest exceeds format limit")
        return total

    def check(self, destination):
        if self.kind != destination.kind:
            raise ValueError(f"expected {destination.kind}, checkpoint contains {self.kind}")
        if self.model is not None:
            if self.definition != destination.definition:
                raise ValueError("different logical optimizer configurations")
            self.model.schema.require_same(destination.model.schema)
        self.storage.schema.require_same(destination.storage.schema)

    def identity(self, parts):
        if self.kind == "tensor":
            return b""
        halves = tuple(tuple(part.digest[start:start + 16] for part in parts) for start in (0, 16))
        return snapshot_identity(self.definition, self.model, halves)


@dataclass(frozen=True, slots=True)
class Manifest:
    """One immutable revision. Unused rank boxes need no file or placeholder payload."""

    nonce: bytes
    schema: Schema
    encoding: Encoding
    parts: tuple[Part, ...]
    identity: bytes

    def __post_init__(self):
        if len(self.parts) != self.schema.size:
            raise ValueError("checkpoint rank count mismatch")
        for rank, part in enumerate(self.parts):
            part.check(self.encoding, self.schema.storage.local(rank).logical_bytes)
        if self.schema.identity(self.parts) != self.identity:
            raise ValueError("optimizer identity differs from owner content")

    @property
    def owners(self):
        return sum(1 << rank for rank, part in enumerate(self.parts) if part.logical)

    @property
    def logical(self):
        return sum(part.logical for part in self.parts)

    @property
    def stored(self):
        return sum(part.stored for part in self.parts)

    def encode(self):
        body = (self.encoding.encode(), *self.schema.fields(), self.identity,
                *(part.encode() for part in self.parts))
        if _HEADER.size + sum(4 + len(field) for field in body) > MAX_MANIFEST:
            raise ValueError("checkpoint manifest exceeds format limit")
        header = _HEADER.pack(_MAGIC, self.nonce, KINDS.index(self.schema.kind), self.schema.size)
        return header + encode(body)

    def revision(self, number, generation, label, timestamp_ns, data):
        return Revision(number, generation, timestamp_ns, self.stored + len(data), self.logical,
                        self.nonce, self.owners, len(data), crc32(data), self.schema.kind,
                        self.schema.size, label)


def decode(data, entry):
    if len(data) != entry.manifest_bytes or crc32(data) != entry.checksum:
        raise Corrupt("checkpoint manifest checksum mismatch")
    cursor = Cursor(data)
    tag, nonce, kind, size = _HEADER.unpack(cursor.take(_HEADER.size))
    if (tag != _MAGIC or nonce != entry.nonce or size != entry.ranks
            or kind != KINDS.index(entry.kind)):
        raise Corrupt("checkpoint manifest and catalog header disagree")
    try:
        encoding = Encoding.decode(cursor.field())
        storage = placement(cursor.field())
        raw = cursor.field()
        model = placement(raw) if raw else None
        schema = Schema(storage, entry.kind, model, cursor.field())
        identity = cursor.field()
        parts = tuple(Part.decode(cursor.field()) for _ in range(size))
        cursor.finish()
        result = Manifest(nonce, schema, encoding, parts, identity)
        if (result.owners != entry.owners or result.stored + len(data) != entry.bytes
                or result.logical != entry.logical):
            raise ValueError("catalog totals disagree with the checkpoint manifest")
        return result
    except (TypeError, ValueError, OverflowError, struct.error) as error:
        raise Corrupt(f"invalid checkpoint manifest: {error}") from error


def load(directory, entry):
    return decode(directory.read(entry.manifest, MAX_MANIFEST, exact=entry.manifest_bytes), entry)
