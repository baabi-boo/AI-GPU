# SPDX-License-Identifier: Apache-2.0
"""Chunked, batched prompt execution on a dedicated decoder."""

from __future__ import annotations

from collections import deque
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import time

from ..adapters.catalog import base_namespace
from ..adapters.session import Session
from ..batch import Batch, Work
from ..cache import Cache, check_capacity
from ..engine import DeadlineExceeded
from ..errors import Closed, Conflict, ResourceLimit, boolean, check, integer, number, state
from ..kv_io import TransferLimits, save, send
from ..requests import Request
from .identity import ModelIdentity
from .ticket import Ticket


@dataclass(frozen=True, slots=True)
class PrefillOptions:
    chunk: int = 128
    batch: int = 16
    token_budget: int = 512
    max_requests: int = 128
    prompt_budget: int = 1 << 20
    compression: int = 0
    audit: bool = False

    def __post_init__(self):
        for name, low, high in (
            ("chunk", 1, 1 << 20), ("batch", 1, 1 << 16), ("token_budget", 1, 1 << 20),
            ("max_requests", 1, 1 << 16), ("prompt_budget", 1, 1 << 28), ("compression", 0, 9),
        ):
            object.__setattr__(self, name, integer(getattr(self, name), name, low, high))
        boolean(self.audit, "prefill audit")


@dataclass(frozen=True, slots=True)
class PrefillStats:
    requests: int
    prefix_tokens: int
    cached_tokens: int
    forwarded_tokens: int
    calls: int
    max_rows: int
    max_batch: int
    elapsed: float


@dataclass(frozen=True, slots=True)
class Prefix:
    name: str
    tokens: int
    reused: int
    pages: int
    namespace: str
    revisions: tuple


class Prepared:
    """Results borrow a worker's cache until leaving the prepare() context."""

    def __init__(self, worker, records, stats):
        self._worker = worker
        self._records = records
        self.stats = stats

    def __copy__(self):
        raise TypeError("prepared prefixes cannot escape their worker lifetime")

    def __deepcopy__(self, memo):
        return self.__copy__()

    @property
    def names(self):
        return tuple(self._records)

    @property
    def closed(self):
        return self._worker is None

    def __getitem__(self, name):
        return self._records[name]

    def _source(self, name):
        check(not self.closed, "prepared prefixes already released", Closed)
        check(name in self._records, "unknown prepared request")
        worker = self._worker
        return worker.cache, {"identity": worker.identity.digest, "limits": worker.limits,
                              "compression": worker.options.compression}

    def save(self, name, path, *, replace=False, durable=False):
        cache, config = self._source(name)
        receipt = save(path, cache, name, replace=replace, durable=durable, **config)
        return Ticket.issued(path, receipt)

    def send(self, name, stream):
        cache, config = self._source(name)
        return send(stream, cache, name, **config)


