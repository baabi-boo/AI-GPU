# SPDX-License-Identifier: Apache-2.0
"""Single-owner paged KV cache with atomic batch growth and prefix forking."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import chain

import numpy as np

from .blocks import View, segments
from .errors import (Closed, Conflict, InvalidRequest, NotFound, ResourceLimit, array, boolean,
                     check, identifier, integer, state, tokens)
from .geometry import MAX_CONTEXT, MAX_PAGES, Geometry
from .pool import Contents, Page, PagePool, PoolStats
from .prefix import PrefixIndex, PrefixStats


def check_capacity(model, pages):
    """Check a model's optional physical placement limit before allocating KV."""
    limit = integer(getattr(model, "cache_page_limit", MAX_PAGES), "cache page limit", 1, MAX_PAGES)
    integer(pages, "physical pages", 1, limit)


@dataclass(slots=True, eq=False)
class Sequence:
    namespace: str
    token_ids: list
    pages: tuple[Page, ...]
    version: int = 0

    def __len__(self):
        return len(self.token_ids)


@dataclass(frozen=True, slots=True)
class Checkpoint:
    namespace: str
    token_ids: tuple[int, ...]
    geometry: Geometry
    pages: tuple[Contents, ...]

    @property
    def nbytes(self):
        return sum(p.size for p in self.pages)

    def validate(self, geometry, vocab, context):
        check(geometry == self.geometry, "checkpoint geometry mismatch")
        identifier(self.namespace, "namespace")
        check(isinstance(self.token_ids, tuple), "invalid checkpoint tokens")
        tokens(self.token_ids, vocab, limit=context, empty=True)
        check(isinstance(self.pages, tuple) and len(self.pages) == geometry.pages_for(len(self.token_ids)),
              "inconsistent checkpoint page count")
        for page in self.pages:
            check(isinstance(page, Contents), "invalid checkpoint contents")
            page.validate(geometry)


@dataclass(frozen=True, slots=True)
class CacheStats:
    active: int
    tokens: int
    tail_slots: int
    logical_pages: int
    unique_pages: int
    reserved_pages: int
    commits: int
    rollbacks: int
    forks: int
    spills: int
    restores: int
    page_pool: PoolStats
    prefix: PrefixStats

    @property
    def reclaimable(self):
        return self.page_pool.total - self.unique_pages - self.reserved_pages

    @property
    def saved_pages(self):
        return self.logical_pages - self.unique_pages


@dataclass(slots=True)
class Growth:
    name: str
    sequence: Sequence
    token_ids: tuple[int, ...]
    start: int
    copy_tail: bool
    extra: int
    table: tuple[Page, ...] = ()
    written: set = field(default_factory=set)

    @property
    def stop(self):
        return self.start + len(self.token_ids)

    @property
    def demand(self):
        return self.extra + int(self.copy_tail)

    def reserve(self, pool, pages):
        stride = pool.geometry.page_size
        table = list(self.sequence.pages)
        if self.copy_tail:
            new_page = next(pages)
            pool.clone_into(table[-1], new_page, self.start % stride)
            table[-1] = new_page
        for _ in range(self.extra):
            table.append(next(pages))
        self.table = tuple(table)
        state(len(self.table) == pool.geometry.pages_for(self.stop), "bad append page table")


