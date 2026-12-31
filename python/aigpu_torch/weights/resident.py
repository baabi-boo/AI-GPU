# SPDX-License-Identifier: Apache-2.0
"""Ownership of packed matrix copies on the B2 kernel session's worker."""

from __future__ import annotations

from dataclasses import dataclass, field
import threading

from ..kernels.execution import U64, check, require
from ..kernels.session import Footprint, Session
from . import abi
from .image import Image, Layout, _call


@dataclass(frozen=True, slots=True)
class CacheInfo:
    images: int
    bytes: int
    successful_calls: int
    avoided_bytes: int


@dataclass(frozen=True, slots=True, eq=False)
class Resident:
    """Capability for exactly one session's frozen weight. Keep live through backward."""

    session: Session = field(repr=False)
    layout: Layout
    sha256: str
    _released: threading.Event = field(default_factory=threading.Event, init=False, repr=False)

    @property
    def closed(self):
        return self.session.closed or self._released.is_set()

    def close(self):
        """Idempotent, and ordered with in-flight operations on this session."""
        if self.closed:
            return
        try:
            _call(self.session, _release, self)
        except RuntimeError:
            if not self.session.closed:
                raise

    def __enter__(self):
        require(not self.closed, "packed weight is closed")
        _call(self.session, _check, self)
        return self

    def __exit__(self, *_):
        self.close()

    def __copy__(self):
        raise TypeError("a resident weight cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("a resident weight cannot be copied")

    def __reduce__(self):
        raise TypeError("save the weight image rather than the resident handle")


@dataclass(slots=True)
class _Entry:
    token: int
    nbytes: int
    uses: int = 0


class _Catalog:
    def __init__(self, ctx):
        self._ctx = ctx
        self.library = ctx.extension(abi.Library)
        self._entries = {}
        self._calls = 0
        self._avoided = 0

    def identify(self, weight):
        entry = self._entries.get(weight)
        require(entry is not None and not weight._released.is_set(),
                "packed weight is closed or belongs to another session")
        return entry

    def insert(self, session, image):
        image._verify(self._ctx)
        size = len(image.data)
        # Host mode copies the immutable source into a retained vector.
        # Native mode transfers it into the device's resident pool.
        device = self._ctx.native is not None
        self._ctx.admit(Footprint(size, 0, 0 if device else size, size if device else 0))
        lease = Resident(session, image.layout, image.sha256)
        token = U64()
        self.library("load", image.data, size, token)
        require(token.value, "native packed weight load returned an empty token")
        try:
            self._entries[lease] = _Entry(token.value, size)
        except BaseException:
            self.library("release", token.value)
            raise
        self._ctx.resident_bytes += size
        return lease

    def release(self, weight):
        if weight._released.is_set():
            return
        entry = self.identify(weight)
        self.library("release", entry.token)
        self._ctx.resident_bytes -= entry.nbytes
        del self._entries[weight]
        weight._released.set()

    def run(self, weight, descriptor, arrays):
        entry = self.identify(weight)
        self.library("project", entry.token, descriptor, arrays)
        if entry.uses:
            self._avoided += entry.nbytes
        entry.uses += 1
        self._calls += 1

    def info(self):
        return CacheInfo(len(self._entries), self._ctx.resident_bytes, self._calls, self._avoided)

    def native_info(self):
        result = abi.Cache()
        self.library("cache", result)
        return CacheInfo(result.images, result.bytes, result.successful_calls, result.avoided_bytes)

    def close(self):
        errors = []
        for lease in tuple(self._entries):
            try:
                self.release(lease)
            except Exception as exc:
                errors.append(exc)
        self._entries.clear()
        self._ctx = None
        if errors:
            raise ExceptionGroup("failed to release packed weights", errors)


def _check(ctx, weight):
    ctx.extension(_Catalog).identify(weight)


def _release(ctx, weight):
    ctx.extension(_Catalog).release(weight)


def _load(ctx, session, image):
    return ctx.extension(_Catalog).insert(session, image)


def load(session, image):
    """Create an independent immutable copy on a session."""
    check(type(image) is Image, "expected a packed Image")
    return _call(session, _load, session, image)


def cache_info(session, *, backend=False):
    """Query per-session use, or the C backend (process-wide in host mode)."""
    check(type(backend) is bool, "backend must be boolean")

    def read(ctx):
        catalog = ctx.extension(_Catalog)
        return catalog.native_info() if backend else catalog.info()

    return _call(session, read)
