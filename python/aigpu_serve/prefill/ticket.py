# SPDX-License-Identifier: Apache-2.0
"""Small immutable file references for queued decode requests."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from ..errors import InvalidModel, ResourceLimit, check, identifier, integer
from ..kv_io import InvalidArchive, Receipt, TransferLimits, open_archive
from .identity import ModelIdentity


@dataclass(frozen=True, slots=True)
class Ticket:
    """Expected snapshot properties. Never accept a ticket from a public request."""

    path: Path
    digest: str
    identity: str
    namespace: str
    tokens: int
    wire_bytes: int

    def __post_init__(self):
        check(isinstance(self.path, (str, Path)), "expected a prefix archive path")
        path = Path(self.path)
        check(path.name not in ("", ".", "..") and "\x00" not in str(path), "invalid prefix path")
        object.__setattr__(self, "path", path.absolute())
        for value in (self.digest, self.identity):
            check(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value),
                  "invalid prefix digest")
        identifier(self.namespace, "prefix namespace")
        object.__setattr__(self, "tokens", integer(self.tokens, "precomputed tokens", 1, 1 << 28))
        object.__setattr__(self, "wire_bytes", integer(self.wire_bytes, "file size", 1, 1 << 47))

    @classmethod
    def issued(cls, path, receipt):
        check(isinstance(receipt, Receipt), "expected a complete KV receipt")
        meta = receipt.manifest
        return cls(path, receipt.digest, meta.identity, meta.namespace, meta.count, receipt.wire_bytes)

    @classmethod
    def reopen(cls, path, *, expected_digest=None, limits=TransferLimits()):
        """Verify an existing record and pin its content for later admission."""
        with open_archive(path, expected_digest=expected_digest, limits=limits) as reader:
            return cls.issued(path, reader.verify())

    def as_record(self):
        """Portable receipt without the local path or prompt content."""
        return {"sha256": self.digest, "identity": self.identity, "namespace": self.namespace,
                "tokens": self.tokens, "wire_bytes": self.wire_bytes}


class Receiver:
    """Transfer policy bound to a particular decoder instance and service limits."""

    def __init__(self, model, *, limits=TransferLimits(), catalog=None, minimum_saving=1):
        check(isinstance(limits, TransferLimits), "expected KV transfer limits")
        self.minimum_saving = integer(minimum_saving, "minimum extra prefix tokens", 1, 1 << 28)
        if catalog is None:
            check(self.minimum_saving == 1, "minimum saving requires a prefix catalog")
        else:
            from .catalog import PrefixCatalog
            check(isinstance(catalog, PrefixCatalog), "expected a prefix catalog")
            check(catalog.transfers == limits, "use matching catalog and receiver transfer limits")
        self.catalog = catalog
        self.model = model
        self.limits = limits
        self.identity = ModelIdentity.measure(model)
        if catalog is not None:
            check(catalog.identity == self.identity.digest and catalog.vocab == model.vocab,
                  "prefix catalog belongs to another model", InvalidModel)

    def choose(self, cache, request, namespace):
        """Compare one disk candidate with an in-memory match without changing LRU order."""
        check(self.catalog is not None, "no configured prefix catalog")
        ticket = self.catalog.select(namespace, request)
        if ticket is None:
            return None, "misses"
        local = cache.match(request.prompt, namespace)
        if ticket.tokens - local < self.minimum_saving:
            return None, "declined"
        return ticket, "selected"

    def validate(self, request, namespace, ticket):
        """Reject impossible handoffs before making a group visible in the engine."""
        check(isinstance(ticket, Ticket), "expected a prefix ticket")
        check(ticket.identity == self.identity.digest, "prefix model revision differs", InvalidModel)
        check(ticket.namespace == namespace, "prefix adapter or namespace differs", InvalidArchive)
        check(ticket.tokens < len(request.prompt), "prefix must leave at least one prompt token")
        check(ticket.tokens <= self.limits.max_tokens, "prefix token limit exceeded", ResourceLimit)
        check(ticket.wire_bytes <= self.limits.wire_bytes, "prefix file too large", ResourceLimit)
        geometry = self.model.geometry
        pages = geometry.pages_for(ticket.tokens)
        check(pages <= self.limits.max_pages and geometry.page_bytes <= self.limits.page_bytes and
              geometry.resident(pages) <= self.limits.cache_bytes, "prefix page limit exceeded",
              ResourceLimit)

    def restore(self, cache, request, namespace, ticket):
        """Read at admission, after the scheduler has reserved a complete context."""
        self.validate(request, namespace, ticket)
        try:
            with open_archive(ticket.path, limits=self.limits, expected_digest=ticket.digest) as reader:
                check(reader.manifest.count == ticket.tokens, "prefix length differs", InvalidArchive)
                receipt = reader.restore(cache, request.name, identity=self.identity.digest,
                                         namespace=namespace, prompt=request.prompt)
                if receipt.wire_bytes != ticket.wire_bytes:
                    cache.release(request.name)
                    raise InvalidArchive("prefix byte count differs")
                return receipt
        except (OSError, UnicodeError) as exc:
            raise InvalidArchive("cannot read the pinned KV prefix") from exc