class Append:
    """A batch may expose new keys only once the corresponding layer is written.

    Writes to an exclusive partial page affect only its unpublished tail.
    Rollback discards those slots logically. The next reservation must write
    every layer again before a slot becomes visible.
    """

    def __init__(self, cache, growth, owned):
        self._cache = cache
        self._pool = cache.pool
        self._growth = growth
        self._owned = owned
        self.geometry = cache.geometry

    @property
    def open(self):
        return self._cache._active is self

    def _ensure(self):
        state(self.open, "append transaction is no longer active")

    @property
    def physical_pages(self):
        self._ensure()
        return self._pool.total

    def _get(self, name):
        self._ensure()
        check(identifier(name) in self._growth, f"sequence {name} outside batch", NotFound)
        return self._growth[name]

    @property
    def names(self):
        self._ensure()
        return tuple(self._growth)

    @property
    def count(self):
        self._ensure()
        return sum(len(g.token_ids) for g in self._growth.values())

    def interval(self, name):
        item = self._get(name)
        return item.start, item.stop

    def ids(self, name):
        return self._get(name).token_ids

    def positions(self, name):
        start, stop = self.interval(name)
        return np.arange(start, stop, dtype=np.int64)

    def pending(self):
        self._ensure()
        return {g.name: tuple(i for i in range(self.geometry.layers) if i not in g.written)
                for g in self._growth.values() if len(g.written) < self.geometry.layers}

    def write(self, name, layer, keys, values):
        item = self._get(name)
        layer = integer(layer, "layer", 0, self.geometry.layers - 1)
        state(layer not in item.written, f"layer {layer} already written for {name}")
        count = len(item.token_ids)
        array(keys, self.geometry.vector_shape(count), "keys")
        array(values, self.geometry.vector_shape(count, value=True), "values")
        for piece in segments(item.table, self.geometry.page_size, item.start, item.stop):
            span = piece.relative_slice(item.start)
            self._pool.append(piece.page, layer, piece.offset, keys[span], values[span])
        item.written.add(layer)

    def write_batch(self, layer, keys, values):
        """Scatter the scheduler's packed batch in reservation order."""
        self._ensure()
        array(keys, self.geometry.vector_shape(self.count), "batched keys")
        array(values, self.geometry.vector_shape(self.count, value=True), "batched values")
        offset = 0
        for name in self.names:
            end = offset + len(self.ids(name))
            self.write(name, layer, keys[offset:end], values[offset:end])
            offset = end

    def view(self, name):
        item = self._get(name)

        def validate(layer):
            self._ensure()
            state(layer in item.written, f"layer {layer} not materialized for {name}")

        return View(self._pool, item.table, item.stop, validate)

    def commit(self):
        self._ensure()
        missing = self.pending()
        state(not missing, f"incomplete KV layers {missing}")
        # Prepare all replacement lists before mutating any sequence. Any
        # allocation failure leaves a rollback-safe reservation.
        updates = [(g, g.sequence.token_ids + list(g.token_ids)) for g in self._growth.values()]
        replaced = [g.sequence.pages[-1] for g, _ in updates if g.copy_tail]
        self._pool.release(replaced)
        for item, token_ids in updates:
            item.sequence.token_ids = token_ids
            item.sequence.pages = item.table
            item.sequence.version += 1
        self._cache._commits += 1
        self._finish()

    def rollback(self):
        self._ensure()
        self._pool.release(self._owned)
        self._cache._rollbacks += 1
        self._finish()

    def _finish(self):
        self._owned = ()
        self._cache._active = None
        self._growth.clear()

    def __enter__(self):
        self._ensure()
        return self

    def __exit__(self, kind, exc, traceback):
        if self.open:
            if kind is None:
                try:
                    self.commit()
                except BaseException:
                    self.rollback()
                    raise
            else:
                self.rollback()


