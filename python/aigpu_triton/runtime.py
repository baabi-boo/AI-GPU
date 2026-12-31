# SPDX-License-Identifier: Apache-2.0
"""Explicit CPU reference and compiled RV64 SimX launch contracts."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
import threading
from types import MappingProxyType
from typing import Mapping

from aigpu_cc import Tensor, reference, rv64
from aigpu_cc.ir.codec import type_record
from aigpu_cc.passes import lifetimes, optimize

from .contracts import flag, positive, require
from .kernel import Compilation
from .signature import destinations, writeback


@dataclass(frozen=True, slots=True)
class Reference:
    """Request host TensorIR interpretation, with no native build or launch."""

    writeback: bool = False
    limits: reference.Limits = reference.Limits()

    def __post_init__(self):
        flag(self.writeback, "writeback")
        require(type(self.limits) is reference.Limits, "expected CPU reference limits")


def default_options(compilation: Compilation) -> rv64.Options:
    """Select a real materialization for kernels consisting entirely of views or constants."""
    options = rv64.Options()
    graph = optimize(compilation.graph, options.optimization).graph
    nodes = {node.name for node in graph.nodes}
    if any(v.name in nodes and v.owns_storage for v in lifetimes(graph, options.storage)):
        return options
    return replace(options, optimization=replace(options.optimization, fold_constants=False),
                   storage=replace(options.storage, alias_views=False))


@dataclass(frozen=True, slots=True)
class Executable:
    """A compiled specialization, including native cache provenance when used."""

    compilation: Compilation
    module: rv64.Module
    cache_key: str | None
    cache_hit: bool

    def __post_init__(self):
        require(type(self.compilation) is Compilation and type(self.module) is rv64.Module,
                "expected a compiled specialization and RV64 module")
        require(self.module.plan.source == self.compilation.graph, "RV64 source graph mismatch")
        flag(self.cache_hit, "cache_hit")
        require(not self.cache_hit or self.cache_key is not None, "missing native cache key")

    def describe(self) -> dict:
        return {
            "kernel_key": self.compilation.key(),
            "cache_key": self.cache_key,
            "cache_hit": self.cache_hit,
            "module_sha256": self.module.digest(),
            "plan_sha256": self.module.plan.digest(),
        }


@dataclass(frozen=True, slots=True)
class Native:
    """A request to run device code, optionally followed by an independent oracle check."""

    device: SimX
    options: rv64.Options | None = None
    writeback: bool = False
    compare: rv64.Tolerance | None = None
    check_limits: reference.Limits = reference.Limits()
    require_cached: bool = False
    expected_module: str | None = None
    destination: str | Path | None = None
    timeout_s: int = 120

    def __post_init__(self):
        require(type(self.device) is SimX, "native launch requires a SimX session")
        require(self.options is None or type(self.options) is rv64.Options, "expected RV64 options")
        flag(self.writeback, "writeback")
        flag(self.require_cached, "require_cached")
        require(self.compare is None or type(self.compare) is rv64.Tolerance,
                "expected an explicit RV64 comparison tolerance")
        require(type(self.check_limits) is reference.Limits, "expected CPU verification limits")
        require(self.destination is None or isinstance(self.destination, (str, Path)),
                "expected run destination path")
        require(self.expected_module is None or type(self.expected_module) is str,
                "expected a hexadecimal module digest")
        positive(self.timeout_s, "launch timeout")


@dataclass(frozen=True, slots=True)
class Report:
    compilation: Compilation
    outputs: Mapping[str, Tensor]
    copied: bool
    executable: Executable | None = None
    result: rv64.Result | None = None
    comparisons: tuple[rv64.Comparison, ...] = ()

    @property
    def target(self) -> str:
        return "reference" if self.result is None else "simx-rv64"

    @property
    def profile(self) -> rv64.Profile:
        require(self.result is not None, "a host reference evaluation has no device profile")
        return rv64.Profile(self.executable.module, self.result)

    def describe(self) -> dict:
        record = {
            "target": self.target,
            "kernel_key": self.compilation.key(),
            "writeback": self.copied,
            "outputs": {name: {"type": type_record(tensor.type), "sha256": tensor.digest()}
                        for name, tensor in self.outputs.items()},
        }
        if self.result is not None:
            record.update(
                executable=self.executable.describe(), run_sha256=self.result.digest(),
                progress=self.result.progress.describe(),
                metrics=self.result.metrics.describe(),
                comparisons=[check.describe() for check in self.comparisons],
            )
        return record


class SimX:
    """Compile against a configured RV64 application build and a matching tile runtime."""

    def __init__(self, environment: rv64.Environment, *, cache: str | Path | None = None,
                 build_timeout_s: int = 120):
        require(type(environment) is rv64.Environment, "expected a configured RV64 environment")
        self.environment = environment
        self.cache = None if cache is None else rv64.Cache(cache, environment)
        self._timeout = positive(build_timeout_s, "build timeout")
        self._mutex = threading.RLock()
        self._session = rv64.Session(environment, build_timeout_s=build_timeout_s)
        self._active = False

    def __copy__(self):
        raise TypeError("SimX sessions cannot be copied")

    def __deepcopy__(self, memo):
        raise TypeError("SimX sessions cannot be copied")

    def __enter__(self) -> SimX:
        with self._mutex:
            require(not self._active, "SimX session already open")
            self._session.__enter__()
            self._active = True
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        with self._mutex:
            self._active = False
            self._session.close()

    def launch(self, options: rv64.Options | None = None, **settings) -> Native:
        return Native(self, options, **settings)

    def compile(self, compilation: Compilation, options: rv64.Options | None = None, *,
                require_cached: bool = False, expected_module: str | None = None) -> Executable:
        require(type(compilation) is Compilation, "expected a JIT specialization")
        flag(require_cached, "require_cached")
        actual = default_options(compilation) if options is None else options
        if self.cache is not None:
            cached = self.cache.compile(compilation.graph, actual, timeout_s=self._timeout,
                                        require_cached=require_cached, expected_sha256=expected_module)
            return Executable(compilation, cached.module, cached.entry.key, cached.hit)
        require(not require_cached and expected_module is None, "no native cache selected")
        built = rv64.compile_native(compilation.graph, self.environment, actual, timeout_s=self._timeout)
        return Executable(compilation, built, None, False)

    def _dispatch(self, kernel: Compilation, inputs: Mapping[str, Tensor], request: Native,
                  executable: Executable | None):
        with self._mutex:
            require(self._active, "use the selected SimX session in a with block")
            if executable is None:
                executable = self.compile(kernel, request.options, require_cached=request.require_cached,
                                          expected_module=request.expected_module)
            else:
                require(type(executable) is Executable and kernel is executable.compilation,
                        "executable belongs to another specialization")
                require(request.options is None or request.options == executable.module.plan.options,
                        "executable uses other options")
                require(not request.require_cached or executable.cache_hit,
                        "supplied executable did not originate from a cache hit")
                require(request.expected_module is None or request.expected_module == executable.module.digest(),
                        "unexpected executable digest")
            result = self._session.run(executable.module, inputs, request.destination, timeout_s=request.timeout_s)
            return executable, result

    def run(self, executable: Executable, arguments: Mapping[str, object], **settings) -> Report:
        """Reuse an in-memory executable, still checking the runner and module every time."""
        require(type(executable) is Executable, "expected a compiled kernel")
        return execute(executable.compilation, arguments, self.launch(**settings), executable)


def execute(compilation: Compilation, arguments: Mapping[str, object], launch: Reference | Native,
            executable: Executable | None = None) -> Report:
    require(type(compilation) is Compilation, "expected a JIT specialization")
    require(type(launch) in (Reference, Native), "select Reference() or a SimX launch")
    require(isinstance(arguments, Mapping), "provide arguments by name")
    bound = dict(arguments)
    inputs = compilation.inputs(bound)
    if launch.writeback:
        targets = {name: compilation.signature.named(name).spec for name in compilation.output_names}
        destinations(targets, bound)
    result = None
    checks = ()
    if type(launch) is Reference:
        require(executable is None, "reference execution does not accept a device module")
        values = reference.evaluate(compilation.graph, inputs, limits=launch.limits)
    else:
        if launch.compare is not None:
            launch.check_limits.check(compilation.graph)
        executable, result = launch.device._dispatch(compilation, inputs, launch, executable)
        values = result.outputs
        if launch.compare is not None:
            checks = rv64.compare_graph(compilation.graph, inputs, values, launch.compare,
                                        limits=launch.check_limits)
    outputs = compilation.outputs(values)
    if launch.writeback:
        writeback(outputs, bound)
    return Report(compilation, MappingProxyType(outputs), launch.writeback, executable, result, checks)
