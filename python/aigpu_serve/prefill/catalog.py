# SPDX-License-Identifier: Apache-2.0
"""Immutable local prompt inventories for autonomous prefix selection."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import hashlib
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile

from ..errors import (Conflict, InvalidModel, ResourceLimit, boolean, check, identifier,
                      integer, state, tokens)
from ..kv_io import InvalidArchive, TransferLimits, open_archive
from ..protocol import encode_json, read_json
from .radix import Builder, Index
from .ticket import Ticket


@dataclass(frozen=True, slots=True)
class CatalogLimits:
    """The sums cover all files, including repeated tokens in related prompts."""

    index_bytes: int = 1 << 20
    entries: int = 4096
    tokens: int = 1 << 22
    archive_bytes: int = 1 << 32
    cache_bytes: int = 1 << 34

    def __post_init__(self):
        for name, high in (("index_bytes", 1 << 26), ("entries", 1 << 18), ("tokens", 1 << 28),
                           ("archive_bytes", 1 << 47), ("cache_bytes", 1 << 47)):
            object.__setattr__(self, name, integer(getattr(self, name), name, 1, high))


@dataclass(slots=True)
class _Available:
    tokens: int
    wire: int
    resident: int

    def transfer(self, per_file):
        check(min(self.tokens, self.wire, self.resident) > 0, "catalog budget exhausted", ResourceLimit)
        return replace(per_file, max_tokens=min(per_file.max_tokens, self.tokens),
                       wire_bytes=min(per_file.wire_bytes, self.wire),
                       cache_bytes=min(per_file.cache_bytes, self.resident))

    def consume(self, receipt):
        self.tokens -= receipt.manifest.count
        self.wire -= receipt.wire_bytes
        self.resident -= receipt.manifest.resident
        state(min(self.tokens, self.wire, self.resident) >= 0, "catalog accounting mismatch")


def _path(value):
    check(isinstance(value, (str, Path)), "expected catalog path")
    path = Path(value)
    check(path.name not in ("", ".", "..") and "\x00" not in str(path), "invalid catalog path")
    return path.absolute()


def _name(value):
    check(isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,191}", value),
          "archive must be a simple local filename")
    return value


def _ref(name, digest):
    check(isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest),
          "expected an archive digest")
    return _name(name), digest


def _read(path, maximum):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        check(stat.S_ISREG(info.st_mode), "expected regular catalog file")
        check(info.st_size <= maximum, "catalog index too large", ResourceLimit)
        with os.fdopen(fd, "rb", closefd=False) as stream:
            raw = stream.read(maximum + 1)
            check(len(raw) == info.st_size, "catalog size changed during read", InvalidArchive)
            return raw
    finally:
        os.close(fd)


def _references(raw, policy):
    value = read_json(raw)
    check(value.keys() == {"version", "archives"}, "unexpected catalog fields")
    integer(value["version"], "catalog version", 1, 1)
    archives = value["archives"]
    check(isinstance(archives, list) and archives, "expected at least one archive")
    check(len(archives) <= policy.entries, "too many catalog entries", ResourceLimit)
    refs = []
    for record in archives:
        check(isinstance(record, dict) and record.keys() == {"file", "sha256"}, "invalid catalog entry")
        refs.append(_ref(record["file"], record["sha256"]))
    return refs


def _image(tickets, maximum):
    entries = [{"file": t.path.name, "sha256": t.digest} for t in tickets]
    entries.sort(key=lambda item: item["file"])
    raw = encode_json({"version": 1, "archives": entries}) + b"\n"
    check(len(raw) <= maximum, "encoded catalog too large", ResourceLimit)
    return raw


def _publish(path, raw, durable):
    """Link a complete, create-only inventory next to immutable archives."""
    with NamedTemporaryFile(dir=path.parent, prefix=".kv-index-", delete=False) as temp:
        name = Path(temp.name)
        try:
            temp.write(raw)
            temp.flush()
            if durable:
                os.fsync(temp.fileno())
            os.link(name, path)
        finally:
            name.unlink(missing_ok=True)
    if durable:
        fd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


@dataclass(frozen=True, slots=True, eq=False, repr=False)
class PrefixCatalog:
    """Verified, read-only snapshot. The index stores IDs but no KV tensors.

    The directory and publisher are trusted. The receiver rechecks a
    ticket's digest, context and scope whenever it uses the archive.
    """

    directory: Path
    identity: str
    vocab: int
    limits: CatalogLimits
    transfers: TransferLimits
    _index: Index
    _raw: bytes
    tokens: int
    wire_bytes: int
    cache_bytes: int

    @classmethod
    def _scan(cls, directory, refs, limits, transfers):
        check(isinstance(limits, CatalogLimits), "expected catalog limits")
        check(isinstance(transfers, TransferLimits), "expected transfer limits")
        available = _Available(limits.tokens, limits.archive_bytes, limits.cache_bytes)
        builder = Builder()
        seen = set()
        signature = None
        for name, digest in refs:
            check(len(seen) < limits.entries, "too many catalog entries", ResourceLimit)
            check(name not in seen, "duplicate catalog file", Conflict)
            seen.add(name)
            path = directory / _name(name)
            options = available.transfer(transfers)
            with open_archive(path, limits=options, expected_digest=digest) as reader:
                meta = reader.manifest
                check(meta.count > 0, "empty prefix in catalog", InvalidArchive)
                current = meta.identity, meta.vocab, meta.geometry
                if signature is None:
                    signature = current
                check(signature == current, "incompatible models in catalog", InvalidModel)
                receipt = reader.verify()
            available.consume(receipt)
            ticket = Ticket.issued(path, receipt)
            builder.add(meta.token_ids, ticket)
        check(seen, "empty prefix catalog")
        index = builder.freeze()
        raw = _image(index.tickets(), limits.index_bytes)
        return cls(directory, signature[0], signature[1], limits, transfers, index, raw,
                   limits.tokens - available.tokens, limits.archive_bytes - available.wire,
                   limits.cache_bytes - available.resident)

    @classmethod
    def build(cls, directory, filenames, *, limits=CatalogLimits(), transfers=TransferLimits()):
        """Verify files and pin the observed contents. Supply names relative to directory."""
        check(isinstance(directory, (str, Path)), "expected catalog directory")
        path = Path(directory).absolute()
        check(path.is_dir(), "catalog directory does not exist")
        check(not isinstance(filenames, (str, bytes)), "expected a sequence of filenames")
        refs = ((_name(value), None) for value in filenames)
        return cls._scan(path, refs, limits, transfers)

    @classmethod
    def open(cls, path, *, limits=CatalogLimits(), transfers=TransferLimits(), expected_digest=None):
        path = _path(path)
        check(isinstance(limits, CatalogLimits), "expected catalog limits")
        raw = _read(path, limits.index_bytes)
        if expected_digest is not None:
            check(isinstance(expected_digest, str) and re.fullmatch("[0-9a-f]{64}", expected_digest),
                  "expected an index digest")
            check(hashlib.sha256(raw).hexdigest() == expected_digest,
                  "catalog differs from pinned digest", InvalidArchive)
        refs = _references(raw, limits)
        result = cls._scan(path.parent, refs, limits, transfers)
        # Use a single portable representation. A published fingerprint
        # always describes the exact inventory a reader reopened.
        check(result._raw == raw, "noncanonical catalog encoding", InvalidArchive)
        return result

    def write(self, path, *, durable=False):
        """Create a new manifest alongside its source files."""
        path = _path(path)
        boolean(durable, "durable catalog")
        check(path.parent == self.directory, "catalog must reside next to its archives")
        check(all(ticket.path != path for ticket in self._index.tickets()), "index conflicts with archive")
        _publish(path, self._raw, durable)
        return self.digest

    @property
    def digest(self):
        return hashlib.sha256(self._raw).hexdigest()

    @property
    def shape(self):
        return self._index.shape

    def summary(self):
        return {"sha256": self.digest, "identity": self.identity, "vocab": self.vocab,
                "index_bytes": len(self._raw), "archive_bytes": self.wire_bytes,
                "cache_bytes": self.cache_bytes, "tokens": self.tokens, "shape": asdict(self.shape)}

    def tickets(self):
        """Iterate pinned records in index order, without reopening their files."""
        return self._index.tickets()

    def lineage(self):
        """Yield stable preorder (record, nearest shorter record or None) pairs."""
        return self._index.lineage()

    def subset(self, tickets):
        """Reverify a selected subset against the digests pinned by this catalog."""
        available = set(self.tickets())

        def selected():
            for ticket in tickets:
                check(isinstance(ticket, Ticket) and ticket in available, "unknown or repeated ticket")
                available.remove(ticket)
                yield ticket.path.name, ticket.digest

        return self._scan(self.directory, selected(), self.limits, self.transfers)

    def match(self, namespace, prompt, *, leave=1):
        """Find a ticket using a derived scope, as recorded on an issued ticket."""
        identifier(namespace, "catalog namespace")
        ids = tokens(prompt, self.vocab, limit=1 << 24)
        stop = len(ids) - integer(leave, "uncached positions", 1)
        return self._index.longest(namespace, ids, stop)

    def select(self, namespace, request):
        """Engine fast path for a previously validated Request."""
        return self._index.longest(namespace, request.prompt, len(request.prompt) - 1)


@dataclass(frozen=True, slots=True)
class CatalogSource:
    """Operator configuration. Read and verify once per engine lifetime."""

    path: Path
    expected_digest: str | None = None
    minimum_saving: int = 1
    limits: CatalogLimits = CatalogLimits()

    def __post_init__(self):
        object.__setattr__(self, "path", _path(self.path))
        if self.expected_digest is not None:
            check(isinstance(self.expected_digest, str)
                  and re.fullmatch("[0-9a-f]{64}", self.expected_digest),
                  "expected an index digest")
        object.__setattr__(self, "minimum_saving", integer(
            self.minimum_saving, "minimum extra prefix tokens", 1, 1 << 28))
        check(isinstance(self.limits, CatalogLimits), "expected catalog limits")

    def load(self, *, transfers=TransferLimits()):
        return PrefixCatalog.open(self.path, limits=self.limits, transfers=transfers,
                                  expected_digest=self.expected_digest)
