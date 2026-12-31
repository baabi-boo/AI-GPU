# SPDX-License-Identifier: Apache-2.0
"""Bounded ATen routing diagnostics. Records never retain input tensors or graphs."""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import asdict, dataclass
import threading
import time

import torch

from ..kernels.execution import integer


@dataclass(frozen=True, slots=True)
class TensorInfo:
    name: str
    shape: tuple[int, ...]
    stride: tuple[int, ...]
    dtype: str
    device: str
    requires_grad: bool

    @classmethod
    def describe(cls, name, value):
        return cls(name, tuple(value.shape), tuple(value.stride()), str(value.dtype),
                   str(value.device), value.requires_grad)


def _tensors(items):
    return tuple(TensorInfo.describe(key, value) for key, value in items if torch.is_tensor(value))


@dataclass(frozen=True, slots=True)
class Dispatch:
    """A single call visible to the dispatcher, in completion order."""

    number: int
    op: str
    device: int
    backend: str
    grad_enabled: bool
    inference: bool
    inputs: tuple[TensorInfo, ...]
    outputs: tuple[TensorInfo, ...]
    elapsed_ns: int
    error: str | None

    def as_record(self):
        return asdict(self)


class Log:
    """Collect dispatch counts across scopes with optional bounded detail.

    The elapsed time is end-to-end wall time on the invoking thread.
    Session.calls() provides the native invocation measurements, including
    recomputation during backward. The two clocks have different scopes.
    """

    def __init__(self, capacity=128):
        self._entries = deque(maxlen=integer(capacity, "log capacity", 0, 65536))
        self._lock = threading.Lock()
        self._counts = Counter()
        self._failures = Counter()
        self._error_types = Counter()
        self._calls = 0
        self._elapsed = 0

    def entries(self):
        with self._lock:
            return tuple(self._entries)

    def stats(self):
        with self._lock:
            return {
                "attempted": self._calls,
                "failed": sum(self._failures.values()),
                "operations": dict(sorted(self._counts.items())),
                "failed_operations": dict(sorted(self._failures.items())),
                "errors": dict(sorted(self._error_types.items())),
                "elapsed_ns": self._elapsed,
                "retained": len(self._entries),
                "dropped": self._calls - len(self._entries),
            }

    def clear(self):
        with self._lock:
            self._counts.clear()
            self._failures.clear()
            self._error_types.clear()
            self._entries.clear()
            self._calls = 0
            self._elapsed = 0

    def _run(self, name, ordinal, session, function, args):
        record = self._entries.maxlen != 0
        inputs = _tensors(args.items()) if record else ()
        grad = torch.is_grad_enabled()
        inference = torch.is_inference_mode_enabled()
        outputs = ()
        failure = None
        start = time.perf_counter_ns()
        try:
            result = function(session, **args)
            if record:
                values = result if isinstance(result, tuple) else (result,)
                outputs = _tensors((str(i), x) for i, x in enumerate(values))
            return result
        except BaseException as exc:
            failure = type(exc).__name__
            raise
        finally:
            elapsed = time.perf_counter_ns() - start
            with self._lock:
                self._calls += 1
                self._counts[name] += 1
                self._elapsed += elapsed
                if failure:
                    self._failures[name] += 1
                    self._error_types[failure] += 1
                if record:
                    entry = Dispatch(self._calls, name, ordinal, session.backend, grad, inference,
                                     inputs, outputs, elapsed, failure)
                    self._entries.append(entry)
