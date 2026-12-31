# SPDX-License-Identifier: Apache-2.0
"""Explicit CPU reference or checked RV64 SimX execution for torch.compile."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import os
import threading
import time

import torch
from torch._dynamo.backends.common import aot_autograd
from functorch.compile import make_boxed_func

from aigpu_cc import reference

from .capture import Limits, Program, capture
from .types import need


@dataclass(frozen=True, slots=True)
class Compilation:
    program: Program
    target: str
    build_ns: int
    module_digest: str | None
    cached: bool


@dataclass(frozen=True, slots=True)
class Invocation:
    phase: str
    target: str
    graph_digest: str | None
    elapsed_ns: int
    packed_bytes: int
    output_bytes: int
    launches: int
    instructions: int
    result_digest: str | None


class Backend:
    """Static functional compiler with explicit resource ownership.

    Use Backend.reference() for TensorIR evaluation or Backend.simx()
    for an exclusive host runner and a checked native artifact cache.
    """

    def __init__(self, *, limits=Limits(), history=64, reference_limits=reference.Limits()):
        need(isinstance(limits, Limits) and isinstance(reference_limits, reference.Limits),
             "invalid compiler limits")
        need(type(history) is int and 0 <= history <= 4096, "invalid compiler history depth")
        self._pid = os.getpid()
        self._lock = threading.RLock()
        self._closed = False
        self._limits = limits
        self._reference = reference_limits
        self._options = None
        self._cache = None
        self._runner = None
        self._compilations = deque(maxlen=history)
        self._invocations = deque(maxlen=history)
        self._counts = dict(compilations=0, executions=0, launches=0, failed_builds=0, failed_calls=0)

    @classmethod
    def reference(cls, **kwargs):
        return cls(**kwargs)

    @classmethod
    def simx(cls, build, cache, *, runtime=None, options=None, build_timeout_s=240, timeout_s=240,
             require_cached=False, cache_entries=256, cache_bytes=1 << 30, **kwargs):
        from aigpu_cc import rv64

        for seconds in (build_timeout_s, timeout_s):
            need(type(seconds) is int and 0 < seconds <= 86400, "invalid native timeout")
        need(type(require_cached) is bool, "require_cached must be boolean")
        need(options is None or isinstance(options, rv64.Options), "invalid RV64 options")
        backend = cls(**kwargs)
        environment = rv64.Environment.open(build, runtime)
        backend._cache = rv64.Cache(cache, environment, max_entries=cache_entries, max_bytes=cache_bytes)
        backend._options = rv64.Options() if options is None else options
        backend._build_timeout = build_timeout_s
        backend._timeout = timeout_s
        backend._require_cached = require_cached
        backend._runner = rv64.Session(environment, build_timeout_s=build_timeout_s)
        backend._runner.__enter__()
        return backend

    @property
    def target(self):
        return "simx-rv64" if self._cache is not None else "reference"

    def _owner(self):
        if self._pid != os.getpid():
            raise RuntimeError("compiler sessions cannot be shared across fork")

    def _live(self):
        if self._closed:
            raise RuntimeError("compiler backend is closed")

    @property
    def compilations(self):
        self._owner()
        with self._lock:
            return tuple(self._compilations)

    @property
    def invocations(self):
        self._owner()
        with self._lock:
            return tuple(self._invocations)

    def stats(self):
        self._owner()
        with self._lock:
            return dict(self._counts, target=self.target, closed=self._closed)

    def _execute(self, program, native, args):
        self._owner()
        with self._lock, torch.no_grad():
            self._live()
            begin = time.monotonic_ns()
            try:
                inputs = program.arguments(args)
                launches = instructions = 0
                digest = None
                if program.graph is None:
                    values = {}
                elif self._runner is not None:
                    result = self._runner.run(native.module, inputs, timeout_s=self._timeout)
                    values = result.outputs
                    launches = len(result.metrics.pcs)
                    instructions = sum(batch.instructions for batch in result.metrics.batches)
                    digest = result.digest()
                else:
                    values = reference.evaluate(program.graph, inputs, limits=self._reference)
                returned = program.restore(args, values)
                elapsed = time.monotonic_ns() - begin
                record = Invocation(program.phase, self.target, program.digest, elapsed,
                                    sum(v.type.nbytes for v in inputs.values()),
                                    sum(v.type.nbytes for v in values.values()),
                                    launches, instructions, digest)
            except BaseException:
                self._counts["failed_calls"] += 1
                raise
            self._counts["executions"] += 1
            self._counts["launches"] += launches
            self._invocations.append(record)
            return returned

    def lower(self, module, examples, *, phase="inference"):
        """Produce an unboxed callable for a functional ATen graph."""
        self._owner()
        with self._lock:
            self._live()
            started = time.monotonic_ns()
            try:
                program = capture(module, examples, phase=phase, limits=self._limits)
                native = None
                if program.graph is not None:
                    if self._cache is not None:
                        native = self._cache.compile(program.graph, self._options, timeout_s=self._build_timeout,
                                                     require_cached=self._require_cached)
                    else:
                        self._reference.check(program.graph)
                duration = time.monotonic_ns() - started
                item = Compilation(program, self.target, duration, native.module.digest() if native else None,
                                   native.hit if native else False)
            except BaseException:
                self._counts["failed_builds"] += 1
                raise
            self._compilations.append(item)
            self._counts["compilations"] += 1

        def execute(*args):
            return self._execute(program, native, args)

        return execute

    def _compiler(self, phase):
        def compile_graph(module, examples):
            return make_boxed_func(self.lower(module, examples, phase=phase))
        return compile_graph

    def __call__(self, gm, example_inputs):
        self._owner()
        self._live()
        # Keep the original eager callable outside the returned runner.
        # AOTAutograd owns lifting, view/mutation replay and gradient order.
        backend = aot_autograd(fw_compiler=self._compiler("forward"),
                               bw_compiler=self._compiler("backward"),
                               inference_compiler=self._compiler("inference"))
        return backend(gm, example_inputs)

    def compile(self, function, *, fullgraph=True):
        self._owner()
        self._live()
        need(type(fullgraph) is bool, "fullgraph must be boolean")
        return torch.compile(function, backend=self, dynamic=False, fullgraph=fullgraph)

    def exported(self, program):
        """Lower a static, functional torch.export program for explicit inference."""
        from .exported import Exported
        return Exported(self, program)

    def close(self):
        self._owner()
        with self._lock:
            if not self._closed:
                self._closed = True
                if self._runner is not None:
                    self._runner.close()

    def __enter__(self):
        self._owner()
        self._live()
        return self

    def __exit__(self, *args):
        self.close()
