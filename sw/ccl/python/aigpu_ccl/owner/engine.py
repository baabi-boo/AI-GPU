# SPDX-License-Identifier: Apache-2.0
"""Streaming owner scans with explicit transaction and backend lifetimes."""

from __future__ import annotations

from contextlib import contextmanager
import ctypes as ct
import os
import threading
import weakref

import numpy as np

from .._abi import CollectiveError, Handle, Status
from .._util import instance, integer
from . import _native
from .records import Limits, Plan, Progress, Receipt, Result, Shape


def _check_pid(pid):
    if os.getpid() != pid:
        raise RuntimeError("open a separate owner engine in each process")


def _retire(pid, api, handle):
    if os.getpid() == pid:
        return api.Close(handle)
    return None


def _filters(shape, offsets, exclusions):
    if offsets is None and exclusions is None and not shape.exclusions:
        return None, None, 0
    fields = (("offsets", offsets, np.uint64, shape.queries + 1),
              ("exclusions", exclusions, np.uint32, shape.exclusions))
    for name, field, kind, length in fields:
        if type(field) is not np.ndarray or field.dtype != kind or field.dtype.metadata:
            raise TypeError(f"{name} must use dtype {np.dtype(kind)}")
        if field.shape != (length,) or not field.flags.c_contiguous or not field.flags.aligned:
            raise ValueError(f"{name} must be an aligned contiguous vector of length {length}")
    return offsets.ctypes.data, exclusions.ctypes.data, offsets.size


