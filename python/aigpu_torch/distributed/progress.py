# SPDX-License-Identifier: Apache-2.0
"""FIFO rank progress and the PyTorch Work interface."""

from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import timedelta
import os
import threading
import time

import aigpu_ccl as ccl
import torch
import torch.distributed as dist

from .exchange import Exchange
from .settings import Settings, Trace, check, milliseconds


class Work(dist.Work):
    """One asynchronous command. A wait timeout leaves execution running."""

    def __init__(self, sequence):
        super().__init__()
        self.sequence = sequence
        self._done = threading.Event()
        self._future = torch.futures.Future()
        self._values = []
        self._error = None

    def _complete(self, values, error):
        self._values = values
        self._error = error
        # A then callback may call wait() on this very command.
        self._done.set()
        if error is not None:
            self._future.set_exception(error)
        else:
            self._future.set_result(values)

    def is_completed(self):
        return self._done.is_set()

    def is_success(self):
        return self.is_completed() and self._error is None

    def exception(self):
        return self._error if self.is_completed() else None

    def wait(self, timeout=None):
        duration = None
        if timeout is not None and timeout != timedelta():
            duration = milliseconds(timeout) / 1000.
        if not self._done.wait(duration):
            raise TimeoutError(f"PyTorch collective {self.sequence} is still pending")
        if self._error is not None:
            raise self._error
        return True

    def result(self):
        self.wait()
        return list(self._values)

    def synchronize(self):
        self.wait()

    def block_current_stream(self):
        self.wait()

    def get_future(self):
        return self._future


class Progress:
    """Serialize all group traffic on one thread and drain on shutdown."""

    def __init__(self, session, settings):
        self.settings = settings
        self.session = session
        self._pid = os.getpid()
        self._worker = None
        self._peers = None
        self._lock = threading.Lock()
        self._closing = threading.Lock()
        self._aborted = False
        self._closed = False
        self._stopping = False
        self._next = 0
        self._completed = self._failed = self._traffic = self._inflight = 0
        self._history = deque(maxlen=settings.history)
        self._timeout = milliseconds(settings.timeout)
        self._group = ccl.Group(session, cache_entries=settings.cache_entries,
                                manifest_bytes=settings.manifest_bytes)
        try:
            self._executor = ThreadPoolExecutor(max_workers=1,
                                                thread_name_prefix=f"aigpu-ccl-{session.rank}")
        except BaseException:
            self._group.close()
            raise

    def check_process(self):
        if os.getpid() != self._pid:
            raise RuntimeError("a B2 collective rank cannot cross fork")

    def attach_peers(self, peers):
        check(self._peers is None, "duplicate peer matcher")
        self._peers = peers

    def check_caller(self):
        self.check_process()
        if threading.current_thread() is self._worker:
            raise RuntimeError("recursive submission from the progress thread")

    def set_timeout(self, duration):
        self.check_process()
        with self._lock:
            self._timeout = milliseconds(duration)

    def stats(self):
        self.check_process()
        with self._lock:
            return dict(rank=self.session.rank, size=self.session.size,
                        submitted=self._next, pending=self._inflight, completed=self._completed,
                        failed=self._failed, traffic_bytes=self._traffic, aborted=self._aborted,
                        closed=self._closed, cache=asdict(self._group.cache))

    def history(self):
        self.check_process()
        with self._lock:
            return tuple(self._history)

    def submit(self, command, timeout):
        self.check_caller()
        command.validate(self.session.size, self.settings)
        with self._lock:
            if self._aborted or self._closed or self._stopping:
                raise RuntimeError("B2 process group is closed or aborted")
            if self._inflight >= self.settings.pending:
                raise RuntimeError("B2 collective submission queue full")
            duration = self._timeout if timeout is None or timeout < timedelta() else milliseconds(timeout)
            work = Work(self._next)
            self._executor.submit(self._execute, work, command, duration, time.monotonic_ns())
            self._next += 1
            self._inflight += 1
            return work

    def _execute(self, work, command, duration, enqueued):
        self._worker = threading.current_thread()
        begin = time.monotonic_ns()
        exchange = Exchange(self._group, self.settings, work.sequence, duration)
        error = None
        result = []
        try:
            with self._lock:
                if self._aborted:
                    raise RuntimeError("B2 process group aborted")
            result = exchange.execute(command)
        except BaseException as exc:
            error = exc if isinstance(exc, Exception) else RuntimeError(str(exc))
            self.abort()
        end = time.monotonic_ns()
        trace = Trace(work.sequence, command.operation, end - begin, begin - enqueued,
                      command.read_bytes, 0 if error else command.write_bytes, exchange.traffic,
                      exchange.rounds, exchange.gathered, error is None)
        with self._lock:
            self._history.append(trace)
            self._inflight -= 1
            self._completed += int(error is None)
            self._failed += int(error is not None)
            self._traffic += exchange.traffic
        work._complete(result, error)

    def abort(self):
        self.check_process()
        with self._lock:
            if not self._closed and not self._aborted:
                self._aborted = True
                try:
                    self.session.abort()
                except ccl.CollectiveError:
                    # A failed rank or previously closed peer can already
                    # have transitioned the communicator to terminal.
                    pass
        if self._peers is not None:
            self._peers.abort()

    def drain(self):
        self.check_process()
        if threading.current_thread() is self._worker:
            raise RuntimeError("cannot drain from a progress callback")
        with self._lock:
            if self._closed:
                return
            if self._stopping:
                raise RuntimeError("B2 process group is shutting down")
            fence = self._executor.submit(lambda: None)
        fence.result()

    def shutdown(self):
        self.check_process()
        if threading.current_thread() is self._worker:
            raise RuntimeError("cannot shut down from a progress callback")
        if self._peers is not None:
            self._peers.shutdown()
        with self._closing:
            with self._lock:
                if self._closed:
                    return
                self._stopping = True
            self._executor.shutdown(wait=True)
            with self._lock:
                self._closed = True
                try:
                    self._group.close()
                finally:
                    self.session.close()
