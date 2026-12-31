# SPDX-License-Identifier: Apache-2.0
"""Thread-local diagnostics and ownership for a single explicitly loaded DSO."""

from __future__ import annotations

from contextlib import contextmanager
import ctypes as ct
from dataclasses import dataclass
from enum import IntEnum
from itertools import islice
import operator
import os
from pathlib import Path
import re
import sys
import threading
import weakref

from . import _abi as a
from ._prototypes import bind

MAX_SIZE = (1 << 64) - 1


class Status(IntEnum):
    SUCCESS = 0
    PENDING = 1
    TIMEOUT = 2
    INVALID_ARGUMENT = 3
    OUT_OF_RANGE = 4
    INVALID_HANDLE = 5
    WRONG_CONTEXT = 6
    OUT_OF_MEMORY = 7
    QUEUE_FULL = 8
    BUSY = 9
    CLOSED = 10
    RETIRED = 11
    CANCELLED = 12
    DEPENDENCY_FAILED = 13
    WOULD_DEADLOCK = 14
    CALLBACK_FAILED = 15
    NOT_SUPPORTED = 16
    IO_ERROR = 17
    BACKEND_ERROR = 18
    MALFORMED_DATA = 19
    INTERNAL_ERROR = 20
    UNMAPPED = 21
    ACCESS_DENIED = 22


@dataclass(frozen=True)
class Progress:
    """Negative errno and confirmed prefix on synchronous driver failures."""

    driver_errno: int
    completed: int
    guard: int


class DriverError(RuntimeError):
    """Captures diagnostics before any later operation can replace them."""

    def __init__(self, operation, status, detail, progress=None):
        self.operation = operation
        self.status = Status(status)
        self.detail = detail
        self.progress = progress
        super().__init__(f"{operation} failed ({self.status.name}): {detail}")


def number(value, label, maximum=MAX_SIZE, minimum=0):
    """Validate before ctypes can truncate the integer or reinterpret its sign."""
    if isinstance(value, bool) or getattr(getattr(value, "dtype", None), "kind", None) == "b":
        raise TypeError(f"{label} must be an integer")
    try:
        result = operator.index(value)
    except TypeError:
        raise TypeError(f"{label} must be an integer") from None
    if not minimum <= result <= maximum:
        raise ValueError(f"{label} must be in [{minimum}, {maximum}]")
    return result


def flag(value, label):
    if type(value) is not bool:
        raise TypeError(f"{label} must be a bool")
    return int(value)


def checked(value, kind):
    if not isinstance(value, kind):
        raise TypeError(f"expected {kind.__name__}, got {type(value).__name__}")
    return value


def optional(value, kind):
    return None if value is None else checked(value, kind)._record()


def bounded(values, limit):
    result = tuple(islice(iter(values), limit + 1))
    if len(result) > limit:
        raise ValueError(f"at most {limit} entries are supported")
    return result


def payload(data, *, maximum=MAX_SIZE):
    """Make one contiguous byte copy so writes cannot race a resized buffer."""
    if type(data) is bytes:
        number(len(data), "bytes", maximum)
        return data
    view = memoryview(data)
    try:
        if not view.c_contiguous:
            raise ValueError("a C-contiguous buffer is required")
        # Admit only plain scalar PEP 3118 codes. ctypes uses z/Z for
        # string pointers, distinct from complex Zf/Zd/Zg formats.
        if not re.fullmatch(r"[@=<>!^]?(?:[?cbBhHiIlLqQnNefdg]|Z[fdg])", view.format):
            raise TypeError("a byte or plain numeric buffer is required")
        number(view.nbytes, "bytes", maximum)
        return view.tobytes()
    finally:
        view.release()


def timeout(ns):
    return MAX_SIZE if ns is None else number(ns, "timeout_ns", (1 << 63) - 1)


