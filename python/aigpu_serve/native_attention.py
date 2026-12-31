# SPDX-License-Identifier: Apache-2.0
"""Synchronous native paged attention using the optional aigpu_flash C ABI."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
import math
import os
from pathlib import Path
import sys
import threading

import numpy as np

from .errors import (Closed, Conflict, InvalidModel, InvalidRequest, NumericalError,
                     ResourceLimit, ServingError, StateError, array, check, integer, number, state)
from .geometry import ceil_div
from .masks import Policy


_MAX32 = (1 << 32) - 1
_F32 = ct.POINTER(ct.c_float)
_U32 = ct.POINTER(ct.c_uint32)
_OWNER = threading.Lock()


class NativeFailure(ServingError):
    code = "native_attention_error"


class _Shape(ct.Structure):
    _fields_ = [
        ("queries", ct.c_uint32), ("keys", ct.c_uint32),
        ("heads", ct.c_uint32), ("kv_heads", ct.c_uint32),
        ("width", ct.c_uint32), ("values", ct.c_uint32),
        ("window", ct.c_uint32), ("page_size", ct.c_uint32),
        ("page_count", ct.c_uint32), ("first_offset", ct.c_uint32),
        ("partitions", ct.c_uint32), ("scale", ct.c_float), ("cap", ct.c_float),
    ]


class _Sizes(ct.Structure):
    _fields_ = [
        ("q_elements", ct.c_uint64), ("k_elements", ct.c_uint64),
        ("v_elements", ct.c_uint64), ("y_elements", ct.c_uint64),
        ("page_ids", ct.c_uint64), ("arena_bytes", ct.c_uint64),
        ("metadata_bytes", ct.c_uint64), ("workspace_bytes", ct.c_uint64),
        ("device_bytes", ct.c_uint64),
    ]


def _trusted_file(path):
    try:
        result = Path(path).resolve(strict=True)
        check(result.is_file(), "expected a regular native artifact", InvalidModel)
        return result
    except (TypeError, ValueError, OSError, RuntimeError) as exc:
        raise InvalidModel(f"cannot resolve native artifact: {exc}") from exc


def _bind(library):
    try:
        # On Linux NumPy can load libstdc++ with local visibility first.
        # The Vortex libraries also contain static C++ runtime objects.
        # Promote the dynamic runtime before loading either one. Otherwise
        # Ramulator's YAML extraction can fail even for integer parameters.
        if sys.platform.startswith("linux"):
            ct.CDLL("libstdc++.so.6", mode=ct.RTLD_GLOBAL)
        # The dispatcher resolves Vortex symbols when loading a driver.
        lib = ct.CDLL(os.fspath(library), mode=ct.RTLD_GLOBAL)
        abi = {
            "requirements": [ct.POINTER(_Shape), ct.POINTER(_Sizes)],
            "open": [ct.c_char_p, ct.c_uint32, ct.POINTER(ct.c_void_p)],
            "run": [ct.c_void_p, ct.POINTER(_Shape), _F32, _F32, _F32, _U32, _F32],
            "close": [ct.c_void_p],
        }
        for name, arguments in abi.items():
            function = getattr(lib, "aigpu_flash_" + name)
            function.argtypes = arguments
            function.restype = ct.c_int32
        lib.aigpu_flash_error.argtypes = []
        lib.aigpu_flash_error.restype = ct.c_char_p
        return lib
    except (OSError, AttributeError) as exc:
        raise InvalidModel(f"unable to bind native flash library: {exc}") from exc


@dataclass(frozen=True, slots=True)
class NativePlan:
    queries: int
    keys: int
    heads: int
    kv_heads: int
    width: int
    values: int
    window: int
    page_size: int
    page_count: int
    first_offset: int
    partitions: int
    scale: float
    cap: float

    def __post_init__(self):
        for name in ("queries", "keys", "heads", "kv_heads", "width", "values",
                     "page_size", "page_count", "partitions"):
            object.__setattr__(self, name, integer(getattr(self, name), name, 1, _MAX32))
        object.__setattr__(self, "window", integer(self.window, "attention window", 0, _MAX32))
        offset = integer(self.first_offset, "initial KV offset", 0, self.page_size - 1)
        object.__setattr__(self, "first_offset", offset)
        check(self.keys >= self.queries and self.heads % self.kv_heads == 0, "incompatible attention heads")
        check(self.page_count == ceil_div(self.first_offset + self.keys, self.page_size),
              "invalid number of physical pages")
        check(self.partitions <= self.keys, "too many key partitions")
        check(self.queries * self.heads <= _MAX32 and
              self.page_count * self.page_size * self.kv_heads <= _MAX32,
              "native row count overflow", ResourceLimit)
        maximum = float(np.finfo(np.float32).max)
        for name in ("scale", "cap"):
            value = number(getattr(self, name), name, 0., maximum)
            check(ct.c_float(value).value > 0 or name == "cap" and value == 0,
                  "attention score parameter too small for FP32")
            object.__setattr__(self, name, value)

    def abi(self):
        return _Shape(self.queries, self.keys, self.heads, self.kv_heads, self.width, self.values,
                      self.window, self.page_size, self.page_count, self.first_offset,
                      self.partitions, self.scale, self.cap)

    @property
    def query_shape(self):
        return self.queries, self.heads, self.width

    @property
    def key_shape(self):
        return self.page_count, self.page_size, self.kv_heads, self.width

    @property
    def value_shape(self):
        return self.page_count, self.page_size, self.kv_heads, self.values

    @property
    def output_shape(self):
        return self.queries, self.heads, self.values

    @property
    def elements(self):
        tensors = self.query_shape, self.key_shape, self.value_shape, self.output_shape
        return tuple(math.prod(shape) for shape in tensors)

    @property
    def transfer_bytes(self):
        return 4 * (sum(self.elements) + self.page_count)

    @classmethod
    def build(cls, view, queries, heads, policy, partitions):
        check(isinstance(policy, Policy) and policy.causal and not policy.sink and
              policy.slopes is None, "native attention requires causal, sink-free, unbiased scores")
        queries = integer(queries, "query suffix size", 1, view.length)
        partitions = integer(partitions, "partitions", 1, _MAX32)
        geo = view.geometry
        window = policy.window or 0
        start = max(0, view.length - queries + 1 - window) if window else 0
        offset = start % geo.page_size
        keys = view.length - start
        pages = ceil_div(offset + keys, geo.page_size)
        scale = policy.scale if policy.scale is not None else 1 / math.sqrt(geo.key_width)
        return cls(queries, keys, heads, geo.heads, geo.key_width, geo.value_width, window,
                   geo.page_size, pages, offset, min(keys, partitions), scale, policy.softcap or 0.)


@dataclass(frozen=True, slots=True)
class Staging:
    keys: np.ndarray
    values: np.ndarray
    pages: np.ndarray

    @classmethod
    def gather(cls, view, layer, plan):
        """Pack only resident referenced pages, leaving hidden tail slots zero."""
        start = view.length - plan.keys
        base = start // plan.page_size
        table = view.table(layer)[base:]
        state(len(table) == plan.page_count, "staging page count mismatch")
        # Preserve physical ordering even if the logical prefix came from
        # several unrelated allocations. Never copy a different owner's bytes.
        slots = {page: idx for idx, page in enumerate(sorted(set(table)))}
        state(len(slots) == len(table), "unexpected aliases inside a single sequence")
        mapping = np.asarray([slots[page] for page in table], dtype=np.uint32)
        keys = np.zeros(plan.key_shape, dtype=np.float32)
        values = np.zeros(plan.value_shape, dtype=np.float32)
        for tile in view.tiles(layer, start=start):
            block, offset = divmod(tile.start, plan.page_size)
            target = mapping[block - base], slice(offset, offset + tile.count)
            keys[target] = tile.keys
            values[target] = tile.values
        return cls(keys, values, mapping)


@dataclass(frozen=True, slots=True)
class NativeCost:
    queries: int
    keys: int
    pages: int
    partitions: int
    transfer_bytes: int
    device_bytes: int
    workspace_bytes: int


class NativeAttention:
    """Opt-in accelerator context, owned by the calling thread until close.

    Use only local, trusted library and module paths. Device failures never
    fall back to host attention. Other decoder layers run in their configured
    execution backend. SimX must not be open elsewhere in this process.
    """

    def __init__(self, library, module, *, max_blocks=4, partitions=1, host_bytes=1 << 28,
                 device_bytes=1 << 28):
        self.library = _trusted_file(library)
        self.module = _trusted_file(module)
        self.max_blocks = integer(max_blocks, "worker count", 1, 65536)
        self.partitions = integer(partitions, "partitions", 1, 1024)
        self.host_bytes = integer(host_bytes, "host staging limit", 1)
        self.device_bytes = integer(device_bytes, "device staging limit", 1)
        self.calls = self.transferred = self.peak_device = 0
        self._owner = threading.current_thread()
        self._pid = os.getpid()
        self._handle = ct.c_void_p()
        self._closed = True
        check(_OWNER.acquire(blocking=False), "native attention session already active", Conflict)
        try:
            self._lib = self._bind()
            code = self._lib.aigpu_flash_open(os.fsencode(self.module), self.max_blocks, ct.byref(self._handle))
            self._check(code)
            state(self._handle.value, "empty native session handle")
            self._closed = False
        except BaseException:
            _OWNER.release()
            raise

    def _bind(self):
        return _bind(self.library)

    @property
    def closed(self):
        return self._closed

    def __copy__(self):
        raise TypeError("cannot copy a native attention session")

    def __deepcopy__(self, memo):
        raise TypeError("cannot copy a native attention session")

    def __reduce__(self):
        raise TypeError("cannot serialize a native attention session")

    def _ensure(self):
        check(not self._closed, "native session closed", Closed)
        state(self._pid == os.getpid(), "native session cannot cross a fork")
        state(self._owner is threading.current_thread(), "native attention called from a foreign thread")

    def _check(self, code):
        if code == 0:
            return
        error = {1: InvalidRequest, 2: ResourceLimit, 3: InvalidModel, 4: Conflict,
                 5: NativeFailure, 6: NumericalError, 7: StateError}.get(code, NativeFailure)
        raw = self._lib.aigpu_flash_error()
        message = raw.decode("utf-8", "replace") if raw else "native failure"
        raise error(f"aigpu_flash status {code}: {message}")

    def requirements(self, plan):
        self._ensure()
        check(isinstance(plan, NativePlan), "expected a native attention plan")
        raw = plan.abi()
        sizes = _Sizes()
        self._check(self._lib.aigpu_flash_requirements(ct.byref(raw), ct.byref(sizes)))
        elements = sizes.q_elements, sizes.k_elements, sizes.v_elements, sizes.y_elements
        state(elements == plan.elements and sizes.page_ids == plan.page_count,
              "Python/native buffer size disagreement")
        check(sizes.device_bytes <= self.device_bytes, "native device budget exceeded", ResourceLimit)
        return NativeCost(plan.queries, plan.keys, plan.page_count, plan.partitions,
                          plan.transfer_bytes, sizes.device_bytes, sizes.workspace_bytes)

    def _run(self, query, view, layer, plan):
        raw = plan.abi()
        staging = Staging.gather(view, layer, plan)
        q = np.require(query, dtype=np.float32, requirements=("C", "A"))
        array(q, plan.query_shape, "native queries", exact_dtype=np.float32)
        out = np.empty(plan.output_shape, np.float32)
        code = self._lib.aigpu_flash_run(self._handle, ct.byref(raw), q.ctypes.data_as(_F32),
                                          staging.keys.ctypes.data_as(_F32),
                                          staging.values.ctypes.data_as(_F32),
                                          staging.pages.ctypes.data_as(_U32),
                                          out.ctypes.data_as(_F32))
        self._check(code)
        self.calls += 1
        self.transferred += plan.transfer_bytes
        return array(out, plan.output_shape, "native output", exact_dtype=np.float32)

    def apply(self, query, batch, layer, policy):
        self._ensure()
        check(isinstance(query, np.ndarray) and query.ndim == 3, "native query rank mismatch")
        heads = query.shape[1]
        geo = batch.geometry
        array(query, (batch.count, heads, geo.key_width), "native query", exact_dtype=np.float32)
        plans = {}
        costs = {}
        out_size = batch.count * heads * geo.value_width * 4
        for span in batch.spans:
            name = span.work.name
            view = batch.kv.view(name)
            view.table(layer)
            plan = NativePlan.build(view, len(span.work.ids), heads, policy, self.partitions)
            check(plan.transfer_bytes + out_size <= self.host_bytes,
                  "native host staging limit exceeded", ResourceLimit)
            costs[name] = self.requirements(plan)
            plans[name] = plan
        out = np.empty((batch.count, heads, geo.value_width), dtype=np.float32)
        for span in batch.spans:
            name = span.work.name
            piece = span.token_slice
            view = batch.kv.view(name)
            out[piece] = self._run(query[piece], view, layer, plans[name])
            self.peak_device = max(self.peak_device, costs[name].device_bytes)
        return out, costs

    def close(self):
        if self._closed:
            return
        self._ensure()
        try:
            self._check(self._lib.aigpu_flash_close(self._handle))
        finally:
            self._closed = True
            self._handle = ct.c_void_p()
            _OWNER.release()

    def __enter__(self):
        self._ensure()
        return self

    def __exit__(self, kind, exc, traceback):
        self.close()
