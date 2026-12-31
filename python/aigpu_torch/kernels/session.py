# SPDX-License-Identifier: Apache-2.0
"""Serialized ownership and accounting for the B2 training C interfaces."""

from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import ctypes as ct
from dataclasses import asdict, dataclass
from pathlib import Path
import os
import threading
import time

from aigpu_serve.native_attention import NativeAttention, _bind, _trusted_file


class KernelError(RuntimeError):
    """Failure returned by an unchanged B2 kernel library."""

    def __init__(self, operation, status, message):
        self.operation = operation
        self.status = status
        self.diagnostic = message
        super().__init__(f"{operation} returned status {status}: {message}")


class ResourceError(MemoryError):
    pass


def _int(n, name, *, minimum=1, maximum=(1 << 63) - 1):
    if type(n) is not int or not minimum <= n <= maximum:
        raise ValueError(f"{name} must be an integer in [{minimum},{maximum}]")
    return n


@dataclass(frozen=True, slots=True)
class Budget:
    staging_bytes: int = 1 << 28
    device_bytes: int = 1 << 28
    workers: int = 4
    history: int = 128

    def __post_init__(self):
        _int(self.staging_bytes, "host staging budget")
        _int(self.device_bytes, "device budget")
        _int(self.workers, "logical workers", maximum=65536)
        _int(self.history, "history length", minimum=0, maximum=65536)


@dataclass(frozen=True, slots=True)
class Footprint:
    """Per-call external staging, temporary host storage and optional device work."""

    inputs: int
    outputs: int
    scratch: int
    device: int

    def __post_init__(self):
        for key, value in asdict(self).items():
            _int(value, key, minimum=0)
        _int(self.staging, "combined staging bytes")

    @property
    def staging(self):
        return self.inputs + self.outputs + self.scratch

    def admit(self, limit: Budget):
        if self.staging > limit.staging_bytes:
            raise ResourceError(f"host staging needs {self.staging} bytes, limit {limit.staging_bytes}")
        if self.device > limit.device_bytes:
            raise ResourceError(f"device needs {self.device} bytes, limit {limit.device_bytes}")

    def as_record(self):
        return {**asdict(self), "staging": self.staging}


@dataclass(frozen=True, slots=True)
class Call:
    sequence: int
    name: str
    backend: str
    outputs: tuple[str, ...]
    gradients: tuple[str, ...]
    footprint: Footprint
    elapsed_ns: int
    success: bool

    def as_record(self):
        return {**asdict(self), "footprint": self.footprint.as_record()}


@dataclass(slots=True)
class _Counters:
    attempted: int = 0
    completed: int = 0
    failed: int = 0
    pullbacks: int = 0
    elapsed_ns: int = 0
    input_bytes: int = 0
    output_bytes: int = 0
    peak_staging: int = 0
    peak_device: int = 0

    def record(self, item: Call):
        self.attempted += 1
        self.elapsed_ns += item.elapsed_ns
        self.peak_staging = max(self.peak_staging, item.footprint.staging)
        self.peak_device = max(self.peak_device, item.footprint.device)
        if item.success:
            self.completed += 1
            self.pullbacks += bool(item.gradients)
            self.input_bytes += item.footprint.inputs
            self.output_bytes += item.footprint.outputs
        else:
            self.failed += 1


class _Protocol:
    def __init__(self, session, name, shape, sizes, packets):
        self._session = session
        self._sizes = sizes
        self._name = name
        self._requirements = session.symbol(name + "_requirements", [ct.POINTER(shape), ct.POINTER(sizes)])
        signature = [ct.POINTER(shape), *(ct.POINTER(kind) for kind in packets)]
        if session.native is None:
            self._invoke = session.symbol(name + "_host", [*signature, ct.c_uint32])
        else:
            self._invoke = session.symbol(name + "_run", [ct.c_void_p, *signature])

    def requirements(self, shape):
        result = self._sizes()
        self._session.require(self._name, self._requirements(ct.byref(shape), ct.byref(result)))
        return result

    def run(self, shape, *packets):
        refs = [ct.byref(packet) for packet in (shape, *packets)]
        session = self._session
        if session.native is None:
            status = self._invoke(*refs, session.limits.workers)
        else:
            session.native._ensure()
            status = self._invoke(session.native._handle, *refs)
        session.require(self._name, status)