class API:
    def __init__(self, path):
        if not sys.platform.startswith("linux") or ct.sizeof(a.Size) != 8 or ct.sizeof(ct.c_long) != 8:
            raise ImportError("software DRM requires Linux LP64")
        self.path = Path(path).expanduser().resolve(strict=True)
        self._lib = ct.CDLL(str(self.path))
        bind(self._lib)
        self._pid = os.getpid()

    def _check_process(self):
        if os.getpid() != self._pid:
            raise RuntimeError("runtime objects cannot be inherited across fork")

    def call(self, operation, *args):
        self._check_process()
        status = getattr(self._lib, "aigpu" + operation)(*args)
        if status:
            detail = (self._lib.aigpuLastError() or b"").decode("utf8", "replace")
            progress = None
            if operation.startswith("Drm"):
                p = self._lib.aigpuDrmLastFailure().contents
                if p.driver_errno:
                    progress = Progress(p.driver_errno, p.completed, p.guard)
            raise DriverError(operation, status, detail, progress)

    def query(self, record, operation, *args):
        value = record()
        self.call(operation, *args, ct.byref(value))
        return value

    def create(self, kind, operation, *args):
        handle = a.Handle()
        try:
            self.call(operation, *args, ct.byref(handle))
            return kind._adopt(self, handle.value)
        except BaseException:
            if handle.value:
                self._release(handle.value)
            raise

    def _release(self, handle):
        # Never reenter the parent's DSO from a fork child finalizer.
        if self._pid == os.getpid():
            self._lib.aigpuRelease(handle)


class Owned:
    """An independently closeable reference. A context manager releases it."""

    def __init__(self):
        raise TypeError(f"use a factory to create {type(self).__name__}")

    @classmethod
    def _adopt(cls, api, handle):
        obj = object.__new__(cls)
        obj._api = api
        obj._lock = threading.Lock()
        obj._id = handle
        obj._finalizer = weakref.finalize(obj, api._release, handle)
        return obj

    def __enter__(self):
        self._api._check_process()
        if self.closed:
            raise RuntimeError("object is closed")
        return self

    def __exit__(self, *args):
        self.close()

    def __copy__(self):
        return self.retain()

    def __deepcopy__(self, memo):
        raise TypeError("runtime ownership cannot be deep-copied")

    def __reduce__(self):
        raise TypeError("runtime handles cannot be serialized")

    @property
    def closed(self):
        self._api._check_process()
        with self._lock:
            return not self._id

    def close(self):
        self._api._check_process()
        with self._lock:
            if not self._id:
                return
            self._id = 0
        # Release outside the lock. It can wait for host workers.
        self._finalizer()

    def _retain(self, api):
        if self._api is not api:
            raise ValueError("objects belong to different runtime instances")
        api._check_process()
        with self._lock:
            if not self._id:
                raise RuntimeError("object is closed")
            api.call("Retain", self._id)
            return self._id

    def retain(self):
        handle = self._retain(self._api)
        try:
            return type(self)._adopt(self._api, handle)
        except BaseException:
            self._api._release(handle)
            raise

    @contextmanager
    def _pin(self, *others):
        """Hold temporary references even while another thread calls close."""
        pinned = []
        try:
            for obj in (self, *others):
                pinned.append(checked(obj, Owned)._retain(self._api))
            yield pinned
        finally:
            for handle in reversed(pinned):
                self._api._release(handle)

    def _call(self, name, *args):
        with self._pin() as (handle,):
            self._api.call(name, handle, *args)

    def _query(self, record, name, *args):
        with self._pin() as (handle,):
            return self._api.query(record, name, handle, *args)

    def _create(self, kind, name, *args):
        with self._pin() as (handle,):
            return self._api.create(kind, name, handle, *args)

    def _read_bytes(self, name):
        """Two-call extraction only on immutable owned objects."""
        with self._pin() as (handle,):
            length = self._api.query(a.Size, name, handle, None, 0).value
            storage = (a.U8 * length)()
            actual = self._api.query(a.Size, name, handle, storage, length).value
            if actual != length:
                raise RuntimeError("immutable record changed size")
            return bytes(storage)
