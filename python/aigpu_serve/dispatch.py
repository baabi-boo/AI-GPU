# SPDX-License-Identifier: Apache-2.0
"""One engine owner for many concurrent token-stream consumers."""

from __future__ import annotations

import asyncio
from collections import Counter, deque
from copy import deepcopy
from dataclasses import dataclass, field, replace
import threading
import time
import weakref

from .engine import BackendFailure, DeadlineExceeded, Engine
from .errors import (Closed, Conflict, NotFound, ResourceLimit, ServingError, boolean,
                     check, integer, number, state)
from .requests import Collector, Event, Request


class Cancelled(ServingError):
    code = "cancelled"
    status = 409


class SlowReader(ResourceLimit):
    code = "slow_reader"


@dataclass(frozen=True, slots=True)
class DispatchLimits:
    max_requests: int = 256
    prompt_tokens: int = 1 << 20
    group_size: int = 32
    stream_events: int = 256
    stream_scores: int = 1 << 16
    batch_delay: float = .001

    def __post_init__(self):
        for name, high in (("max_requests", 1 << 16), ("prompt_tokens", 1 << 28),
                           ("group_size", 1 << 14), ("stream_events", 1 << 20),
                           ("stream_scores", 1 << 24)):
            object.__setattr__(self, name, integer(getattr(self, name), name, 1, high))
        object.__setattr__(self, "batch_delay", number(self.batch_delay, "batch delay", 0, 1))


def _weight(event):
    return sum(1 + len(choice.alternatives) for choice in event.choices)


def _detached(error):
    """Do not retain tensors or the engine via an exception's traceback."""
    if isinstance(error, ServingError):
        try:
            return type(error)(str(error))
        except Exception:
            pass
    return BackendFailure(f"engine worker failed ({type(error).__name__})")


@dataclass(eq=False, slots=True)
class _Group:
    requests: tuple[Request, ...]
    created: float
    cost: int
    pending: set[str]
    prefixes: dict | None = None
    admitted: bool = False
    stopping: set[str] = field(default_factory=set)
    buffer: deque[Event] = field(default_factory=deque)
    scores: int = 0
    error: ServingError | None = None

    @property
    def names(self):
        return tuple(request.name for request in self.requests)

    @property
    def complete(self):
        return self.error is not None or not self.pending

    def fail(self, error):
        if self.complete:
            return False
        self.error = _detached(error)
        self.buffer.clear()
        self.scores = 0
        return True

    def push(self, event, limits):
        if self.error:
            return
        state(event.name in self.pending, "unexpected engine reply")
        weight = _weight(event)
        if len(self.buffer) >= limits.stream_events or self.scores + weight > limits.stream_scores:
            self.fail(SlowReader("output stream exceeded its unread event or score limit"))
            return
        if event.error:
            event = replace(event, error=_detached(event.error))
        self.buffer.append(event)
        self.scores += weight
        if event.done:
            self.pending.remove(event.name)

    def pop(self):
        if self.error:
            raise _detached(self.error)
        if self.buffer:
            event = self.buffer.popleft()
            self.scores -= _weight(event)
            return event
        if self.complete:
            raise StopIteration
        return None