class _Context:
    def __init__(self, library: Path, module: Path | None, limits: Budget):
        self.limits = limits
        self.native = None
        self._protocols = {}
        self._extensions = {}
        self.resident_bytes = 0
        if module is None:
            self.lib = _bind(library)
        else:
            self.native = NativeAttention(library, module, max_blocks=limits.workers,
                                          host_bytes=limits.staging_bytes,
                                          device_bytes=limits.device_bytes)
            self.lib = self.native._lib

    def symbol(self, name, signature):
        try:
            func = getattr(self.lib, name)
        except AttributeError as exc:
            raise RuntimeError(f"the loaded B2 library lacks {name}") from exc
        func.argtypes = signature
        func.restype = ct.c_int32
        return func

    def require(self, operation, code):
        if code:
            raw = self.lib.aigpu_flash_error()
            message = raw.decode("utf-8", "replace") if raw else "no detail from kernel"
            raise KernelError(operation, int(code), message)

    def protocol(self, name, shape, sizes, *packets):
        key = name, shape, sizes, packets
        if key not in self._protocols:
            self._protocols[key] = _Protocol(self, name, shape, sizes, packets)
        return self._protocols[key]

    def extension(self, kind):
        if kind not in self._extensions:
            self._extensions[kind] = kind(self)
        return self._extensions[kind]

    def admit(self, footprint):
        footprint.admit(self.limits)
        if not self.resident_bytes:
            return
        native = self.native is not None
        needed = self.resident_bytes + (footprint.device if native else footprint.staging)
        limit = self.limits.device_bytes if native else self.limits.staging_bytes
        if needed > limit:
            raise ResourceError(f"call with resident images needs {needed} bytes, limit {limit}")

    def close(self):
        errors = []
        try:
            while self._extensions:
                _, extension = self._extensions.popitem()
                try:
                    extension.close()
                except Exception as exc:
                    errors.append(exc)
        finally:
            if self.native is not None:
                self.native.close()
        if errors:
            raise ExceptionGroup("failed to close kernel resources", errors)


class Session:
    """An explicit host library or a single shared RV64 device session.

    The kernel handle is thread-affine. PyTorch may schedule a backward
    on a different thread from the forward. All calls, including open and
    close, rendezvous on one dedicated worker. A call returns only after
    its outputs are complete. Keep this object open through backward.
    """

    def __init__(self, library, module=None, *, budget=None):
        self._library = _trusted_file(library)
        self._module = _trusted_file(module) if module is not None else None
        self._budget = Budget() if budget is None else budget
        if not isinstance(self._budget, Budget):
            raise TypeError("expected a Budget")
        self._pid = os.getpid()
        self._lock = threading.Lock()
        self._totals = _Counters()
        self._history = deque(maxlen=self._budget.history)
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="b2-kernels")
        self._closed = True
        try:
            self._worker.submit(self._open).result()
        except BaseException:
            self._worker.submit(self._release).result()
            self._worker.shutdown()
            raise
        self._closed = False

    @property
    def library(self):
        return self._library

    @property
    def module(self):
        return self._module

    @property
    def budget(self):
        return self._budget

    @property
    def closed(self):
        return self._closed

    @property
    def backend(self):
        return "host" if self._module is None else "rv64"

    def _open(self):
        self._owner = threading.current_thread()
        self._ctx = _Context(self._library, self._module, self._budget)

    def _release(self):
        ctx = getattr(self, "_ctx", None)
        if ctx is not None:
            try:
                ctx.close()
            finally:
                self._ctx = None

    def _check_process(self):
        if os.getpid() != self._pid:
            raise RuntimeError("B2 kernel sessions cannot cross fork")
        if threading.current_thread() is self._owner:
            raise RuntimeError("recursive B2 kernel submission")

    def _check_live(self):
        if self._closed:
            raise RuntimeError("B2 kernel session is closed")

    def stats(self):
        self._check_process()
        with self._lock:
            return {**asdict(self._totals), "backend": self.backend, "closed": self.closed,
                    "workers": self._budget.workers}

    def calls(self):
        self._check_process()
        with self._lock:
            return tuple(self._history)

    def _call(self, job, inputs, derivatives, estimate):
        plan = job.prepare(self._ctx, derivatives)
        self._ctx.admit(plan.footprint)
        if estimate:
            return plan.footprint
        begin = time.monotonic_ns()
        success = False
        try:
            result = job.execute(self._ctx, plan, inputs, derivatives)
            success = True
            return result
        finally:
            item = Call(self._totals.attempted, job.name, self.backend, tuple(job.outputs),
                        tuple(derivatives), plan.footprint, time.monotonic_ns() - begin, success)
            self._totals.record(item)
            self._history.append(item)

    def _submit(self, job, inputs, derivatives=(), *, estimate=False):
        return self._dispatch(self._call, job, inputs, derivatives, estimate)

    def _control(self, operation, *args):
        """Run an owner-thread control action on the same queue as a kernel."""
        return self._dispatch(lambda: operation(self._ctx, *args))

    def _dispatch(self, operation, *args):
        self._check_process()
        # Keep the admission queue bounded. Never release caller-owned
        # tensors on an interruption while the native call can see them.
        with self._lock:
            self._check_live()
            future = self._worker.submit(operation, *args)
            try:
                return future.result()
            finally:
                if not future.done():
                    # The barrier also works if cancellation raced with
                    # pickup. Preserve the exception of the interrupted caller.
                    self._worker.submit(lambda: None).result()

    def close(self):
        self._check_process()
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._worker.submit(self._release).result()
            finally:
                self._worker.shutdown()

    def __copy__(self):
        raise TypeError("a B2 kernel session cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("a B2 kernel session cannot be copied")

    def __reduce__(self):
        raise TypeError("a B2 kernel session cannot be serialized")

    def __enter__(self):
        self._check_process()
        self._check_live()
        return self

    def __exit__(self, *_):
        self.close()
