# SPDX-License-Identifier: Apache-2.0
"""Exact pointwise checks, including adjoints, for tensors larger than RAM."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import asdict, dataclass
from math import prod
import struct

from aigpu_sdk.weights import WeightLimits, open_weights
from aigpu_sdk.windows import Window, read_window

from .. import rv64
from ..ir import InvalidIR, Tensor, TensorType
from ..ir.types import integer
from ..passes import einsum as es
from ..passes.einsum.oracle import _Coefficients, _UNIT

from .grid import Port
from .plan import Plan
from .storage import _check
from .traffic import Exceeded


@dataclass(frozen=True, slots=True)
class ProbeLimits:
    """Bound independent checked positions, exact factors and logical page IO."""

    positions: int = 1024
    factors: int = 1 << 22
    page_bytes: int = 4096
    pages: int = 64
    reads: int = 1 << 20
    transferred: int = 1 << 30

    def __post_init__(self):
        integer(self.positions, "positions", 1, 65536)
        integer(self.factors, "factors", 1, 1 << 36)
        integer(self.page_bytes, "page_bytes", 4, 1 << 24)
        integer(self.pages, "pages", 1, 65536)
        integer(self.reads, "reads", 1, 1 << 32)
        integer(self.transferred, "transferred", 1, 1 << 42)
        if self.pages*self.page_bytes > 1 << 30:
            raise InvalidIR("probe cache exceeds 1 GiB")


@dataclass(frozen=True, slots=True)
class Query:
    """One output coordinate, expressed in logical safetensors order."""

    name: str
    point: tuple[int, ...]

    def __post_init__(self):
        if type(self.name) is not str or type(self.point) not in (tuple, list):
            raise InvalidIR("expected name and logical coordinates")
        object.__setattr__(self, "point", tuple(self.point))

    def bind(self, plan):
        names = tuple(p.name for p in plan.outputs)
        if self.name not in names:
            raise InvalidIR(f"{self.name!r} is not a result")
        slot = names.index(self.name)
        target = plan.outputs[slot]
        if len(self.point) != len(target.term.labels):
            raise InvalidIR(f"{self.name}: coordinate rank mismatch")
        ordinal = 0
        fixed = {}
        diagonal = True
        for key, size, i in zip(target.term.labels, target.type.shape, self.point):
            ordinal = ordinal*size+integer(i, key, 0, size-1)
            if size > 1:
                if key in fixed and fixed[key] != i:
                    diagonal = False
                fixed[key] = i
        # For dX_i, remove X_i and insert seed. A singleton input
        # dimension may have represented a whole global dimension.
        factors = plan.inputs[:len(plan.equation.terms)]
        if slot:
            factors = factors[:slot-1]+factors[slot:]+(plan.inputs[-1],)
        free = tuple((k, n) for k, n in plan.equation.sizes.items() if k not in fixed)
        terms = prod(n for _, n in free) if diagonal else 0
        return Fiber(self, target, ordinal, factors, tuple(fixed.items()), free, terms)


@dataclass(frozen=True, slots=True)
class Fiber:
    """The global index assignments contributing to one selected position."""

    query: Query
    target: Port
    ordinal: int
    factors: tuple[Port, ...]
    fixed: tuple[tuple[str, int], ...]
    free: tuple[tuple[str, int], ...]
    terms: int

    @property
    def work(self):
        return self.terms*len(self.factors)

    def _addresses(self):
        invariant = dict(self.fixed)
        for ordinal in range(self.terms):
            assignments = invariant.copy()
            for key, extent in reversed(self.free):
                ordinal, assignments[key] = divmod(ordinal, extent)
            yield assignments

    def calculate(self, cache):
        value = mass = 0
        for labels in self._addresses():
            product = 1
            for operand in self.factors:
                position = tuple(0 if n == 1 else labels[k]
                                 for k, n in zip(operand.term.labels, operand.type.shape))
                product *= cache.coefficient(operand, position)
            value += product
            mass += abs(product)
        return es.Point(self.ordinal, value, mass, _UNIT*len(self.factors))


@dataclass(frozen=True, slots=True)
class Observation:
    query: Query
    terms: int
    expected: es.Point
    actual_word: int
    comparison: rv64.Comparison

    def describe(self):
        return {
            "query": asdict(self.query),
            "terms": self.terms,
            "expected": self.expected.describe(),
            "actual_bits": f"{self.actual_word:08x}",
            "comparison": self.comparison.describe(),
        }


@dataclass(frozen=True, slots=True)
class ProbeReport:
    observations: tuple[Observation, ...]
    tolerance: rv64.Tolerance
    factors: int
    reads: int
    hits: int
    transferred: int
    peak_bytes: int

    @property
    def passed(self):
        return all(o.comparison.passed for o in self.observations)

    def require(self):
        if not self.passed:
            raise rv64.Mismatch(tuple(r.comparison for r in self.observations))
        return self

    def describe(self):
        return {
            "passed": self.passed,
            "tolerance": asdict(self.tolerance),
            "factors": self.factors,
            "page_reads": self.reads,
            "page_hits": self.hits,
            "transferred": self.transferred,
            "peak_retained_bytes": self.peak_bytes,
            "observations": [item.describe() for item in self.observations],
        }


class _Cache:
    """LRU of aligned subsequences of a single physical safetensors row."""

    def __init__(self, source, result, limits):
        self.source = source
        self.result = result
        self.limits = limits
        self.items = OrderedDict()
        self.reads = self.hits = self.transferred = self.used = self.peak = 0

    def _load(self, store, port, point):
        width = port.type.dtype.bytes
        if not point:
            first = offset = 0
        else:
            count = self.limits.page_bytes//width
            first, offset = divmod(point[-1], count)
            first *= count
        key = port.name, point[:-1], first
        if key in self.items:
            self.hits += 1
            self.items.move_to_end(key)
            return self.items[key], offset
        if point:
            shape = port.type.shape
            begin = point[:-1]+(first,)
            end = tuple(i+1 for i in point[:-1])+(min(shape[-1], first+count),)
            box = Window(shape, begin, end)
        else:
            box = Window.full(())
        nbytes = box.elements*width
        if self.transferred+nbytes > self.limits.transferred:
            raise Exceeded("probe transferred", self.transferred+nbytes, self.limits.transferred)
        if self.reads == self.limits.reads:
            raise Exceeded("probe reads", self.reads+1, self.limits.reads)
        if len(self.items) == self.limits.pages:
            self.used -= len(self.items.popitem(last=False)[1].data)
        raw = read_window(store, port.name, box, max_runs=1)
        self.reads += 1
        self.transferred += nbytes
        self.used += nbytes
        self.peak = max(self.peak, self.used)
        page = _Coefficients(Tensor(TensorType((box.elements,), port.type.dtype), raw))
        self.items[key] = page
        return page, offset

    def coefficient(self, port, point):
        page, offset = self._load(self.source, port, point)
        return page[offset]

    def observation(self, item, tolerance):
        expected = item.calculate(self)
        page, offset = self._load(self.result, item.target, item.query.point)
        raw = page.data[4*offset:4*(offset+1)]
        spec = TensorType((), "fp32")
        actual, = struct.unpack("<I", raw)
        label = f"{item.query.name}{item.query.point}"
        comparison = rv64.compare_tensor(label, Tensor(spec, struct.pack("<I", expected.word)),
                                         Tensor(spec, raw), tolerance)
        return Observation(item.query, item.terms, expected, actual, comparison)


def probe(plan, directory, output, queries, *, tolerance=rv64.Tolerance(), limits=ProbeLimits()):
    """Check only selected coordinates. Each observed sum is rounded exactly once.

    A point of dx_i fixes the nonbroadcast axes of operand i. Contributing
    terms multiply every other operand by the output seed. Off-diagonal
    repeated-index positions have an empty fiber and a positive zero result.
    """
    if type(plan) is not Plan or type(limits) is not ProbeLimits or type(tolerance) is not rv64.Tolerance:
        raise InvalidIR("expected a plan, probe bounds and comparison policy")
    if type(queries) not in (list, tuple) or not 1 <= len(queries) <= limits.positions:
        raise InvalidIR("provide a nonempty list of queries within the positions limit")
    seen = set()
    fibers = []
    work = 0
    for query in queries:
        if type(query) is not Query:
            raise InvalidIR("expected an output query")
        item = query.bind(plan)
        if query in seen:
            raise InvalidIR("redundant probe position")
        seen.add(query)
        work += item.work
        if work > limits.factors:
            raise Exceeded("probe factors", work, limits.factors)
        fibers.append(item)
    io = WeightLimits(max_read=limits.page_bytes)
    with open_weights(directory, limits=io) as source, open_weights(output, limits=io) as result:
        _check(source, plan.inputs)
        _check(result, plan.outputs)
        if result.metadata.get("aigpu.stream.plan") != plan.digest():
            raise InvalidIR("output checkpoint identifies a different stream plan")
        cache = _Cache(source, result, limits)
        observations = tuple(cache.observation(item, tolerance) for item in fibers)
        return ProbeReport(observations, tolerance, work, cache.reads, cache.hits,
                           cache.transferred, cache.peak)