class Stream:
    """Single-reader group stream. Exiting the context cancels unread work."""

    def __init__(self, owner, group):
        self._owner = owner
        self._group = group
        self._reading = threading.Lock()
        self.names = group.names

    @property
    def done(self):
        with self._owner._condition:
            return self._group.complete

    @property
    def queued(self):
        with self._owner._condition:
            return len(self._group.buffer)

    def read(self, timeout=None):
        """Read one event, None on polling timeout, StopIteration at orderly EOF."""
        if timeout is not None:
            timeout = number(timeout, "poll timeout", 0, threading.TIMEOUT_MAX)
        cv = self._owner._condition
        group = self._group
        check(self._reading.acquire(blocking=False), "stream already has a reader", Conflict)
        try:
            with cv:
                cv.wait_for(lambda: group.complete or bool(group.buffer), timeout)
                return group.pop()
        finally:
            self._reading.release()

    def cancel(self, name=None):
        """Stop an individual engine request or abandon the entire group."""
        return self._owner._cancel(self._group, name)

    def close(self):
        self.cancel()

    def __iter__(self):
        return self

    def __next__(self):
        return self.read()

    def _read_async(self):
        # StopIteration must not be transported through an asyncio Future.
        return next(self, None)

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            event = await asyncio.to_thread(self._read_async)
        except asyncio.CancelledError:
            self.close()
            raise
        if event is None:
            raise StopAsyncIteration
        return event

    def collect(self):
        collector = Collector()
        collector.extend(self)
        return collector.ordered(self.names)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class Dispatcher:
    """Run one synchronous Engine in its owning thread.

    factory() returns a context manager yielding a fresh Engine. It is
    entered and exited by the worker, including any device initialization.
    Work is bounded before admission and between each scheduling round.
    No consumer lock is held during model execution or device cleanup.
    """

    def __init__(self, factory, *, limits=DispatchLimits()):
        check(callable(factory), "expected an engine context factory")
        check(isinstance(limits, DispatchLimits), "invalid dispatch limits")
        self.limits = limits
        self._condition = threading.Condition()
        self._ready = False
        self._closing = False
        self._closed = False
        self._failure = None
        self._publishing = False
        self._by_name = {}
        self._groups = {}
        self._prompt_used = 0
        self._stats = Counter()
        self._snapshot = {}
        self._worker = threading.Thread(target=self._entry, args=(factory,),
                                        name="aigpu-serve", daemon=True)
        self._worker.start()
        try:
            with self._condition:
                self._condition.wait_for(lambda: self._ready or self._closed)
                self._ensure()
        except BaseException:
            self.close(wait=False)
            raise

    @property
    def closed(self):
        with self._condition:
            return self._closed

    @property
    def accepting(self):
        with self._condition:
            return self._ready and not self._closing

    def serves_adapters(self, bank):
        """Compare catalog identity without extending the worker's ownership."""
        return bank is not None and self._bank is not None and self._bank() is bank

    def _ensure(self):
        if self._failure:
            raise _detached(self._failure)
        check(not self._closing, "dispatcher shutting down", Closed)

    def submit(self, request, *, prefix=None):
        check(isinstance(request, Request), "expected a request")
        tickets = None if prefix is None else {request.name: prefix}
        return self.submit_many((request,), prefixes=tickets)

    def _prepare(self, requests):
        jobs = []
        names = set()
        cost = 0
        for request in requests:
            check(isinstance(request, Request), "expected a request")
            check(len(jobs) < self.limits.group_size, "request group too large", ResourceLimit)
            check(request.name not in names, "duplicate request in group", Conflict)
            request.validate(self.vocab, self.context)
            cost += len(request.prompt)
            check(cost <= self.limits.prompt_tokens, "group exceeds prompt capacity", ResourceLimit)
            check(self._geometry.pages_for(request.context) <= self._pages,
                  "request exceeds KV capacity", ResourceLimit)
            names.add(request.name)
            # Isolate the mutable automaton from caller changes after submission.
            if request.grammar is not None:
                request = replace(request, grammar=deepcopy(request.grammar))
            jobs.append(request)
        check(jobs, "expected a nonempty request group")
        return _Group(tuple(jobs), time.monotonic(), cost, names)

    def submit_many(self, requests, *, prefixes=None):
        """Atomically reserve a group. Errors on engine admission reach its stream."""
        with self._condition:
            self._ensure()
        group = self._prepare(requests)
        if prefixes is not None:
            from .prefill.ticket import Ticket
            check(type(prefixes) is dict and len(prefixes) <= len(group.pending),
                  "expected at most one prefix per request")
            tickets = prefixes.copy()
            check(tickets.keys() <= group.pending, "unknown request for prefix")
            check(all(isinstance(item, Ticket) for item in tickets.values()), "expected prefix tickets")
            group.prefixes = tickets
        with self._condition:
            self._ensure()
            if len(self._by_name) + len(group.pending) > self.limits.max_requests:
                self._stats["capacity_rejections"] += 1
                raise ResourceLimit("too many pending requests")
            if self._prompt_used + group.cost > self.limits.prompt_tokens:
                self._stats["capacity_rejections"] += 1
                raise ResourceLimit("dispatcher prompt budget exhausted")
            check(group.pending.isdisjoint(self._by_name), "request id in use", Conflict)
            self._groups[group] = None
            for name in group.pending:
                self._by_name[name] = group
            self._prompt_used += group.cost
            self._stats["submitted"] += len(group.pending)
            self._stats["groups"] += 1
            self._condition.notify_all()
            return Stream(self, group)

    def generate(self, requests, *, prefixes=None):
        with self.submit_many(requests, prefixes=prefixes) as stream:
            return stream.collect()

    def _cancel(self, group, name):
        with self._condition:
            if group.complete:
                return False
            if name is None:
                group.fail(Cancelled("stream cancelled"))
                self._stats["abandoned"] += 1
            else:
                check(name in group.names, "request outside stream", NotFound)
                if name not in group.pending or name in group.stopping:
                    return False
                group.stopping.add(name)
                self._stats["stop_requests"] += 1
            self._condition.notify_all()
            return True

    def snapshot(self):
        """Return the last completed iteration and current client-side pressure."""
        with self._condition:
            result = self._snapshot
            dispatch = {
                "accepting": self._ready and not self._closing,
                "closed": self._closed,
                "failed": self._failure is not None,
                "outstanding": len(self._by_name),
                "groups_in_use": len(self._groups),
                "prompt_tokens": self._prompt_used,
                "unread_events": sum(len(g.buffer) for g in self._groups),
                "unread_scores": sum(g.scores for g in self._groups),
                "counters": dict(self._stats),
            }
        return {**deepcopy(result), "dispatch": dispatch}

    def wait_idle(self, timeout=None):
        """Wait until no group or unpublished scheduling round remains."""
        if timeout is not None:
            timeout = number(timeout, "wait timeout", 0, threading.TIMEOUT_MAX)
        check(threading.current_thread() is not self._worker, "worker cannot await itself", Conflict)
        with self._condition:
            return self._condition.wait_for(lambda: not self._groups and not self._publishing, timeout)

    def close(self, *, drain=False, wait=True, timeout=None):
        """Stop accepting. By default discard queued work as soon as the current step returns."""
        boolean(drain, "drain")
        boolean(wait, "wait")
        if timeout is not None:
            timeout = number(timeout, "shutdown timeout", 0, threading.TIMEOUT_MAX)
        check(not wait or threading.current_thread() is not self._worker,
              "worker cannot join itself", Conflict)
        with self._condition:
            self._closing = True
            if not drain:
                for group in self._groups:
                    group.fail(Closed("dispatcher closed"))
            self._condition.notify_all()
        if wait:
            self._worker.join(timeout)
            if self._worker.is_alive():
                raise DeadlineExceeded("engine shutdown timed out")
        return self.closed

    def _runnable(self):
        with self._condition:
            if not self._groups:
                self._condition.wait_for(lambda: self._groups or self._closing)
                if self._groups and not self._closing and self.limits.batch_delay:
                    self._condition.wait_for(
                        lambda: self._closing or len(self._by_name) >= self._max_batch or
                        any(group.error for group in self._groups),
                        timeout=self.limits.batch_delay)
            # Controls can release the last cancelled group before the
            # worker has sampled the engine's post-cancellation counters.
            self._publishing = bool(self._groups)
            return tuple(self._groups)

    def _admit(self, engine, group):
        adjusted = []
        elapsed = time.monotonic() - group.created
        for request in group.requests:
            if request.timeout is not None:
                left = request.timeout - elapsed
                if left < .000001:
                    raise DeadlineExceeded("request expired before engine admission")
                request = replace(request, timeout=left)
            adjusted.append(request)
        engine.submit_many(adjusted, prefixes=group.prefixes)
        group.admitted = True

    def _release(self, group):
        del self._groups[group]
        for name in group.names:
            state(self._by_name.pop(name) is group, "dispatcher id ownership changed")
        self._prompt_used -= group.cost
        self._stats["released"] += len(group.requests)
        if group.error:
            self._stats["group_errors"] += 1
            if isinstance(group.error, SlowReader):
                self._stats["overflows"] += 1

    def _controls(self, engine, batches):
        """Apply admission, targeted stop and group cancel between forwards."""
        for group in batches:
            with self._condition:
                admit = not group.complete and not group.admitted
            if admit:
                try:
                    self._admit(engine, group)
                except ServingError as exc:
                    with self._condition:
                        group.fail(exc)
            with self._condition:
                names = tuple(group.pending if group.error else group.stopping)
                group.stopping.clear()
            for name in names:
                if name in engine:
                    event = engine.cancel(name)
                    with self._condition:
                        group.push(event, self.limits)
            with self._condition:
                # Cancellation can race the loop above. Keep the group alive
                # until every name it owns has actually left the engine.
                if group.complete and not any(name in engine for name in group.names):
                    self._release(group)
                self._condition.notify_all()

    def _loop(self, engine):
        snapshot = engine.snapshot()
        with self._condition:
            self.vocab = engine.vocab
            self.context = engine.context
            bank = engine.adapter_bank
            self._bank = weakref.ref(bank) if bank is not None else None
            self._geometry = engine.cache.geometry
            self._pages = engine.scheduler.capacity
            self._max_batch = engine.limits.max_batch
            self._snapshot = snapshot
            self._ready = True
            self._condition.notify_all()
        while batches := self._runnable():
            self._controls(engine, batches)
            events = engine.step() if engine.pending else ()
            snapshot = engine.snapshot()
            with self._condition:
                self._snapshot = snapshot
                for event in events:
                    group = self._by_name[event.name]
                    group.push(event, self.limits)
                    if not group.pending:
                        self._release(group)
                self._publishing = False
                self._condition.notify_all()

    def _entry(self, factory):
        failure = None
        try:
            with factory() as engine:
                check(isinstance(engine, Engine) and not engine.pending and not engine.closed,
                      "factory must yield a fresh engine")
                self._loop(engine)
        except BaseException as exc:
            failure = _detached(exc)
        finally:
            with self._condition:
                if self._groups and failure is None:
                    failure = BackendFailure("engine exited with pending requests")
                self._failure = failure
                self._closing = self._closed = True
                self._publishing = False
                for group in tuple(self._groups):
                    group.fail(failure)
                    self._release(group)
                self._condition.notify_all()

    def __enter__(self):
        with self._condition:
            self._ensure()
        return self

    def __exit__(self, *exc):
        self.close()
