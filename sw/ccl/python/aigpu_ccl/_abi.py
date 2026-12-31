# SPDX-License-Identifier: Apache-2.0
"""Versioned CCL host ABI. Loading always requires an explicit library path."""

from __future__ import annotations

from contextlib import contextmanager
import ctypes as ct
from enum import IntEnum
from functools import lru_cache
import os
from pathlib import Path
import threading
import weakref

VERSION = 1
MAX_RANKS = 128
MAX_DIMENSIONS = 8
EVERY_RANK = (1 << 32) - 1
MAX_SIZE = ct.c_size_t(-1).value
U32 = ct.c_uint32
U64 = ct.c_uint64
Size = ct.c_size_t
Address = ct.c_void_p
Pointer = ct.POINTER
Handle = U64


class Status(IntEnum):
    OK = 0
    INVALID_ARGUMENT = 1
    INVALID_RANK = 2
    INVALID_SHAPE = 3
    OVERFLOW = 4
    UNSUPPORTED = 5
    RESOURCE_LIMIT = 6
    DISCONNECTED = 7
    NON_FINITE = 8
    INVALID_ORDER = 9
    CORRUPT_MESSAGE = 10
    TRANSPORT_ERROR = 11
    TIMEOUT = 12
    ABORTED = 13
    INTERNAL_ERROR = 14
    INVALID_HANDLE = 15
    NO_MEMORY = 16


class CollectiveError(RuntimeError):
    """The C API reported a failure. Its thread-local detail is captured here."""

    def __init__(self, status, detail):
        self.status = Status(status)
        self.detail = detail
        super().__init__(f"{self.status.name.lower()}: {detail}")


def _fields(type_, names):
    return [(name, type_) for name in names.split()]


class Endpoint(ct.Structure):
    _fields_ = _fields(U32, "host device die partition")


class Profile(ct.Structure):
    _fields_ = _fields(U32, "fabric latency_ns bytes_per_us")


class Link(ct.Structure):
    _fields_ = [("source", U32), ("destination", U32), ("profile", Profile),
                ("port", U32), ("contention", U32)]


class TopologyInfo(ct.Structure):
    _fields_ = _fields(U32, "ranks links groups")


class Request(ct.Structure):
    _fields_ = [
        ("struct_size", Size),
        *_fields(U32, "operation type reduction overflow root destination dimensions axis"),
        ("shape", Size * MAX_DIMENSIONS),
        ("lengths", Pointer(Size)),
        ("length_count", Size),
    ]


class Options(ct.Structure):
    _fields_ = [
        ("struct_size", Size),
        ("algorithm", U32),
        ("reserved", U32),
        *_fields(Size, "packet_bytes segment_limit transfer_limit rank_bytes total_bytes"),
    ]


class Estimate(ct.Structure):
    _fields_ = [
        *_fields(Size, "rounds transfers segments workspace_bytes largest_workspace_bytes"),
        *_fields(U64, "payload_bytes routed_bytes estimated_ns"),
    ]


class PlanInfo(ct.Structure):
    _fields_ = [
        *_fields(U32, "ranks candidates algorithm operation type reduction overflow links"),
        ("estimate", Estimate),
    ]


class TensorInfo(ct.Structure):
    _fields_ = [
        ("dimensions", U32),
        ("contiguous", U32),
        ("shape", Size * MAX_DIMENSIONS),
        *_fields(Size, "bytes row_stride regions"),
    ]


class RankInfo(ct.Structure):
    _fields_ = [
        ("input", TensorInfo),
        ("output", TensorInfo),
        *_fields(Size, "workspace_bytes sends receives combines"),
        *_fields(U64, "sent_bytes received_bytes"),
    ]


class Candidate(ct.Structure):
    _fields_ = [("algorithm", U32), ("feasible", U32), ("estimate", Estimate),
                ("rejection", ct.c_char * 256)]


class LinkStats(ct.Structure):
    _fields_ = [("transfers", Size), ("bytes", U64), ("busy_ns", U64)]


class Route(ct.Structure):
    _fields_ = [
        *_fields(U64, "latency_ns estimated_ns"),
        *_fields(U32, "bottleneck_bytes_per_us hops"),
        ("links", U32 * MAX_RANKS),
    ]


class Round(ct.Structure):
    _fields_ = [("first", Size), ("count", Size), ("payload_bytes", U64), ("estimated_ns", U64)]


class Segment(ct.Structure):
    _fields_ = [
        *_fields(U32, "source destination"),
        *_fields(Size, "input_offset output_offset elements block stripe wire_bytes"),
    ]


class Transfer(ct.Structure):
    _fields_ = [("round", Size), ("segment", Size), *_fields(U32, "source destination action")]


class Binding(ct.Structure):
    _fields_ = [("input", Address), ("input_bytes", Size), ("output", Address), ("output_bytes", Size)]


class Statistics(ct.Structure):
    _fields_ = [*_fields(Size, "transfers combined_elements saturated_elements"), ("payload_bytes", U64)]


class Step(ct.Structure):
    _fields_ = [("direction", U32), ("peer", U32), ("event", Size), ("bytes", Size)]


