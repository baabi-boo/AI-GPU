# SPDX-License-Identifier: Apache-2.0
"""Canonical, self-delimiting envelopes for a sequence of opaque KV pages."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import struct

import numpy as np

from ..errors import InvalidRequest, ResourceLimit, check, identifier, integer, tokens
from ..geometry import Geometry, MAX_PAGES
from ..protocol import encode_json, read_json


# Frames use unsigned little-endian integers. The version is part of
# the magic. A reader does not try to infer a layout from unknown data.
MAGIC = b"AIGPKV1\n"
HEADER = struct.Struct("<8sII")
PAGE = struct.Struct("<IBI")
DIGEST_BYTES = 32
MAX_METADATA = 8192
PLAIN, DEFLATE = 0, 1


class InvalidArchive(InvalidRequest):
    code = "invalid_kv_archive"


def require(condition, message):
    check(condition, message, InvalidArchive)


@dataclass(frozen=True, slots=True)
class TransferLimits:
    """Admission limits independent of the number of free pages in an arena."""

    max_tokens: int = 1 << 20
    max_pages: int = 1 << 16
    page_bytes: int = 1 << 26
    cache_bytes: int = 1 << 30
    wire_bytes: int = (1 << 30) + (1 << 24)

    def __post_init__(self):
        for field, high in (
            ("max_tokens", 1 << 28), ("max_pages", MAX_PAGES), ("page_bytes", (1 << 31) - 1),
            ("cache_bytes", 1 << 46), ("wire_bytes", 1 << 47),
        ):
            object.__setattr__(self, field, integer(getattr(self, field), field, 1, high))

    def envelope(self, token_count, metadata_size):
        check(token_count <= self.max_tokens, "too many KV tokens", ResourceLimit)
        require(0 < metadata_size <= MAX_METADATA, "invalid KV metadata length")
        minimum = HEADER.size + metadata_size + 4 * token_count + 2 * DIGEST_BYTES
        check(minimum <= self.wire_bytes, "KV header exceeds wire budget", ResourceLimit)
        return minimum

    def placement(self, geometry, token_count, metadata_size):
        minimum = self.envelope(token_count, metadata_size)
        pages = geometry.pages_for(token_count)
        check(pages <= self.max_pages, "too many KV pages", ResourceLimit)
        check(geometry.page_bytes <= self.page_bytes, "KV page exceeds transfer limit", ResourceLimit)
        check(geometry.resident(pages) <= self.cache_bytes, "KV image exceeds cache limit", ResourceLimit)
        minimum += pages * (PAGE.size + 1)
        check(minimum <= self.wire_bytes, "KV frames exceed wire budget", ResourceLimit)


@dataclass(frozen=True, slots=True)
class Manifest:
    """Reuse requires the same model identity, trust domain, token space and geometry."""

    identity: str
    namespace: str
    vocab: int
    geometry: Geometry
    token_ids: tuple[int, ...]

    def __post_init__(self):
        identifier(self.identity, "KV model identity")
        identifier(self.namespace, "KV namespace")
        object.__setattr__(self, "vocab", integer(self.vocab, "vocabulary", 1, 1 << 31))
        check(isinstance(self.geometry, Geometry), "invalid cache geometry")
        check(isinstance(self.token_ids, tuple), "token IDs must be a tuple")
        ids = tokens(self.token_ids, self.vocab, limit=1 << 28, empty=True)
        object.__setattr__(self, "token_ids", ids)

    @property
    def count(self):
        return len(self.token_ids)

    @property
    def pages(self):
        return self.geometry.pages_for(self.count)

    @property
    def resident(self):
        return self.geometry.resident(self.pages)

    def occupied(self, index):
        index = integer(index, "page number", 0, self.pages - 1)
        return min(self.geometry.page_size, self.count - index * self.geometry.page_size)

    def metadata(self):
        return encode_json({
            "identity": self.identity, "namespace": self.namespace,
            "vocab": self.vocab, "geometry": asdict(self.geometry),
        })

    def compatible(self, cache, *, identity, namespace, prompt=None):
        identifier(identity, "expected model identity")
        identifier(namespace, "expected cache namespace")
        require(self.identity == identity, "KV model identity differs")
        require(self.namespace == namespace, "KV namespace differs")
        require(self.geometry == cache.geometry, "KV geometry differs")
        require(self.vocab == cache.vocab, "KV vocabulary differs")
        require(self.count <= cache.context, "KV prefix exceeds model context")
        if prompt is not None:
            ids = tokens(prompt, cache.vocab, limit=cache.context, empty=True)
            require(ids[:self.count] == self.token_ids, "KV tokens differ from prompt prefix")


@dataclass(frozen=True, slots=True)
class Receipt:
    manifest: Manifest
    digest: str
    wire_bytes: int
    compressed_pages: int

    def as_record(self, *, include_tokens=False):
        meta = self.manifest
        data = {
            "identity": meta.identity, "namespace": meta.namespace,
            "geometry": meta.geometry.as_record(), "vocab": meta.vocab,
            "tokens": meta.count, "pages": meta.pages, "cache_bytes": meta.resident,
            "wire_bytes": self.wire_bytes, "compressed_pages": self.compressed_pages,
            "sha256": self.digest,
        }
        if include_tokens:
            data["token_ids"] = meta.token_ids
        return data


def _metadata(raw):
    fields = read_json(raw)
    require(fields.keys() == {"geometry", "identity", "namespace", "vocab"}, "invalid KV fields")
    dims = fields["geometry"]
    require(isinstance(dims, dict) and dims.keys() == {
        "layers", "heads", "key_width", "value_width", "page_size", "dtype",
    }, "invalid KV dimensions")
    return fields["identity"], fields["namespace"], fields["vocab"], Geometry(**dims)


def read_manifest(source):
    magic, size, count = HEADER.unpack(source.take(HEADER.size))
    require(magic == MAGIC, "unsupported KV archive")
    source.limits.envelope(count, size)
    metadata = source.take(size)
    try:
        identity, namespace, vocab, geometry = _metadata(metadata)
        source.limits.placement(geometry, count, size)
        words = source.take(count * 4)
        source.verify()
        item = Manifest(identity, namespace, vocab, geometry, tuple(np.frombuffer(words, dtype="<u4").tolist()))
    except InvalidArchive:
        raise
    except InvalidRequest as exc:
        raise InvalidArchive("invalid KV metadata or tokens") from exc
    # This rejects duplicate spellings and reordered or extended fields.
    require(item.metadata() == metadata, "noncanonical KV metadata")
    return item


def write_manifest(target, manifest):
    metadata = manifest.metadata()
    target.limits.placement(manifest.geometry, manifest.count, len(metadata))
    target.put(HEADER.pack(MAGIC, len(metadata), manifest.count))
    target.put(metadata)
    target.put(np.asarray(manifest.token_ids, dtype="<u4").tobytes())
    target.seal()
