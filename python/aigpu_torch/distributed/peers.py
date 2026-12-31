# SPDX-License-Identifier: Apache-2.0
"""Match torch.distributed tagged messages without using collective sequence numbers."""

from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import threading
import time

import torch.distributed as dist

from .channel import Channel, Request, Route, Transfer
from .settings import check, milliseconds, number
from .tensors import Binding, single


@dataclass(frozen=True, slots=True)
class PeerTrace:
    sequence: int
    source: int | None
    target: int
    tag: int
    sending: bool
    tensor_bytes: int
    elapsed_ns: int
    traffic_bytes: int
    success: bool


class Peers:
    """Coordinate bounded directional channels using rendezvous metadata.

    Submit sends directly to the appropriate channel. A separate matcher
    assigns incoming messages to receives in posting order. It takes one
    snapshot of each offer counter per pass so a newly published send
    cannot bypass an earlier compatible wildcard receive.
    """

    def __init__(self, store, progress):
        self.progress = progress
        self.settings = progress.settings
        self.rank = progress.session.rank
        self.size = progress.session.size
        self.cancelled = threading.Event()
        self.store = None
        if store is not None:
            check(isinstance(store, dist.Store), "expected a PyTorch Store for peer traffic")
            self.store = dist.PrefixStore(f"b2/peers/v1/{progress.session.epoch}", store)
        self._cv = threading.Condition()
        self._closing = threading.Lock()
        self._timeout_ms = milliseconds(self.settings.timeout)
        self._closed = self._stopping = self._matching = False
        self._next = self._pending = self._completed = self._failed = self._traffic = 0
        self._publishing = 0
        self._incoming = deque()
        self._history = deque(maxlen=self.settings.history)
        self._channels = {}
        self._cursor = 0
        self._worker = None
        self._matcher = ThreadPoolExecutor(max_workers=1, thread_name_prefix="b2-match")

    def stats(self):
        self.progress.check_process()
        with self._cv:
            return dict(submitted=self._next, completed=self._completed, pending=self._pending,
                        failed=self._failed, traffic_bytes=self._traffic, channels=len(self._channels),
                        aborted=self.cancelled.is_set(), closed=self._closed)

    def history(self):
        self.progress.check_process()
        with self._cv:
            return tuple(self._history)

    def set_timeout(self, duration):
        self.progress.check_process()
        with self._cv:
            self._timeout_ms = milliseconds(duration)

    def _outside_worker(self):
        current = threading.current_thread()
        if (current is self._worker or any(c.thread is current for c in self._channels.values())):
            raise RuntimeError("cannot submit, wait or shut down from a peer callback")

    def check_caller(self):
        self.progress.check_process()
        with self._cv:
            self._outside_worker()

    def check_active(self):
        if self.cancelled.is_set():
            raise RuntimeError("point-to-point operations aborted")

    def _assign(self, route, request):
        key = (route, request.work.sending)
        channel = self._channels.get(key)
        if channel is None:
            if len(self._channels) >= self.settings.peer_channels:
                raise RuntimeError("point-to-point channel limit exceeded")
            channel = Channel(self, *key)
            self._channels[key] = channel
        channel.submit(request)

    def submit(self, tensors, peer, tag, sending):
        self.progress.check_process()
        check(self.store is not None, "independent transfers require a rendezvous Store")
        check(self.settings.peer_channels, "point-to-point transfers disabled")
        if sending or peer is not None:
            number(peer, "peer rank", 0, self.size - 1)
        number(tag, "message tag", 0, (1 << 31) - 1)
        buffer = Binding.open(single(tensors, "transfer tensor"))
        if not sending:
            buffer.write_span()
        if buffer.nbytes > self.settings.tensor_bytes:
            raise MemoryError("point-to-point tensor exceeds transfer budget")
        with self._cv:
            self._outside_worker()
            self.check_active()
            if self._closed or self._stopping:
                raise RuntimeError("process group shutting down")
            if self._pending >= self.settings.pending:
                raise RuntimeError("point-to-point submission queue full")
            start = time.monotonic_ns()
            source, target = (self.rank, peer) if sending else (peer, self.rank)
            work = Transfer(self._next, sending, source, target, tag)
            request = Request(work, buffer, start, start + self._timeout_ms * 1_000_000)
            if sending:
                self._assign(Route(self.rank, peer, tag), request)
            else:
                if not self._matching:
                    self._matcher.submit(self._match)
                    self._matching = True
                self._incoming.append(request)
                self._cv.notify_all()
            self._next += 1
            self._pending += 1
            return work

    def _read_offer(self, route):
        key = route.count
        if not self.store.check([key]):
            return 0
        raw = self.store.get(key)
        check(0 < len(raw) <= 20 and raw.isdigit(), "invalid peer offer counter")
        return int(raw)

    def _find(self, request, snapshot):
        self.check_active()
        request.remaining_ms()
        source = request.work._origin
        if source is None:
            candidates = ((self._cursor + i) % self.size for i in range(self.size))
        else:
            candidates = (source,)
        for origin in candidates:
            route = Route(origin, self.rank, request.work.tag)
            if route not in snapshot:
                # Read once for the whole pass, including unsuccessful
                # probes. A sender only advances the counter in FIFO order.
                snapshot[route] = self._read_offer(route)
            with self._cv:
                channel = self._channels.get((route, False))
                count = 0 if channel is None else channel.submitted
                if snapshot[route] > count:
                    check(snapshot[route] == count + 1, "skipped peer message")
                    request.remaining_ms()
                    self.check_active()
                    self._assign(route, request)
                    self._cursor = (origin + 1) % self.size
                    return True
        return False

    def _match(self):
        self._worker = threading.current_thread()
        while True:
            with self._cv:
                if not self._incoming:
                    self._matching = False
                    return
                batch, self._incoming = self._incoming, deque()
            snapshot = {}
            unmatched = deque()
            for request in batch:
                try:
                    if not self._find(request, snapshot):
                        unmatched.append(request)
                except BaseException as exc:
                    error = exc if isinstance(exc, Exception) else RuntimeError(str(exc))
                    self.finished(request, request.work._origin, [], error, 0)
            if unmatched:
                with self._cv:
                    added = bool(self._incoming)
                    unmatched.extend(self._incoming)
                    self._incoming = unmatched
                    if not added and not self.cancelled.is_set():
                        # The Store has no wait-any operation. This wait
                        # also wakes for newly posted requests or abort.
                        self._cv.wait(.005)

    def finished(self, request, source, output, error, traffic):
        if error is not None:
            self.progress.abort()
        work = request.work
        work._origin = source
        trace = PeerTrace(work.sequence, source, work.target, work.tag, work.sending,
                          request.buffer.nbytes, time.monotonic_ns() - request.start_ns,
                          traffic, error is None)
        with self._cv:
            self._history.append(trace)
            self._traffic += traffic
            self._completed += int(error is None)
            self._failed += int(error is not None)
            # Release submission capacity before making completion
            # visible. Draining still waits for future callbacks.
            self._pending -= 1
            self._publishing += 1
        try:
            work._complete(output, error)
        finally:
            with self._cv:
                self._publishing -= 1
                self._cv.notify_all()

    def abort(self):
        self.progress.check_process()
        with self._cv:
            if self._closed or self.cancelled.is_set():
                return
            self.cancelled.set()
            channels = tuple(self._channels.values())
            self._cv.notify_all()
        for channel in channels:
            channel.abort()

    def drain(self):
        self.progress.check_process()
        with self._cv:
            self._outside_worker()
            self._cv.wait_for(lambda: self._pending == self._publishing == 0)

    def shutdown(self):
        self.progress.check_process()
        with self._cv:
            self._outside_worker()
            self._stopping = True
        with self._closing:
            if self._closed:
                return
            self.drain()
            self._matcher.shutdown(wait=True)
            for channel in self._channels.values():
                channel.shutdown()
            with self._cv:
                self._closed = True
