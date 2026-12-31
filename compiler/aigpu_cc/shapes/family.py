# SPDX-License-Identifier: Apache-2.0
"""Explicit target dispatch and bounded reuse of fully checked static variants."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterator, Mapping
from concurrent.futures import Future
from dataclasses import dataclass
import threading

from ..bundle import Bundle
from ..ir import ArithmeticFault, InvalidIR, Tensor
from ..ir.types import MAX_ADDRESS, integer
from ..program import Execution, Options
from .template import ShapeTemplate


@dataclass(frozen=True, slots=True)
class Variant:
    dimensions: tuple[tuple[str, int], ...]
    bundle_sha256: str
    strategy: str
    input_bytes: int
    output_bytes: int
    arena_bytes: int
    commands: int
    pairs: int

    @classmethod
    def from_bundle(cls, assignment, bundle):
        source = bundle.source
        plan = bundle.program.scheduled.plan
        return cls(
            tuple(sorted(assignment.items())), bundle.digest(),
            bundle.program.scheduled.strategy,
            sum(v.type.nbytes for v in source.inputs),
            sum(source.types[n].nbytes for n in source.outputs),
            plan.nbytes, bundle.program.calls, bundle.program.pairs,
        )


@dataclass(frozen=True, slots=True)
class Rejection:
    dimensions: tuple[tuple[str, int], ...]
    reason: str


@dataclass(frozen=True, slots=True)
class CacheInfo:
    entries: int
    encoded_bytes: int
    pending: int
    hits: int
    builds: int
    waited: int
    rejected: int
    evictions: int
    bypassed: int


class Family:
    """Compile on demand and share completed immutable bundles across callers.

    Variants are identified by the ordered integer shape vector within this
    template and options object. Cache size is charged in canonical encoded
    bundle bytes, independent of Python object overhead and runtime arenas.
    """

    def __init__(self, template: ShapeTemplate, options: Options, *,
                 max_entries: int = 32, max_encoded_bytes: int = 128 << 20):
        if type(template) is not ShapeTemplate or type(options) is not Options:
            raise InvalidIR("a family requires a shape template and explicit compiler options")
        self._template = template
        self._options = options
        self._capacity = integer(max_entries, "max_entries", 1, 65536)
        self._budget = integer(max_encoded_bytes, "max_encoded_bytes", 1, MAX_ADDRESS)
        self._lock = threading.Lock()
        self._cache = OrderedDict()
        self._pending: dict[tuple[int, tuple[int, ...]], Future[Bundle]] = {}
        self._generation = 0
        self._bytes = 0
        self._hits = 0
        self._builds = 0
        self._waited = 0
        self._rejected = 0
        self._evictions = 0
        self._bypassed = 0

    @property
    def template(self) -> ShapeTemplate:
        return self._template

    @property
    def options(self) -> Options:
        return self._options

    def cache_info(self) -> CacheInfo:
        with self._lock:
            return CacheInfo(len(self._cache), self._bytes, len(self._pending), self._hits,
                             self._builds, self._waited, self._rejected, self._evictions, self._bypassed)

    def clear(self):
        """Keep current callers alive, and prevent their in-flight results from repopulating the cache."""
        with self._lock:
            self._generation += 1
            self._cache.clear()
            self._bytes = 0

    def cached(self) -> tuple[dict[str, int], ...]:
        """Shape assignments in eviction order, oldest first."""
        with self._lock:
            keys = tuple(self._cache)
        return tuple(dict(zip(self._template.defaults, key)) for key in keys)

    def _insert(self, key, bundle, size):
        while self._cache and (len(self._cache) >= self._capacity or self._bytes + size > self._budget):
            _, (_, charge) = self._cache.popitem(last=False)
            self._bytes -= charge
            self._evictions += 1
        self._cache[key] = bundle, size
        self._bytes += size

    def compile(self, assignment: Mapping[str, int], *, require_cached: bool = False) -> Bundle:
        """Coalesce concurrent misses for a single shape. Failed variants are never cached."""
        if type(require_cached) is not bool:
            raise InvalidIR("require_cached must be boolean")
        values = self._template.values(assignment)
        key = tuple(values.values())
        with self._lock:
            if key in self._cache:
                self._hits += 1
                self._cache.move_to_end(key)
                return self._cache[key][0]
            if require_cached:
                raise InvalidIR(f"shape {values} is not resident in the family cache")
            ticket = (self._generation, key)
            future = self._pending.get(ticket)
            owner = future is None
            if owner:
                future = Future()
                self._pending[ticket] = future
                self._builds += 1
            else:
                self._waited += 1
        if not owner:
            return future.result()
        try:
            graph = self._template.specialize(values)
            bundle = Bundle.build(graph, self._options)
            size = len(bundle.encode())
            with self._lock:
                if ticket[0] == self._generation and size <= self._budget:
                    self._insert(key, bundle, size)
                else:
                    self._bypassed += 1
                del self._pending[ticket]
        except BaseException as exc:
            with self._lock:
                self._pending.pop(ticket, None)
                self._rejected += 1
            future.set_exception(exc)
            raise
        future.set_result(bundle)
        return bundle

    def run(self, inputs: Mapping[str, Tensor], *, require_cached: bool = False, **kwargs) -> Execution:
        """Dispatch by exact shape. Execution arguments follow Program.run."""
        supplied = dict(inputs)
        values = self._template.match(supplied)
        bundle = self.compile(values, require_cached=require_cached)
        return bundle.program.run(supplied, **kwargs)

    def audit(self, *, limit: int = 256) -> Iterator[Variant | Rejection]:
        """Compile a complete finite grid and report every rejection along with valid plans."""
        for point in self._template.grid(limit=limit):
            try:
                variant = Variant.from_bundle(point, self.compile(point))
            except (InvalidIR, ArithmeticFault) as exc:
                yield Rejection(tuple(point.items()), str(exc))
            else:
                yield variant