_SIGNATURES = {
    "Retain": (Handle,),
    "Release": (Handle,),
    "CreateTopology": (Pointer(Endpoint), Size, Pointer(Link), Size, Pointer(Handle)),
    "CreateUniform": (U32, Pointer(Profile), Pointer(Handle)),
    "CreateGrouped": (Pointer(U32), Size, Pointer(Profile), Pointer(Profile), Pointer(Handle)),
    "Subset": (Handle, Pointer(U32), Size, Pointer(Handle)),
    "GetTopology": (Handle, Pointer(TopologyInfo)),
    "GetEndpoint": (Handle, U32, Pointer(Endpoint)),
    "GetRank": (Handle, Pointer(Endpoint), Pointer(U32)),
    "GetLink": (Handle, Size, Pointer(Link)),
    "DefaultOptions": (Pointer(Options),),
    "Compile": (Handle, Pointer(Request), Pointer(Options), Pointer(Handle)),
    "GetPlan": (Handle, Pointer(PlanInfo)),
    "GetRankInfo": (Handle, U32, Pointer(RankInfo)),
    "GetCandidate": (Handle, Size, Pointer(Candidate)),
    "GetLinkStats": (Handle, Size, Pointer(LinkStats)),
    "GetRoute": (Handle, U32, U32, Pointer(Route)),
    "GetRound": (Handle, Size, Pointer(Round)),
    "GetSegment": (Handle, Size, Pointer(Segment)),
    "GetTransfer": (Handle, Size, Pointer(Transfer)),
    "Verify": (Handle,),
    "Execute": (Handle, Pointer(Binding), Size, Pointer(Statistics)),
    "Encode": (U32, U32, Pointer(ct.c_float), Size, Address, Size),
    "Decode": (U32, Address, Size, Pointer(ct.c_float), Size),
    "Begin": (Handle, U32, Address, Size, Pointer(Handle)),
    "Next": (Handle, Pointer(Step)),
    "Send": (Handle, Size, Address, Size),
    "Receive": (Handle, Size, Address, Size),
    "Finish": (Handle, Address, Size, Pointer(Size)),
}


class Api:
    def __init__(self, path):
        self.path = path
        self._library = ct.CDLL(str(path))
        self._bind("Version", (), U32)
        version = self.Version()
        if version != VERSION:
            raise ImportError(f"CCL ABI version {version} does not match binding {VERSION}")
        self._bind("StatusName", (U32,), ct.c_char_p)
        self._bind("LastError", (), ct.c_char_p)
        for name, arguments in _SIGNATURES.items():
            self._bind(name, arguments, U32)
        options = Options()
        self.check(self.DefaultOptions(ct.byref(options)))
        if options.struct_size != ct.sizeof(Options):
            raise ImportError("CCL option layout mismatch")

    def _bind(self, name, args, result):
        function = getattr(self._library, "aigpuCcl" + name)
        function.argtypes = args
        function.restype = result
        setattr(self, name, function)

    def check(self, code):
        if code:
            raise CollectiveError(code, self.LastError().decode("utf-8", errors="replace"))

    def query(self, result_type, action, *arguments):
        result = result_type()
        self.check(action(*arguments, ct.byref(result)))
        return result


@lru_cache(maxsize=8)
def _load(path):
    return Api(path)


def library(path=None):
    if path is None:
        path = os.environ.get("AIGPU_CCL_LIBRARY")
    if not path:
        raise ImportError("set AIGPU_CCL_LIBRARY to a built libaigpu_ccl.so")
    return _load(Path(path).resolve(strict=True))


class Owned:
    """One external handle. Pin a native reference across calls outside the GIL."""

    __slots__ = ("_api", "_handle", "_lock", "_finalizer", "__weakref__")

    def __new__(cls, *args, **kwargs):
        raise TypeError(f"use a factory to create {cls.__name__}")

    @classmethod
    def _create(cls, api, factory, *args):
        return cls._adopt(api, api.query(Handle, factory, *args).value)

    @classmethod
    def _adopt(cls, api, handle):
        """Consume one owning reference, including on wrapper creation failure."""
        try:
            obj = object.__new__(cls)
            obj._lock = threading.Lock()
            obj._api = api
            obj._handle = handle
            obj._finalizer = weakref.finalize(obj, api.Release, handle)
        except BaseException:
            api.Release(handle)
            raise
        return obj

    @contextmanager
    def _lease(self):
        with self._lock:
            if not self._finalizer.alive:
                raise CollectiveError(Status.INVALID_HANDLE, f"{type(self).__name__} closed")
            handle = self._handle
            self._api.check(self._api.Retain(handle))
        try:
            yield handle
        finally:
            self._api.check(self._api.Release(handle))

    def _get(self, record, action, *args):
        with self._lease() as handle:
            return self._api.query(record, action, handle, *args)

    @property
    def closed(self):
        return not self._finalizer.alive

    def close(self):
        with self._lock:
            result = self._finalizer()
            if result is not None:
                self._api.check(result)

    def __enter__(self):
        if self.closed:
            raise CollectiveError(Status.INVALID_HANDLE, f"{type(self).__name__} closed")
        return self

    def __exit__(self, *args):
        self.close()
