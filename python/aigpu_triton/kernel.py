# SPDX-License-Identifier: Apache-2.0
"""Specialize source, bind dynamic arguments and cache checked TensorIR programs."""

from __future__ import annotations

from collections import OrderedDict, Counter
from dataclasses import asdict, dataclass
import hashlib
import threading
from types import MappingProxyType
from typing import Mapping

from aigpu_cc.ir import Graph, Tensor, fingerprint, format_ir
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.ir.types import integer

from .contracts import Budget, Grid, LanguageError, Limits, Usage, require
from .frontend import Frontend, Lowered
from .linker import read_kernel
from .signature import Kind, Signature, bind
from .source import Source


def _identity(source: Source, grid: Grid, signature: Signature) -> dict:
    return {
        "format": "aigpu.jit.specialization.v1",
        "function": source.name,
        "source_sha256": source.digest,
        "grid": grid.shape,
        "arguments": signature.describe(),
    }


def _key(source: Source, grid: Grid, signature: Signature) -> str:
    return hashlib.sha256(encode_json(_identity(source, grid, signature))).hexdigest()


@dataclass(frozen=True, slots=True)
class Compilation:
    source: Source
    grid: Grid
    signature: Signature
    lowered: Lowered

    def __post_init__(self):
        require(type(self.source) is Source and type(self.signature) is Signature
                and type(self.grid) is Grid and type(self.lowered) is Lowered,
                "invalid specialization")
        require(not self.source.helper and self.graph.name == self.source.name, "graph and source names differ")
        params = tuple(arg.parameter for arg in self.signature.arguments)
        require(params == self.source.parameters, "specialization parameters differ from the source")
        for arg in self.graph.inputs:
            binding = self.signature.named(arg.name)
            require(binding.kind is not Kind.CONSTANT and binding.spec == arg.type,
                    "inconsistent lowered input")
        names = set()
        for argument, result in self.lowered.outputs:
            binding = self.signature.named(argument)
            require(binding.kind is Kind.POINTER and result in self.graph.outputs
                    and self.graph.types[result] == binding.spec and argument not in names,
                    "inconsistent lowered output")
            names.add(argument)
        require({result for _, result in self.lowered.outputs} == set(self.graph.outputs),
                "unbound graph result")

    @property
    def graph(self) -> Graph:
        return self.lowered.graph

    @property
    def usage(self) -> Usage:
        return self.lowered.usage

    @property
    def effects(self):
        return self.lowered.effects

    @property
    def calls(self):
        """Inline-call accounting, absent for a standalone definition."""
        return self.lowered.calls

    @property
    def transfers(self):
        """Commands encodable as DXA descriptors, in source memory effect order."""
        return tuple(effect.transfer for effect in self.effects if effect.transfer is not None)

    @property
    def input_names(self) -> tuple[str, ...]:
        return tuple(arg.name for arg in self.graph.inputs)

    @property
    def output_names(self) -> tuple[str, ...]:
        return tuple(name for name, _ in self.lowered.outputs)

    @property
    def payload_bytes(self) -> int:
        """Constants, transfer coordinates and serialized device call metadata."""
        constants = sum(c.type.nbytes for c in self.graph.constants)
        trace = 0 if self.calls is None else len(encode_json(self.calls.describe()))
        return constants + trace + sum(len(transfer.origins) for transfer in self.transfers)

    def key(self) -> str:
        return _key(self.source, self.grid, self.signature)

    def describe(self) -> dict:
        details = _identity(self.source, self.grid, self.signature)
        details.update(
            key=self.key(), graph_sha256=fingerprint(self.graph),
            inputs=self.input_names, outputs=dict(self.lowered.outputs),
            operations=dict(Counter(node.kind for node in self.graph.nodes)),
            usage=self.usage.describe(), payload_bytes=self.payload_bytes,
            effects=[effect.describe() for effect in self.effects],
        )
        if self.calls is not None:
            details["inlining"] = self.calls.describe()
        return details

    def text(self) -> str:
        return format_ir(self.graph)

    def inputs(self, arguments: Mapping[str, object]) -> dict[str, Tensor]:
        """Pack live inputs for direct TensorIR or native execution."""
        return self.signature.read(arguments, self.input_names)

    def outputs(self, results: Mapping[str, Tensor]) -> dict[str, Tensor]:
        require(set(results) == set(self.graph.outputs), "wrong graph result names")
        values = {}
        for argument, name in self.lowered.outputs:
            value = results[name]
            expected = self.signature.named(argument).spec
            require(type(value) is Tensor and value.type == expected,
                    f"wrong type for published buffer {argument}")
            values[argument] = value
        return values

    def run(self, arguments: Mapping[str, object], *, launch):
        from .runtime import execute

        return execute(self, arguments, launch)


