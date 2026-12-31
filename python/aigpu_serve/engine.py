# SPDX-License-Identifier: Apache-2.0
"""Single-owner continuous batching with transactional model execution."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import time

from .batch import Batch, Work
from .cache import Cache, check_capacity
from .errors import (Closed, Conflict, InvalidModel, InvalidRequest, NotFound, NumericalError,
                     ResourceLimit, ServingError, boolean, check, identifier,
                     integer, number, state)
from .geometry import Geometry
from .metrics import Iteration, Metrics
from .requests import Collector, Live, Request
from .scheduler import Demand, Limits, Scheduler
from .speculative import Offer, PromptLookup, verify


class DeadlineExceeded(ServingError):
    code = "timeout"
    status = 408


class BackendFailure(ServingError):
    code = "backend_failure"
    status = 500


@dataclass(frozen=True, slots=True)
class Progress:
    name: str
    phase: str
    remaining_prompt: int
    generated: int
    published: int
    cached: int
    reserved_pages: int
    rounds: int
    queued: float
    deadline: float | None


class Engine:
    """One KV arena per model. Use an external dispatcher for concurrent callers.

    Model forward is synchronous and owns no request state outside the cache.
    It must write all KV layers and return the rows selected by Batch. Each
    iteration processes at most one contiguous suffix per selected request.
    """

    def __init__(self, model, *, pages, prefix_pages=0, limits=None, byte_limit=1 << 30,
                 drafter=None, clock=time.monotonic, metric_history=128, audit=False,
                 queue_tokens=1 << 22, adapters=None, receiver=None):
        self.model = model
        self.vocab = integer(model.vocab, "model vocabulary", 1, 1 << 31)
        self.context = integer(model.context, "model context", 1, 1 << 30)
        check(isinstance(model.geometry, Geometry), "invalid model geometry", InvalidModel)
        check(callable(model.forward), "model must provide forward", InvalidModel)
        check_capacity(model, pages)
        if receiver is not None:
            from .prefill.ticket import Receiver
            check(isinstance(receiver, Receiver) and receiver.model is model,
                  "prefix receiver belongs to another decoder", InvalidModel)
        self._receiver = receiver
        self._prefixes = {}
        self._adapters = None
        if adapters is not None:
            from .adapters.session import Session
            self._adapters = Session(model, adapters)
        self.limits = Limits() if limits is None else limits
        self.scheduler = Scheduler(self.limits, pages, self.vocab)
        self.cache = Cache(model.geometry, pages, vocab=self.vocab, context=self.context,
                           prefix_pages=prefix_pages, max_sequences=self.limits.max_sequences,
                           byte_limit=byte_limit)
        self.drafter = PromptLookup() if drafter is None else drafter
        check(callable(getattr(self.drafter, "propose", None)), "invalid draft provider")
        self._clock = clock
        self._last_time = None
        self.metrics = Metrics(self._now(), history=metric_history)
        self._live = {}
        self._closed = False
        self._busy = False
        self._audit = boolean(audit, "audit")
        self._prompt_capacity = integer(queue_tokens, "prompt token budget", 1)
        self._prompt_tokens = 0

    def _now(self):
        t = number(self._clock(), "time")
        state(self._last_time is None or t >= self._last_time, "nonmonotone scheduler clock")
        self._last_time = t
        return t

    @property
    def closed(self):
        return self._closed

    @property
    def pending(self):
        return len(self._live)

    @property
    def adapter_bank(self):
        """The borrowed catalog used for version checks during admission."""
        return None if self._adapters is None else self._adapters.bank

    @property
    def names(self):
        return tuple(self._live)

    def __contains__(self, name):
        return name in self._live

    @contextmanager
    def _exclusive(self):
        check(not self._closed, "engine is closed", Closed)
        check(not self._busy, "engine call during active iteration", Conflict)
        self._busy = True
        try:
            yield
        finally:
            self._busy = False

    def _get(self, name):
        identifier(name, "request id")
        if name not in self._live:
            raise NotFound(f"unknown request {name}")
        return self._live[name]

    def _validate(self, request):
        check(isinstance(request, Request), "expected request")
        check(request.adapter is None or self._adapters is not None,
              "this engine does not serve adapters")
        request.validate(self.vocab, self.context)
        check(request.name not in self._live, f"duplicate request {request.name}", Conflict)
        pages = self.cache.geometry.pages_for(request.context)
        check(pages <= self.scheduler.capacity, "request cannot fit KV arena", ResourceLimit)
        return pages

    def submit(self, request, *, prefix=None):
        check(isinstance(request, Request), "expected request")
        return self.submit_many([request], prefixes=None if prefix is None else {request.name: prefix})[0]

    def submit_many(self, requests, *, prefixes=None):
        """Validate an entire group before making any member visible."""
        with self._exclusive():
            available = self.limits.max_waiting - len(self.scheduler.waiting)
            names = set()
            jobs = []
            cost = self._prompt_tokens
            for request in requests:
                check(len(jobs) < available, "admission queue full", ResourceLimit)
                pages = self._validate(request)
                check(request.name not in names, "duplicate request in group", Conflict)
                cost += len(request.prompt)
                check(cost <= self._prompt_capacity, "prompt token budget exceeded", ResourceLimit)
                jobs.append((request, pages))
                names.add(request.name)
            handoffs = {}
            if prefixes is not None:
                check(self._receiver is not None, "engine has no prefix receiver")
                check(type(prefixes) is dict and prefixes.keys() <= names,
                      "prefixes must be keyed by submitted request names")
                handoffs = prefixes.copy()
            now = self._now()
            if self._adapters is not None:
                self._adapters.acquire([request for request, _ in jobs])
            try:
                for request, _ in jobs:
                    if request.name in handoffs:
                        self._receiver.validate(request, self._namespace(request), handoffs[request.name])
                for request, pages in jobs:
                    self.scheduler.submit(request.name, pages, priority=request.priority)
                    self._live[request.name] = Live.queued(request, now)
                self._prefixes.update(handoffs)
            except BaseException:
                for name in names:
                    if name in self.scheduler.waiting:
                        self.scheduler.remove(name)
                    self._live.pop(name, None)
                    self._prefixes.pop(name, None)
                    if self._adapters is not None:
                        self._adapters.release(name)
                raise
            self._prompt_tokens = cost
            self.metrics.counters["submitted"] += len(jobs)
            return tuple(request.name for request, _ in jobs)

    def inspect(self, name):
        item = self._get(name)
        remainder = len(item.request.prompt)
        ticket = self.scheduler.waiting.get(name)
        if ticket:
            phase = "waiting"
            wait = self._now() - item.submitted
        else:
            ticket = self.scheduler.active[name]
            remainder = max(0, remainder - self.cache.length(name))
            phase = "prefill" if remainder else "decode"
            wait = item.admitted - item.submitted
        return Progress(name, phase, remainder, item.generated, item.published, item.cached,
                        ticket.pages, ticket.chunks, wait, item.deadline)

    def adapter_revisions(self, name):
        """Installed versions pinned at engine admission, including queued requests."""
        self._get(name)
        return () if self._adapters is None else self._adapters.revisions(name)

    def _finish(self, item, choices, now, reason, error=None):
        self._prefixes.pop(item.name, None)
        if item.name in self.cache:
            self.cache.release(item.name)
        self.scheduler.remove(item.name)
        if self._adapters is not None:
            self._adapters.release(item.name)
        self._prompt_tokens -= len(item.request.prompt)
        del self._live[item.name]
        result = item.event(choices, now, finish=reason, error=error)
        self.metrics.observe_finish(reason, result.usage, result.timing)
        return result

    def cancel(self, name):
        with self._exclusive():
            return self._finish(self._get(name), (), self._now(), "cancelled")

    def _expire(self, now):
        events = []
        for item in tuple(self._live.values()):
            if item.deadline is not None and now >= item.deadline:
                events.append(self._finish(item, (), now, "timeout", DeadlineExceeded("deadline exceeded")))
        return events

    def _namespace(self, request):
        if self._adapters is not None:
            return self._adapters.namespace(request.name)
        if self._receiver is not None:
            # A caller can choose text that looks like a bank-issued scope.
            # Separate those domains even when no bank is installed locally.
            from .adapters.catalog import base_namespace
            return base_namespace(request.namespace)
        return request.namespace

    def _attach_prompt(self, request):
        name = request.name
        namespace = self._namespace(request)
        ticket = self._prefixes.pop(name, None)
        if ticket is None and self._receiver is not None and self._receiver.catalog is not None:
            ticket, decision = self._receiver.choose(self.cache, request, namespace)
            self.metrics.counters["prefix_catalog_" + decision] += 1
        if ticket is None:
            return self.cache.create(name, request.prompt, namespace=namespace)
        try:
            received = self._receiver.restore(self.cache, request, namespace, ticket)
        except ServingError:
            self.metrics.counters["prefix_import_errors"] += 1
            raise
        self.metrics.counters["prefix_imports"] += 1
        self.metrics.counters["prefix_import_bytes"] += received.wire_bytes
        self.metrics.counters["prefix_import_tokens"] += received.manifest.count
        return received.manifest.count

    def _admit(self, now):
        events = []
        for name in self.scheduler.admit():
            item = self._get(name)
            request = item.request
            try:
                ready = self._attach_prompt(request)
                item.admit(now, self.vocab, self.context, ready, self.limits.speculation)
            except ServingError as exc:
                events.append(self._finish(item, (), self._now(), "error", exc))
                continue
            self.metrics.counters["admissions"] += 1
        return events

    def _demand(self, name):
        item = self._get(name)
        ready = self.cache.length(name)
        prompt = len(item.request.prompt)
        if ready < prompt:
            return Demand(prefill=prompt - ready)
        state(item.sampler.generated > 0 and ready == prompt + item.generated - 1,
              "decode cursor and materialized KV diverged")
        # Reserve one sampled token outside the cache, also when a draft
        # reaches the maximum length. This keeps private admission exact.
        width = min(item.window.current, item.sampler.remaining - 1) if item.window else 0
        return Demand(lookahead=width)

    def _work(self, grant):
        item = self._get(grant.name)
        if not grant.decode:
            offset = self.cache.length(item.name)
            ids = item.request.prompt[offset:offset + grant.tokens]
            return Work(item.name, ids, True, grant.predict)
        offers = ()
        if grant.tokens > 1:
            # Do not let a provider mutate target history, termination or RNG.
            proposal = self.drafter.propose(item.sampler.clone(), grant.tokens - 1)
            check(isinstance(proposal, (tuple, list)) and len(proposal) < grant.tokens,
                  "invalid number of draft tokens", InvalidModel)
            for offer in proposal:
                check(isinstance(offer, Offer), "invalid proposal", InvalidModel)
                offer.validate(self.vocab)
            offers = tuple(proposal)
        last = item.sampler.choices[-1].token
        ids = (last, *(offer.token for offer in offers))
        return Work(item.name, ids, False, True, offers)

    def _forward(self, batch):
        begin = self._now()
        failed = True
        try:
            if self._adapters is None:
                logits = self.model.forward(batch)
            else:
                logits = self._adapters.forward(batch)
            outputs = batch.split(logits, self.vocab)
            failed = False
            return outputs
        finally:
            self.metrics.observe_forward(batch.count, batch.rows, self._now() - begin, failed=failed)

    def _attempt(self, work):
        """Rollback all sampler and KV mutations if any part of the batch fails."""
        predictions = {}
        bookmarks = {}
        try:
            with self.cache.begin({job.name: job.ids for job in work}) as transaction:
                batch = Batch(transaction, work)
                batch.ensure_budget(self.vocab, self.limits.logit_bytes)
                outputs = self._forward(batch)
                for job in work:
                    if not job.predict:
                        continue
                    sampler = self._get(job.name).sampler
                    bookmarks[job.name] = sampler.bookmark()
                    predictions[job.name] = verify(sampler, job.proposals, outputs[job.name])
        except BaseException:
            for name, bookmark in bookmarks.items():
                self._get(name).sampler.restore(bookmark)
            raise
        return predictions

    def _settle(self, work, predictions):
        events = []
        now = self._now()
        for job in work:
            item = self._get(job.name)
            item.processed += len(job.ids)
            if job.prefill:
                self.cache.publish(job.name)
            if not job.predict:
                continue
            verified = predictions[job.name]
            if verified.discard:
                self.cache.truncate(job.name, self.cache.length(job.name) - verified.discard)
            if not job.prefill and item.window is not None:
                self.metrics.speculation.record(verified)
                item.window.observe(verified)
                item.proposed += verified.proposed
                item.accepted += verified.accepted
            item.selected(now)
            if item.deadline is not None and now >= item.deadline:
                events.append(self._finish(item, (), now, "timeout", DeadlineExceeded("deadline exceeded")))
            elif verified.finish:
                events.append(self._finish(item, verified.emitted, now, verified.finish))
            elif verified.emitted:
                events.append(item.event(verified.emitted, now))
        return events, sum(len(v.steps) for v in predictions.values())

    def _execute(self, work):
        """Retry smaller groups only for input-dependent, rollback-safe errors."""
        try:
            predictions = self._attempt(work)
        except Exception as exc:
            if len(work) > 1 and isinstance(exc, (InvalidRequest, NumericalError, ResourceLimit)):
                self.metrics.counters["split_retries"] += 1
                middle = len(work) // 2
                left, left_tokens = self._execute(work[:middle])
                right, right_tokens = self._execute(work[middle:])
                return left + right, left_tokens + right_tokens
            if isinstance(exc, ServingError):
                error = exc
            else:
                error = BackendFailure(f"model forward failed ({type(exc).__name__})")
            now = self._now()
            events = [self._finish(self._get(job.name), (), now, "error", error) for job in work]
            return events, 0
        return self._settle(work, predictions)

    def step(self):
        """Run one scheduling round and return zero or more ordered stream events."""
        with self._exclusive():
            if not self.pending:
                return ()
            started = self._now()
            forwards = self.metrics.counters["forwards"]
            events = self._expire(started)
            events.extend(self._admit(started))
            if self._receiver is not None:
                # Reading a snapshot may have consumed this or a sibling's
                # deadline. Recheck before beginning any model work.
                events.extend(self._expire(self._now()))
            plan = self.scheduler.plan({key: self._demand(key) for key in self.scheduler.active})
            work = []
            for grant in plan.chunks:
                try:
                    work.append(self._work(grant))
                except Exception as exc:
                    error = exc if isinstance(exc, ServingError) else BackendFailure("draft provider failed")
                    events.append(self._finish(self._get(grant.name), (), self._now(), "error", error))
            selected = 0
            if work:
                added, selected = self._execute(work)
                events.extend(added)
            self.scheduler.advance(plan, {job.name: len(job.ids) for job in work})
            ended = self._now()
            events.extend(self._expire(ended))
            record = Iteration(plan.epoch, started, ended, len(self.scheduler.waiting),
                               len(self.scheduler.active), len(work),
                               sum(len(job.ids) for job in work if job.prefill),
                               sum(len(job.ids) for job in work if not job.prefill),
                               sum(job.rows for job in work), selected,
                               sum(len(event.choices) for event in events),
                               self.metrics.counters["forwards"] - forwards,
                               sum(event.error is not None for event in events),
                               self.cache.pool.total - self.cache.pool.available)
            self.metrics.observe_iteration(record)
            if self._audit:
                self.audit()
            return tuple(events)

    def stream(self):
        """Drain all admitted and queued requests, allowing arrivals between rounds."""
        while self.pending:
            yield from self.step()

    def generate(self, requests, *, prefixes=None):
        """Synchronous helper for an idle engine, preserving caller result order."""
        check(not self.pending, "generate needs an idle engine", Conflict)
        names = self.submit_many(requests, prefixes=prefixes)
        collector = Collector()
        collector.extend(self.stream())
        return collector.ordered(names)

    def snapshot(self, *, trace=False):
        result = self.metrics.snapshot(self._now(), active=len(self.scheduler.active),
                                       waiting=len(self.scheduler.waiting), cache=self.cache.stats(),
                                       trace=trace)
        if self._adapters is not None:
            result["adapters"] = self._adapters.snapshot()
        return result

    def audit(self):
        self.scheduler.audit()
        state(self._prefixes.keys() <= self.scheduler.waiting.keys(),
              "dangling queued prefix reservation")
        self.cache.audit()
        if self._adapters is not None:
            self._adapters.audit(self._live, self.cache)
        state(set(self._live) == self.scheduler.active.keys() | self.scheduler.waiting.keys(),
              "request and scheduling ledgers disagree")
        state(set(self.cache.names) == self.scheduler.active.keys(), "scheduler and KV owners disagree")
        state(self._prompt_tokens == sum(len(item.request.prompt) for item in self._live.values()),
              "prompt budget mismatch")
        state(self.cache.stats().logical_pages <= self.scheduler.reserved,
              "actual pages exceed reserved demand")
        for name in self.scheduler.active:
            item = self._get(name)
            item.sampler.audit()
            n = self.cache.length(name)
            state(self.cache.ids(name) == tuple(item.sampler.processor.history.sequence[:n]),
                  "KV token provenance mismatch")
            state(not item.sampler.done, "finished request still active")
            state(item.published == item.sampler.emitted, "token publication mismatch")
            self._demand(name)

    def close(self):
        if self._closed:
            return ()
        with self._exclusive():
            now = self._now()
            events = tuple(self._finish(item, (), now, "cancelled") for item in tuple(self._live.values()))
            self.cache.close()
            self._closed = True
            return events

    def __enter__(self):
        check(not self._closed, "engine closed", Closed)
        return self

    def __exit__(self, kind, exc, traceback):
        self.close()
