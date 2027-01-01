# SPDX-License-Identifier: Apache-2.0
"""Send and receive a cache prefix with page-sized staging buffers."""

from __future__ import annotations

import re

from ..cache import Cache, Checkpoint
from ..errors import ResourceLimit, boolean, check, integer, state
from .channel import Source, Target
from .codec import read_page, write_page
from .format import Manifest, Receipt, TransferLimits, read_manifest, require, write_manifest


def _write(stream, manifest, pages, compression, limits):
    level = integer(compression, "compression level", 0, 9)
    target = Target(stream, limits)
    write_manifest(target, manifest)
    packed = 0
    for i in range(manifest.pages):
        packed += write_page(target, manifest, i, next(pages), level)
    state(next(pages, None) is None, "unwritten KV pages")
    digest = target.seal(final=True)
    return Receipt(manifest, digest, target.total, packed)


def send(stream, cache, name, *, identity, length=None, compression=0, limits=TransferLimits()):
    """Write a consistent optionally truncated snapshot without releasing the sequence.

    The caller owns the stream and must discard partial output after errors.
    No KV data beyond the requested prefix is emitted, even for a shared tail.
    """
    check(isinstance(cache, Cache), "expected a KV cache")
    check(isinstance(limits, TransferLimits), "expected transfer limits")
    count = cache.length(name) if length is None else integer(length, "snapshot length", 0, cache.length(name))
    check(count <= limits.max_tokens, "too many KV tokens", ResourceLimit)
    with cache.snapshot_pages(name, length=count) as (namespace, ids, pages):
        manifest = Manifest(identity, namespace, cache.vocab, cache.geometry, ids)
        return _write(stream, manifest, pages, compression, limits)


def encode(stream, checkpoint, *, identity, vocab, compression=0, limits=TransferLimits()):
    """Serialize an existing detached checkpoint, including all physical tail positions."""
    check(isinstance(checkpoint, Checkpoint), "expected a detached KV checkpoint")
    check(isinstance(limits, TransferLimits), "expected transfer limits")
    check(isinstance(checkpoint.token_ids, tuple) and isinstance(checkpoint.pages, tuple),
          "malformed checkpoint sequences")
    check(len(checkpoint.token_ids) <= limits.max_tokens, "too many KV tokens", ResourceLimit)
    manifest = Manifest(identity, checkpoint.namespace, vocab, checkpoint.geometry, checkpoint.token_ids)
    check(len(checkpoint.pages) == manifest.pages, "incorrect checkpoint page count")
    return _write(stream, manifest, iter(checkpoint.pages), compression, limits)


class Reader:
    """Consume one envelope from a blocking stream. Each reader has a single use.

    Inspect manifest before importing. Use require_eof=False only for a
    self-delimited record in a larger stream. A failed record leaves that
    stream at an unspecified offset and must terminate the session.
    """

    def __init__(self, stream, *, limits=TransferLimits(), require_eof=True, expected_digest=None):
        self._require_eof = boolean(require_eof, "require EOF")
        check(expected_digest is None or isinstance(expected_digest, str)
              and re.fullmatch("[a-f0-9]{64}", expected_digest), "expected a lowercase SHA-256 digest")
        self._expected = expected_digest
        self._source = Source(stream, limits)
        self._manifest = read_manifest(self._source)
        self._consumed = False
        self._receipt = None

    @property
    def manifest(self):
        return self._manifest

    @property
    def receipt(self):
        state(self._receipt is not None, "incomplete KV transfer")
        return self._receipt

    @property
    def bytes_read(self):
        return self._source.total

    def _pages(self):
        state(not self._consumed, "KV reader already consumed")
        self._consumed = True
        compressed = 0
        for index in range(self.manifest.pages):
            page, packed = read_page(self._source, self.manifest, index)
            compressed += packed
            yield page
        digest = self._source.verify(final=True)
        if self._expected is not None:
            require(digest == self._expected, "KV archive differs from expected digest")
        if self._require_eof:
            self._source.require_end()
        self._receipt = Receipt(self.manifest, digest, self.bytes_read, compressed)

    def verify(self):
        """Check every frame and the final digest without retaining any pages."""
        for _ in self._pages():
            pass
        return self.receipt

    def decode(self):
        """Materialize the whole image. Prefer restore() for page-sized staging."""
        meta = self.manifest
        return Checkpoint(meta.namespace, meta.token_ids, meta.geometry, tuple(self._pages()))

    def restore(self, cache, name, *, identity, namespace, prompt=None):
        """Publish a complete sequence only after validating its identity and all data."""
        state(not self._consumed, "KV reader already consumed")
        check(isinstance(cache, Cache), "expected a KV cache")
        meta = self.manifest
        meta.compatible(cache, identity=identity, namespace=namespace, prompt=prompt)
        cache.restore_pages(name, meta.namespace, meta.token_ids, self._pages())
        return self.receipt


def receive(stream, cache, name, *, identity, namespace, prompt=None, limits=TransferLimits(),
            require_eof=True, expected_digest=None):
    """Read one packet, reject incompatible state and install it into an existing arena."""
    reader = Reader(stream, limits=limits, require_eof=require_eof, expected_digest=expected_digest)
    return reader.restore(cache, name, identity=identity, namespace=namespace, prompt=prompt)