class Cache:
    """Multi-sequence allocator. A scheduler serializes mutations and views."""

    def __init__(self, geometry, pages, *, vocab, context, prefix_pages=0,
                 max_sequences=4096, byte_limit=1 << 30, clear_on_release=True):
        self.vocab = integer(vocab, "vocabulary", 1, 1 << 31)
        self.context = integer(context, "context", 1, MAX_CONTEXT)
        self.limit = integer(max_sequences, "max sequences", 1, 1 << 20)
        self.geometry = geometry
        self.pool = PagePool(geometry, pages, byte_limit=byte_limit,
                             clear_on_release=boolean(clear_on_release, "clear on release"))
        self._index = PrefixIndex(self.pool, prefix_pages)
        self._sequences = {}
        self._active = None
        self._loading = ()
        self._closed = False
        self._preparing = False
        self._commits = self._rollbacks = self._forks = 0
        self._spills = self._restores = 0

    def __contains__(self, name):
        return name in self._sequences

    def __len__(self):
        return len(self._sequences)

    @property
    def names(self):
        return tuple(self._sequences)

    @property
    def closed(self):
        return self._closed

    def _writable(self):
        check(not self._closed, "cache closed", Closed)
        check(self._active is None, "another append is in progress", Conflict)
        check(not self._preparing, "sequence input conversion in progress", Conflict)

    @contextmanager
    def _prepare(self):
        # Iteration can execute caller code. Freeze mutations while
        # consuming mappings and token iterators for admission.
        self._writable()
        self._preparing = True
        try:
            yield
        finally:
            self._preparing = False

    def _new(self, name):
        self._writable()
        identifier(name)
        check(name not in self, f"duplicate sequence {name}", Conflict)
        check(len(self) < self.limit, "sequence limit exceeded", ResourceLimit)

    def _get(self, name):
        check(not self._closed, "cache closed", Closed)
        identifier(name)
        check(name in self, f"sequence {name} not found", NotFound)
        return self._sequences[name]

    def length(self, name):
        return len(self._get(name))

    def ids(self, name):
        return tuple(self._get(name).token_ids)

    def namespace(self, name):
        return self._get(name).namespace

    def view(self, name):
        seq = self._get(name)
        version = seq.version

        def validate(layer):
            state(self._sequences.get(name) is seq and seq.version == version, "stale cache view")

        return View(self.pool, seq.pages, len(seq), validate)

    def match(self, token_ids, namespace="default", *, leave=1):
        """Estimate prefix reuse without pinning blocks or modifying LRU order."""
        check(not self._closed, "cache closed", Closed)
        ids = tokens(token_ids, self.vocab, limit=self.context, empty=True)
        n = max(0, len(ids) - integer(leave, "uncached suffix"))
        pages = self._index.lookup(namespace, ids, limit=n, record=False)
        return len(pages) * self.geometry.page_size

    def create(self, name, token_ids=(), *, namespace="default", leave=1):
        """Attach the longest cached prefix that leaves at least leave tokens."""
        self._new(name)
        with self._prepare():
            ids = tokens(token_ids, self.vocab, limit=self.context, empty=True)
        n = max(0, len(ids) - integer(leave, "uncached suffix"))
        pages = self._index.lookup(namespace, ids, limit=n)
        ready = len(pages) * self.geometry.page_size
        seq = Sequence(namespace, list(ids[:ready]), self.pool.retain(pages))
        self._sequences[name] = seq
        return ready

    def fork(self, source, name, length=None):
        self._new(name)
        old = self._get(source)
        n = len(old) if length is None else integer(length, "fork length", 0, len(old))
        table = old.pages[:self.geometry.pages_for(n)]
        self._sequences[name] = Sequence(old.namespace, old.token_ids[:n], self.pool.retain(table))
        self._forks += 1
        return n

    def truncate(self, name, length):
        self._writable()
        seq = self._get(name)
        n = integer(length, "truncation point", 0, len(seq))
        if n == len(seq):
            return
        count = self.geometry.pages_for(n)
        self.pool.release(seq.pages[count:])
        seq.pages = seq.pages[:count]
        del seq.token_ids[n:]
        seq.version += 1

    def publish(self, name, length=None):
        self._writable()
        seq = self._get(name)
        n = len(seq) if length is None else integer(length, "publish length", 0, len(seq))
        return self._index.publish(seq.namespace, seq.token_ids[:n], seq.pages)

    def forget(self, namespace=None):
        self._writable()
        if namespace is not None:
            return self._index.invalidate(namespace)
        count = len(self._index)
        self._index.trim()
        return count

    def release(self, name, *, publish=False):
        self._writable()
        seq = self._get(name)
        if boolean(publish, "publish"):
            self.publish(name)
        self.pool.release(seq.pages)
        del self._sequences[name]

    def _growth(self, name, ids):
        seq = self._get(name)
        start = len(seq)
        count = self.geometry.pages_for(start + len(ids)) - len(seq.pages)
        partial = start % self.geometry.page_size
        cow = bool(partial and self.pool.references(seq.pages[-1]) > 1)
        return Growth(name, seq, ids, start, cow, count)

    def demand(self, name, count):
        seq = self._get(name)
        count = integer(count, "tokens to add", 1, self.context - len(seq))
        return self._growth(name, range(count)).demand

    def _reserve(self, count):
        check(count <= self.pool.total, "reservation exceeds physical pages", ResourceLimit)
        check(self._index.make_room(count), f"cannot reserve {count} pages", ResourceLimit)
        return self.pool.acquire(count)

    def begin(self, batch):
        """Reserve the complete batch before exposing any writable layer."""
        with self._prepare():
            check(isinstance(batch, Mapping) and batch, "expected a nonempty sequence mapping")
            growth = {}
            for name, values in batch.items():
                seq = self._get(name)
                ids = tokens(values, self.vocab, limit=self.context - len(seq))
                growth[name] = self._growth(name, ids)
        required = sum(g.demand for g in growth.values())
        if required > self.pool.available and self._index:
            self._index.make_room(required)
            # Eviction can release the only other owner of a truncated
            # full block. It is now a writable tail and needs no copy.
            growth = {name: self._growth(name, g.token_ids) for name, g in growth.items()}
            required = sum(g.demand for g in growth.values())
        owned = self._reserve(required)
        try:
            slots = iter(owned)
            for item in growth.values():
                item.reserve(self.pool, slots)
            self._active = Append(self, growth, owned)
        except BaseException:
            self.pool.release(owned)
            raise
        return self._active

    def checkpoint(self, name, *, byte_limit=1 << 30):
        self._writable()
        seq = self._get(name)
        size = self.geometry.resident(len(seq.pages))
        check(size <= integer(byte_limit, "spill byte limit"), "spill exceeds byte limit", ResourceLimit)
        stride = self.geometry.page_size
        pages = tuple(self.pool.snapshot(page, min(stride, len(seq) - i * stride))
                      for i, page in enumerate(seq.pages))
        return Checkpoint(seq.namespace, tuple(seq.token_ids), self.geometry, pages)

    def spill(self, name, *, byte_limit=1 << 30):
        image = self.checkpoint(name, byte_limit=byte_limit)
        self.release(name)
        self._spills += 1
        return image

    @contextmanager
    def snapshot_pages(self, name, *, length=None):
        """Borrow a stable token prefix and stream detached pages in table order.

        Stop mutations for the lifetime of the stream. The last page is
        scrubbed even for a prefix cut inside a shared, fully written page.
        """
        with self._prepare():
            seq = self._get(name)
            n = len(seq) if length is None else integer(length, "snapshot length", 0, len(seq))
            size = self.geometry.page_size

            def read():
                for index in range(self.geometry.pages_for(n)):
                    yield self.pool.snapshot(seq.pages[index], min(size, n - index * size))

            stream = read()
            try:
                yield seq.namespace, tuple(seq.token_ids[:n]), stream
            finally:
                stream.close()

    def restore_pages(self, name, namespace, token_ids, contents):
        """Install a stream atomically after its producer validates the trailer.

        The producer must terminate immediately after the expected page count.
        A failed read can evict reusable prefixes, but never changes any
        live sequence or publishes partially restored pages.
        """
        self._new(name)
        with self._prepare():
            identifier(namespace, "cache namespace")
            ids = tokens(token_ids, self.vocab, limit=self.context, empty=True)
            try:
                stream = iter(contents)
            except TypeError as exc:
                raise InvalidRequest("expected a stream of KV pages") from exc
            pages = self._reserve(self.geometry.pages_for(len(ids)))
            self._loading = pages
            try:
                end = object()
                for page in pages:
                    item = next(stream, end)
                    check(item is not end, "missing checkpoint page")
                    check(isinstance(item, Contents), "invalid checkpoint contents")
                    self.pool.restore(page, item)
                check(next(stream, end) is end, "unexpected checkpoint page")
                self._sequences[name] = Sequence(namespace, list(ids), pages)
            except BaseException:
                self.pool.release(pages)
                raise
            finally:
                self._loading = ()
        self._restores += 1
        return len(ids)

    def restore(self, name, image, *, namespace=None):
        self._new(name)
        check(isinstance(image, Checkpoint), "invalid sequence checkpoint")
        image.validate(self.geometry, self.vocab, self.context)
        if namespace is not None:
            check(image.namespace == namespace, "checkpoint namespace mismatch")
        return self.restore_pages(name, image.namespace, image.token_ids, image.pages)

    def _active_pages(self):
        return chain.from_iterable(s.pages for s in self._sequences.values())

    def stats(self):
        ids = sum(map(len, self._sequences.values()))
        logical = sum(len(seq.pages) for seq in self._sequences.values())
        unique = len(set(self._active_pages()))
        reserved = len(self._active._owned) if self._active else len(self._loading)
        waste = logical * self.geometry.page_size - ids
        return CacheStats(len(self), ids, waste, logical, unique, reserved, self._commits,
                          self._rollbacks, self._forks, self._spills, self._restores,
                          self.pool.stats(), self._index.stats())

    def audit(self):
        self._index.audit()
        for name, seq in self._sequences.items():
            state(len(seq) <= self.context, f"context overflow {name}")
            state(len(seq.pages) == self.geometry.pages_for(len(seq)), f"bad table length {name}")
            state(len(seq.pages) == len(set(seq.pages)), f"aliased table {name}")
        reserved = self._active._owned if self._active else self._loading
        self.pool.audit(chain(self._active_pages(), self._index.owners(), reserved))

    def close(self):
        check(not self._preparing, "sequence input conversion in progress", Conflict)
        if self._closed:
            return
        if self._active:
            self._active.rollback()
        for name in self.names:
            self.release(name)
        self._index.trim()
        self._closed = True
        self.audit()
        state(self.pool.available == self.pool.total, "leaked KV pages")

    def __enter__(self):
        self._writable()
        return self

    def __exit__(self, kind, exc, traceback):
        self.close()