class PrefillWorker:
    """Single-owner worker. The caller owns the immutable model and optional adapter bank."""

    def __init__(self, model, *, pages, prefix_pages=0, options=PrefillOptions(),
                 byte_limit=1 << 30, limits=TransferLimits(), adapters=None, clock=time.monotonic):
        check(isinstance(options, PrefillOptions), "expected prefill options")
        check(isinstance(limits, TransferLimits), "expected transfer limits")
        check(callable(clock), "expected a worker clock")
        check_capacity(model, pages)
        self._clock = clock
        self._last = None
        self.model = model
        self.limits = limits
        self.options = options
        self._session = Session(model, adapters) if adapters is not None else None
        self._busy = False
        self.identity = ModelIdentity.measure(model)
        self.cache = Cache(model.geometry, pages, vocab=model.vocab, context=model.context,
                           prefix_pages=prefix_pages, max_sequences=options.max_requests,
                           byte_limit=byte_limit)

    def __copy__(self):
        raise TypeError("a prefill worker owns its cache")

    def __deepcopy__(self, memo):
        return self.__copy__()

    def _now(self):
        now = number(self._clock(), "prefill time")
        state(self._last is None or self._last <= now, "nonmonotone prefill clock")
        self._last = now
        return now

    def _collect(self, requests, leave):
        retained = {}
        jobs = []
        pages = 0
        prompt_tokens = 0
        for request in requests:
            check(isinstance(request, Request), "expected a prefill request")
            check(request.name not in retained, "duplicate prefill request", Conflict)
            check(len(jobs) < self.options.max_requests, "prefill request limit", ResourceLimit)
            check(request.adapter is None or self._session is not None, "prefill has no adapter catalog")
            request.validate(self.model.vocab, self.model.context)
            count = len(request.prompt) - leave
            check(count > 0, "need a nonempty prefix and at least one uncached prompt token")
            prompt_tokens += len(request.prompt)
            check(prompt_tokens <= self.options.prompt_budget, "prefill prompt budget exceeded", ResourceLimit)
            geometry = self.cache.geometry
            needed = geometry.pages_for(count)
            pages += needed
            check(pages <= self.cache.pool.total, "prefill group exceeds page capacity", ResourceLimit)
            check(count <= self.limits.max_tokens and needed <= self.limits.max_pages and
                  geometry.page_bytes <= self.limits.page_bytes and
                  geometry.resident(needed) <= self.limits.cache_bytes,
                  "prefix exceeds transfer geometry limits", ResourceLimit)
            retained[request.name] = count
            jobs.append(request)
        check(jobs, "empty prefill group")
        return tuple(jobs), retained

    def _admit(self, jobs, retained, stack):
        if self._session is not None:
            self._session.acquire(jobs)
            for item in jobs:
                stack.callback(self._session.release, item.name)
        records = {}
        for item in jobs:
            name = item.name
            if self._session is None:
                scope, versions = base_namespace(item.namespace), ()
            else:
                scope = self._session.namespace(name)
                versions = self._session.revisions(name)
            end = retained[name]
            ready = self.cache.create(name, item.prompt[:end], namespace=scope, leave=0)
            stack.callback(self.cache.release, name)
            records[name] = Prefix(name, end, ready, self.cache.geometry.pages_for(end), scope, versions)
        return records

    def _pack(self, pending, records):
        free = min(self.options.token_budget, self.model.options.max_batch_tokens)
        work = []
        # Each grant occurs at most once per request per round. Requeue
        # incomplete work at the back so a long prefix cannot monopolize
        # a small batch or token budget.
        for _ in range(min(len(pending), self.options.batch)):
            if not free:
                break
            item = pending.popleft()
            name = item.name
            start = self.cache.length(name)
            end = min(start + min(self.options.chunk, free), records[name].tokens)
            state(start < end, "attempted an empty prefill chunk")
            work.append(Work(name, item.prompt[start:end], prefill=True, predict=False))
            if end < records[name].tokens:
                pending.append(item)
            free -= end - start
        state(work, "prefill failed to make progress")
        return tuple(work)

    def _check(self, start, timeout):
        elapsed = self._now() - start
        if timeout is not None and elapsed >= timeout:
            raise DeadlineExceeded("prefill group deadline exceeded")
        return elapsed

    def _forward(self, work):
        with self.cache.begin({item.name: item.ids for item in work}) as transaction:
            batch = Batch(transaction, work)
            scores = self.model.forward(batch) if self._session is None else self._session.forward(batch)
            batch.split(scores, self.model.vocab)
            state(batch.rows == 0, "unexpected prefill output rows")
        if self.options.audit:
            self.cache.audit()
        return batch.count

    def _run(self, jobs, records, start):
        timeout = min((job.timeout for job in jobs if job.timeout is not None), default=None)
        pending = deque(item for item in jobs if records[item.name].reused < records[item.name].tokens)
        forwarded = calls = max_rows = max_batch = 0
        while pending:
            self._check(start, timeout)
            work = self._pack(pending, records)
            rows = self._forward(work)
            forwarded += rows
            calls += 1
            max_rows = max(max_rows, rows)
            max_batch = max(max_batch, len(work))
        total = sum(item.tokens for item in records.values())
        saved = sum(item.reused for item in records.values())
        state(saved + forwarded == total, "prefill token accounting mismatch")
        for item in jobs:
            name = item.name
            expected = item.prompt[:records[name].tokens]
            state(self.cache.ids(name) == expected, "materialized prefix differs from request")
            self.cache.publish(name)
        if self.options.audit:
            self.cache.audit()
        elapsed = self._check(start, timeout)
        return PrefillStats(len(jobs), total, saved, forwarded, calls, max_rows, max_batch, elapsed)

    @contextmanager
    def prepare(self, requests, *, leave=1):
        """Prepare a group, keeping its pages and adapters pinned during export.

        The shortest per-request timeout bounds the shared preparation.
        File I/O during the caller's export phase is separately owned.
        """
        check(not self.cache.closed, "prefill worker closed", Closed)
        check(not self._busy, "prefill already in progress", Conflict)
        self._busy = True
        try:
            start = self._now()
            jobs, retained = self._collect(requests, integer(leave, "uncached positions", 1))
            with ExitStack() as stack:
                records = self._admit(jobs, retained, stack)
                stats = self._run(jobs, records, start)
                result = Prepared(self, records, stats)
                try:
                    yield result
                finally:
                    result._worker = None
        finally:
            self._busy = False

    def close(self):
        check(not self._busy, "prefill worker is in use", Conflict)
        self.cache.close()

    def __enter__(self):
        check(not self.cache.closed, "prefill worker closed", Closed)
        return self

    def __exit__(self, *exc):
        self.close()