class _Unique:
    __slots__ = ("__weakref__",)

    def __new__(cls, *args, **kwargs):
        raise TypeError(f"{cls.__name__} requires an explicit factory")

    def __copy__(self):
        raise TypeError(f"{type(self).__name__} cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError(f"{type(self).__name__} cannot be copied")

    def __reduce__(self):
        raise TypeError(f"{type(self).__name__} is process-local")

    def __enter__(self):
        if self.closed:
            raise CollectiveError(Status.INVALID_HANDLE, f"{type(self).__name__} closed")
        return self

    def __exit__(self, *args):
        self.close()


class Engine(_Unique):
    """An explicit backend with at most one live Scan. Calls are synchronous."""

    __slots__ = ("_api", "_handle", "_backend", "_threads", "_limits", "_image", "_pid",
                 "_lock", "_finalizer", "_active")

    @classmethod
    def host(cls, library, *, limits=Limits(device_bytes=0)):
        instance(limits, Limits, "limits")
        if limits.device_bytes:
            raise ValueError("use zero device bytes for the host engine")
        return cls._open(library, _native.HOST, None, 1, limits)

    @classmethod
    def simx(cls, library, image, *, block_threads=1, limits=Limits()):
        instance(limits, Limits, "limits")
        threads = integer(block_threads, "block_threads", 1024, 1)
        if not limits.device_bytes:
            raise ValueError("a SimX engine requires a device array budget")
        return cls._open(library, _native.SIMX, _native.image(image), threads, limits)

    @classmethod
    def _open(cls, library, backend, image, threads, limits):
        api = _native.library(library)
        options = api.query(_native.Options, api.Defaults, backend)
        options.products = limits.products
        options.host_bytes = limits.host_bytes
        options.device_bytes = limits.device_bytes
        options.block_threads = threads
        options.image = None if image is None else os.fsencode(image)
        obj = object.__new__(cls)
        obj._pid = os.getpid()
        obj._lock = threading.RLock()
        obj._backend = "host" if backend == _native.HOST else "simx"
        obj._image = image
        obj._threads = threads
        obj._limits = limits
        obj._api = api
        obj._active = None
        handle = api.query(Handle, api.Open, ct.byref(options)).value
        try:
            obj._handle = handle
            obj._finalizer = weakref.finalize(obj, _retire, obj._pid, api, handle)
        except BaseException:
            api.Close(handle)
            raise
        return obj

    @property
    def backend(self):
        return self._backend

    @property
    def block_threads(self):
        return self._threads

    @property
    def image(self):
        return self._image

    @property
    def library(self):
        return self._api.path

    @property
    def limits(self):
        return self._limits

    @property
    def typed(self):
        """Whether the library exports the optional typed input API.

        A SimX session also needs an image supporting these inputs.
        """
        return self._api.typed

    @property
    def closed(self):
        return os.getpid() != self._pid or not self._finalizer.alive

    @contextmanager
    def _access(self, token=None):
        _check_pid(self._pid)
        with self._lock:
            if self.closed or (token is not None and self._active != token):
                raise CollectiveError(Status.INVALID_HANDLE, "owner engine or scan closed")
            yield self._api, self._handle

    def close(self):
        _check_pid(self._pid)
        with self._lock:
            result = self._finalizer()
            self._active = None
            if result is not None:
                self._api.check(result)

    def estimate(self, shape):
        """Check dimensions and limits before taking a query snapshot."""
        spec = instance(shape, Shape, "shape")._pack()
        with self._access() as (api, handle):
            return self._estimate(api, handle, spec, shape.encoding)

    @staticmethod
    def _estimate(api, handle, spec, encoding):
        if not encoding.compact:
            return Plan._read(api.query(_native.Plan, api.Estimate, handle, ct.byref(spec)))
        if not api.typed:
            raise CollectiveError(Status.UNSUPPORTED, "owner library lacks typed input support")
        return Plan._read(api.query(_native.Plan, api.EstimateTyped, handle, ct.byref(spec),
                                    *encoding.codes))

    def _cancel(self, token):
        if os.getpid() == self._pid:
            with self._lock:
                if self._active == token:
                    self._api.check(self._api.Cancel(self._handle, token))
                    self._active = None

    def begin(self, shape, queries, *, offsets=None, exclusions=None):
        """Snapshot a C-contiguous query matrix in the requested encoding.

        Offsets and exclusions use uint64 and uint32 respectively.
        """
        spec = instance(shape, Shape, "shape")._pack()
        encoding = shape.encoding
        encoding.check_queries(queries, (shape.queries, shape.width))
        bounds, rows, count = _filters(shape, offsets, exclusions)
        with self._access() as (api, handle):
            plan = self._estimate(api, handle, spec, encoding)
            if encoding.compact:
                data = _native.TypedInput(queries.ctypes.data, bounds, rows, queries.nbytes, count,
                                          shape.exclusions)
                token = api.query(Handle, api.BeginTyped, handle, ct.byref(spec), *encoding.codes,
                                  ct.byref(data)).value
            else:
                data = _native.Input(queries.ctypes.data, bounds, rows, queries.size, count,
                                     shape.exclusions)
                token = api.query(Handle, api.Begin, handle, ct.byref(spec), ct.byref(data)).value
            try:
                self._active = token
                return Scan._adopt(self, shape, plan, token)
            except BaseException:
                self._cancel(token)
                raise


class Scan(_Unique):
    """One cursor. Context exit cancels an incompletely consumed scan."""

    __slots__ = ("_engine", "_token", "_shape", "_plan", "_finalizer")

    @classmethod
    def _adopt(cls, engine, shape, plan, token):
        obj = object.__new__(cls)
        obj._engine = engine
        obj._token = token
        obj._shape = shape
        obj._plan = plan
        obj._finalizer = weakref.finalize(obj, engine._cancel, token)
        return obj

    @property
    def closed(self):
        return self._engine.closed or not self._finalizer.alive

    @property
    def plan(self):
        return self._plan

    @property
    def shape(self):
        return self._shape

    def close(self):
        _check_pid(self._engine._pid)
        with self._engine._lock:
            self._finalizer()

    def inspect(self):
        with self._engine._access(self._token) as (api, handle):
            info = api.query(_native.Progress, api.Inspect, handle, self._token)
            return Progress(info.next, info.remaining, info.pushes, bool(info.aborted))

    def push(self, first, tile):
        """Submit one nonempty consecutive row-major tile without conversion."""
        row = integer(first, "first", self._shape.rows - 1)
        encoding = self._shape.encoding
        encoding.check_table(tile)
        if tile.ndim != 2 or tile.shape[1] != self._shape.width:
            raise ValueError("tile must be a matrix matching the query width")
        rows = integer(tile.shape[0], "tile rows", self._plan.maximum_tile, 1)
        with self._engine._access(self._token) as (api, handle):
            if encoding.compact:
                api.check(api.PushTyped(handle, self._token, row, rows, encoding.codes[1],
                                        tile.ctypes.data, tile.nbytes))
            else:
                api.check(api.Push(handle, self._token, row, rows, tile.ctypes.data, tile.size))

    def finish(self):
        """Validate all candidates, release scratch storage and return a private result."""
        with self._engine._access(self._token) as (api, handle):
            entries = np.empty((self._shape.queries, self._plan.capacity), dtype=_native.PAIR)
            receipt = api.query(_native.Receipt, api.Finish, handle, self._token,
                                entries.ctypes.data, entries.size)
            self._engine._active = None
            self._finalizer.detach()
            return Result(entries, Receipt._read(receipt))
