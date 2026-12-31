# SPDX-License-Identifier: Apache-2.0
"""Synchronous routed expert kernels with independent transport and admission audits."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import os
import threading
import time

import numpy as np

from ..errors import (Closed, Conflict, ResourceLimit, array, check, integer, readonly, state)
from ..native_attention import NativeAttention, _bind, _trusted_file
from .abi import Interface, Packet, Requirements
from .shape import MAX_INDEX, Operation


@dataclass(frozen=True, slots=True)
class Load:
    active: int
    disabled: int
    requests: int
    dropped: int
    experts: int
    peak: int
    padded_rows: int

    @property
    def accepted(self):
        return self.requests - self.dropped

    @property
    def padding(self):
        return self.padded_rows - self.accepted

    @property
    def drop_fraction(self):
        return self.dropped / self.requests if self.requests else 0.


@dataclass(frozen=True, slots=True, eq=False)
class Result:
    y: np.ndarray
    indices: np.ndarray
    weights: np.ndarray
    counts: np.ndarray
    load: Load
    requirements: Requirements
    elapsed_ns: int

    def summary(self):
        return {"load": asdict(self.load), "elapsed_ns": self.elapsed_ns,
                "requirements": self.requirements.as_record(), "counts": self.counts.tolist()}


def _verify(op, outputs, enabled):
    """Recover admitted count per expert even for zero-weight selections."""
    gate = op.network.gate
    indices, weights, counts = (outputs[key] for key in ("indices", "weights", "counts"))
    array(outputs["y"], op.outputs()["y"], "expert output", exact_dtype=np.float32)
    state(np.isfinite(weights).all() and np.all(weights >= 0), "nonfinite or negative mixing weight")
    disabled = 0
    active = indices
    if enabled is not None:
        skip = enabled == 0
        disabled = int(skip.sum())
        state(np.all(indices[skip] == MAX_INDEX) and not np.any(weights[skip]),
              "disabled token received a route")
        active = indices[~skip]
    state(np.all(active < gate.experts), "invalid native expert index")
    if gate.top > 1:
        ordered = np.sort(active, axis=1)
        state(not np.any(ordered[:, 1:] == ordered[:, :-1]), "native route contains duplicate experts")
    expected = np.bincount(active.reshape(-1), minlength=gate.experts)
    admitted = np.minimum(expected, gate.allowed(op.tokens))
    state(np.array_equal(admitted, counts), "native admission counts disagree with routes")
    requests = active.size
    accepted = int(admitted.sum())
    padded = int(((admitted + gate.alignment - 1) // gate.alignment).sum()) * gate.alignment
    state(padded <= op.rows, "native admission exceeds packed capacity")
    return Load(len(active), disabled, requests, requests - accepted, int(np.count_nonzero(counts)),
                int(counts.max()), padded)


@dataclass(slots=True)
class Totals:
    calls: int = 0
    failures: int = 0
    tokens: int = 0
    requests: int = 0
    dropped: int = 0
    padding: int = 0
    disabled: int = 0
    elapsed_ns: int = 0
    peak_host_bytes: int = 0
    peak_device_bytes: int = 0
    peak_routing_bytes: int = 0

    def record(self, result):
        plan = result.requirements
        self.calls += 1
        self.tokens += plan.operation.tokens
        self.requests += result.load.requests
        self.dropped += result.load.dropped
        self.padding += result.load.padding
        self.disabled += result.load.disabled
        self.elapsed_ns += result.elapsed_ns
        self.peak_host_bytes = max(self.peak_host_bytes, plan.host_bytes)
        self.peak_routing_bytes = max(self.peak_routing_bytes, plan.routing_bytes)
        if plan.on_device:
            self.peak_device_bytes = max(self.peak_device_bytes, plan.device_bytes)


class NativeExperts:
    """An explicit CPU library or a borrowed native attention session.

    The caller owns the underlying device session and must keep it open
    across all calls. Device failure never substitutes a CPU invocation.
    """

    def __init__(self, *, library=None, session=None, host_bytes=None, device_bytes=None, workers=None):
        check((library is None) != (session is None), "choose either a host library or a device session")
        self._session = session
        self._thread = threading.current_thread()
        self._pid = os.getpid()
        self._closed = False
        self._busy = False
        self._totals = Totals()
        if session is not None:
            check(isinstance(session, NativeAttention), "invalid device session")
            check(workers is None, "device workers are controlled by the session")
            session._ensure()
            self.library = session.library
            self.workers = session.max_blocks
            self.host_bytes = self._cap(host_bytes, session.host_bytes, "host")
            self.device_bytes = self._cap(device_bytes, session.device_bytes, "device")
            self._api = Interface(session._lib)
        else:
            check(device_bytes is None, "unexpected device budget for host execution")
            self.host_bytes = integer((1 << 28) if host_bytes is None else host_bytes, "host budget", 1)
            self.workers = 1 if workers is None else integer(workers, "expert workers", 1, 65536)
            self.device_bytes = 0
            self.library = _trusted_file(library)
            self._api = Interface(_bind(self.library))

    @staticmethod
    def _cap(limit, maximum, name):
        return maximum if limit is None else integer(limit, name + " budget", 1, maximum)

    @property
    def session(self):
        return self._session

    @property
    def on_device(self):
        return self.session is not None

    @property
    def closed(self):
        return self._closed or (self.on_device and self.session.closed)

    def _ensure(self):
        check(not self.closed, "native expert session closed", Closed)
        check(self._pid == os.getpid() and self._thread is threading.current_thread(),
              "native expert session belongs to another worker", Conflict)
        check(not self._busy, "native expert session is executing", Conflict)
        if self.on_device:
            self.session._ensure()

    def snapshot(self):
        return dict(asdict(self._totals), backend="native" if self.on_device else "host",
                    workers=self.workers, closed=self.closed)

    def requirements(self, operation):
        self._ensure()
        check(isinstance(operation, Operation), "expected an expert operation")
        check(operation.host_bytes <= self.host_bytes, "expert payload exceeds host budget", ResourceLimit)
        plan = self._api.requirements(operation, self.on_device)
        check(plan.host_bytes <= self.host_bytes, "expert workspace exceeds host budget", ResourceLimit)
        if self.on_device:
            check(plan.device_bytes <= self.device_bytes, "expert device budget exceeded", ResourceLimit)
        return plan

    def execute(self, operation, /, **inputs):
        plan = self.requirements(operation)
        self._busy = True
        try:
            packet = Packet(operation, inputs)
            handle = self.session._handle if self.on_device else None
            start = time.perf_counter_ns()
            self._api.dispatch(operation, packet, handle=handle, workers=self.workers)
            elapsed = time.perf_counter_ns() - start
            load = _verify(operation, packet.results, packet.sources.get("enabled"))
            out = {key: readonly(value) for key, value in packet.results.items()}
            result = Result(load=load, requirements=plan, elapsed_ns=elapsed, **out)
            self._totals.record(result)
            return result
        except MemoryError as exc:
            self._totals.failures += 1
            raise ResourceLimit("native expert staging exhausted host memory") from exc
        except BaseException:
            self._totals.failures += 1
            raise
        finally:
            self._busy = False

    def close(self):
        if self._closed:
            return
        check(self._pid == os.getpid() and self._thread is threading.current_thread(),
              "native expert session belongs to another worker", Conflict)
        check(not self._busy, "cannot close running expert kernel", Conflict)
        self._closed = True

    def __copy__(self):
        raise TypeError("expert sessions cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("expert sessions cannot be copied")

    def __reduce__(self):
        raise TypeError("expert sessions cannot be serialized")

    def __enter__(self):
        self._ensure()
        return self

    def __exit__(self, *exc):
        self.close()