@dataclass(frozen=True, slots=True)
class Statistics:
    entries: int
    payload_bytes: int
    hits: int
    builds: int
    evictions: int
    skipped: int

    def describe(self) -> dict:
        return asdict(self)


class Specializations:
    """Thread-safe per-kernel LRU with independent entry and payload caps."""

    def __init__(self, entries: int, payload_bytes: int):
        self._capacity = integer(entries, "specialization capacity", 0, 4096)
        self._limit = integer(payload_bytes, "specialization bytes", 0, 1 << 34)
        self._mutex = threading.RLock()
        self._cache: OrderedDict[str, Compilation] = OrderedDict()
        self._bytes = self._hits = self._builds = self._evictions = self._skipped = 0

    def statistics(self) -> Statistics:
        with self._mutex:
            return Statistics(len(self._cache), self._bytes, self._hits, self._builds, self._evictions,
                              self._skipped)

    def clear(self):
        with self._mutex:
            self._bytes = 0
            self._cache.clear()

    def specialize(self, source: Source, signature: Signature, budget: Budget) -> Compilation:
        key = _key(source, budget.grid, signature)
        with self._mutex:
            result = self._cache.get(key)
            if result is not None:
                self._cache.move_to_end(key)
                self._hits += 1
                return result
            lowered = Frontend(source, signature, budget).lower()
            result = Compilation(source, budget.grid, signature, lowered)
            self._builds += 1
            size = result.payload_bytes
            if not self._capacity or size > self._limit:
                self._skipped += 1
                return result
            while len(self._cache) >= self._capacity or self._bytes + size > self._limit:
                _, previous = self._cache.popitem(last=False)
                self._bytes -= previous.payload_bytes
                self._evictions += 1
            self._cache[key] = result
            self._bytes += size
            return result


@dataclass(frozen=True, slots=True)
class Bound:
    """A short-lived call. Only the immutable specialization is retained by the JIT."""

    compilation: Compilation
    arguments: Mapping[str, object]

    def run(self, launch):
        return self.compilation.run(self.arguments, launch=launch)


@dataclass(frozen=True, slots=True)
class Kernel:
    source: Source
    limits: Limits
    cache: Specializations

    @property
    def name(self):
        return self.source.name

    @property
    def parameters(self):
        return self.source.parameters

    def specialize(self, grid, args, kwargs) -> Bound:
        values = bind(self.parameters, args, kwargs)
        if callable(grid):
            # The grid callback is user-supplied host Python. It receives no tensor payloads.
            meta = {p.name: values[p.name] for p in self.parameters if p.kind is Kind.CONSTANT}
            grid = grid(MappingProxyType(meta))
        budget = Budget(self.limits, Grid.parse(grid))
        signature = Signature.infer(self.parameters, values, budget)
        variant = self.cache.specialize(self.source, signature, budget)
        runtime = {arg.name: values[arg.name] for arg in signature.runtime}
        return Bound(variant, MappingProxyType(runtime))

    def compile(self, grid, /, *args, **kwargs) -> Compilation:
        return self.specialize(grid, args, kwargs).compilation

    def __getitem__(self, grid) -> Launcher:
        return Launcher(self, grid)

    def __call__(self, *args, **kwargs):
        raise LanguageError("select a launch grid with kernel[grid](..., launch=backend)")


@dataclass(frozen=True, slots=True)
class Launcher:
    kernel: Kernel
    grid: object

    def __call__(self, *args, launch, **kwargs):
        return self.kernel.specialize(self.grid, args, kwargs).run(launch)


def _kernel(source: Source, limits: Limits, entries: int, payload_bytes: int) -> Kernel:
    require(not source.helper, "inline definitions cannot be launched")
    require(all(p.name != "launch" for p in source.parameters),
            "'launch' is reserved for the selected execution backend")
    return Kernel(source, limits, Specializations(entries, payload_bytes))


def jit(function=None, *, limits: Limits = Limits(), entries: int = 16, payload_bytes: int = 64 << 20):
    """Decorate a source-backed Python function as a device kernel."""
    def decorate(fn):
        return _kernel(Source.capture(fn, limits), limits, entries, payload_bytes)

    return decorate if function is None else decorate(function)


def from_source(code: str, *, filename: str = "<aigpu-jit>", first_line: int = 1,
                aliases: tuple[str, ...] = ("tl",), limits: Limits = Limits(),
                entries: int = 16, payload_bytes: int = 64 << 20, helpers=None) -> Kernel:
    """Read a kernel and optional preceding inline definitions, without executing the code."""
    source = read_kernel(code, filename=filename, first_line=first_line, aliases=aliases,
                         limits=limits, helpers=helpers)
    return _kernel(source, limits, entries, payload_bytes)
