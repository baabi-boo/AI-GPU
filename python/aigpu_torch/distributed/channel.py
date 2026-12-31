# SPDX-License-Identifier: Apache-2.0
"""One FIFO stream of tagged sends or receives over a two-rank CCL group."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import timedelta
import json
import threading
import time

import aigpu_ccl as ccl
import torch
import torch.distributed as dist

from .exchange import Exchange, _raw, _tensor
from .progress import Work
from .rendezvous import connect
from .settings import check
from .tensors import Binding


@dataclass(frozen=True, slots=True)
class Route:
    source: int
    target: int
    tag: int

    @property
    def name(self):
        return f"{self.source}/{self.target}/{self.tag}"

    @property
    def count(self):
        return f"offers/{self.name}"


class Transfer(Work):
    """Work returned to PyTorch for both explicit and wildcard sources."""

    def __init__(self, sequence, sending, source, target, tag):
        super().__init__(sequence)
        self.sending = sending
        self.target = target
        self.tag = tag
        self._origin = source

    def _source_rank(self):
        self.wait()
        if self.sending:
            raise RuntimeError("a send does not return a source rank")
        return self._origin

    def source_rank(self):
        return self._source_rank()


@dataclass(slots=True)
class Request:
    work: Transfer
    buffer: Binding
    start_ns: int
    deadline: int

    def remaining_ms(self):
        remaining = self.deadline - time.monotonic_ns()
        if remaining <= 0:
            raise TimeoutError(f"peer transfer {self.work.sequence} timed out")
        return (remaining + 999_999) // 1_000_000


class Channel:
    """A sender and receiver use the same prefix and opposite local ranks.

    Each direction and tag has separate progress and sequence state. No
    other rank participates in the pair's metadata or tensor rounds.
    """

    def __init__(self, owner, route, sending):
        self.owner = owner
        self.route = route
        self.sending = sending
        self.thread = None
        self._lock = threading.Lock()
        self._group = None
        self._ordinal = 0
        self._pool = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="b2-send" if sending else "b2-recv")

    @property
    def submitted(self):
        return self._ordinal

    def submit(self, request):
        # Serialized by the owner's admission lock, including for self-send.
        self._pool.submit(self._execute, request, self._ordinal)
        self._ordinal += 1

    def _open(self, request):
        if self._group is not None:
            return self._group
        store = dist.PrefixStore(f"sockets/{self.route.name}", self.owner.store)
        settings = replace(self.owner.settings, timeout=timedelta(milliseconds=request.remaining_ms()))
        session = connect(store, 0 if self.sending else 1, 2, settings,
                          cancel=self.owner.cancelled)
        try:
            with self._lock:
                self.owner.check_active()
                # Only one route uses this group. Bound its shape cache
                # separately to avoid reserving a full collective cache
                # for each sender, destination and tag.
                self._group = ccl.Group(session, cache_entries=min(2, settings.cache_entries),
                                        manifest_bytes=settings.manifest_bytes)
                return self._group
        except BaseException:
            session.close()
            raise

    @torch.no_grad()
    def _communicate(self, exchange, request, ordinal):
        buffer = request.buffer
        route = self.route
        data = buffer.read() if self.sending else None
        header = json.dumps([1, route.source, route.target, route.tag, ordinal, buffer.signature],
                            separators=(",", ":")).encode("ascii")
        replies = exchange.agreement(header)
        check(len(replies) == 2 and all(reply == header for reply in replies),
              "point-to-point shape, dtype, route or ordinal mismatch")
        if buffer.elements:
            raw = exchange.transfer(exchange.group.send_receive, _raw(data), 0, 1)
        else:
            raw = None
        if not self.sending:
            value = buffer.prepare(_tensor(raw, buffer.dtype))
        buffer.check_live()
        self.owner.check_active()
        exchange.record(exchange.group.session.barrier(call=exchange.call()))
        if self.sending:
            return []
        buffer.value.copy_(value)
        return [buffer.value]

    def _execute(self, request, ordinal):
        self.thread = threading.current_thread()
        exchange = None
        error = None
        output = []
        try:
            self.owner.check_active()
            request.remaining_ms()
            if self.sending:
                # One monotonic counter per route, never tensor bytes in
                # the Store. Do not advertise n+1 before n has completed.
                self.owner.store.set(self.route.count, str(ordinal + 1))
            group = self._open(request)
            exchange = Exchange(group, self.owner.settings, ordinal, request.remaining_ms())
            output = self._communicate(exchange, request, ordinal)
        except BaseException as exc:
            error = exc if isinstance(exc, Exception) else RuntimeError(str(exc))
        self.owner.finished(request, self.route.source, output, error,
                            0 if exchange is None else exchange.traffic)

    def abort(self):
        with self._lock:
            if self._group is not None:
                try:
                    self._group.session.abort()
                except ccl.CollectiveError:
                    # A closed peer or failed round can terminate the
                    # pair before group-wide cancellation reaches it.
                    pass

    def shutdown(self):
        self._pool.shutdown(wait=True)
        with self._lock:
            if self._group is not None:
                try:
                    self._group.close()
                finally:
                    self._group.session.close()
                    self._group = None
