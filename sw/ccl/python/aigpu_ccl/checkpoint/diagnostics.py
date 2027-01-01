# SPDX-License-Identifier: Apache-2.0
"""Cross-vault, topology-independent checkpoint diagnostics."""

from __future__ import annotations

from bisect import bisect_left
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from fractions import Fraction
import json
from math import prod

import numpy as np

from aigpu_drm.tensor import Scalar

from .._util import instance
from ..managed import Budget
from ..replicated.buffers import allocate
from . import manifest
from .catalog import Revision
from .compare import _coordinate
from .numerics import Arithmetic, Rules, Tolerance
from .recover import Cost, Restore

_TILE = 8192


def _ratio(value):
    if value is None:
        return None
    return {"numerator": value.numerator, "denominator": value.denominator}


@dataclass(frozen=True, slots=True)
class Sample:
    """First failing component of one logical element. Hex encodings are unsigned bit words."""

    position: tuple[int, ...]
    component: int
    left: str
    right: str
    reason: str
    absolute: Fraction | None
    relative: Fraction | None
    ulps: int | None

    def as_dict(self):
        return {
            "position": list(self.position), "component": self.component,
            "left": self.left, "right": self.right, "reason": self.reason,
            "absolute": _ratio(self.absolute), "relative": _ratio(self.relative), "ulps": self.ulps,
        }


@dataclass(frozen=True, slots=True)
class FieldReport:
    """Storage changes, numerical failures and extrema over finite component pairs."""

    name: str
    shape: tuple[int, ...]
    scalar: Scalar
    rule: Tolerance | None
    changed: int
    bytes: int
    failures: int
    failed_components: int
    nonfinite: int
    opposite_zeros: int
    from_zero: int
    absolute: Fraction | None
    relative: Fraction | None
    ulps: int | None
    first: tuple[int, ...] | None
    last: tuple[int, ...] | None
    samples: tuple[Sample, ...]

    @property
    def elements(self):
        return prod(self.shape)

    @property
    def equal(self):
        return self.changed == 0

    @property
    def passed(self):
        return self.failures == 0

    def as_dict(self):
        return {
            "name": self.name, "shape": list(self.shape), "scalar": self.scalar.value,
            "tolerance": None if self.rule is None else asdict(self.rule),
            "elements": self.elements, "changed": self.changed, "changed_bytes": self.bytes,
            "failures": self.failures, "failed_components": self.failed_components,
            "nonfinite": self.nonfinite, "opposite_zeros": self.opposite_zeros,
            "from_zero": self.from_zero, "absolute": _ratio(self.absolute),
            "relative": _ratio(self.relative), "ulps": self.ulps,
            "first": list(self.first) if self.first is not None else None,
            "last": list(self.last) if self.last is not None else None,
            "samples": [entry.as_dict() for entry in self.samples],
        }


@dataclass(frozen=True, slots=True)
class Diagnostics:
    """Two observed revisions and exact resource costs at the selected comparison placement."""

    left: Revision
    right: Revision
    fields: tuple[FieldReport, ...]
    reads: tuple[tuple[Cost, Cost], ...]
    arrays: int

    @property
    def equal(self):
        """Every logical storage bit agrees."""
        return all(field.equal for field in self.fields)

    @property
    def passed(self):
        """All selected rules pass. May differ from exact storage equality in either direction."""
        return all(field.passed for field in self.fields)

    @property
    def failures(self):
        return sum(field.failures for field in self.fields)

    @property
    def bytes(self):
        return sum(field.bytes for field in self.fields)

    @property
    def changed(self):
        return sum(field.changed for field in self.fields)

    @property
    def io(self):
        return sum(left.bytes + right.bytes for left, right in self.reads)

    def as_dict(self):
        return {
            "left": _identity(self.left), "right": _identity(self.right),
            "fields": [field.as_dict() for field in self.fields],
            "reads": [[_traffic(a), _traffic(b)] for a, b in self.reads],
            "arrays": self.arrays, "io": self.io, "changed_bytes": self.bytes,
            "changed": self.changed, "failures": self.failures, "equal": self.equal,
            "passed": self.passed,
        }

    def json(self):
        return json.dumps(self.as_dict(), allow_nan=False, separators=(",", ":"), sort_keys=True)


def _identity(entry):
    return {
        "nonce": entry.nonce.hex(), "number": entry.number, "generation": entry.generation,
        "label": entry.label, "kind": entry.kind, "ranks": entry.ranks,
        "logical": entry.logical, "bytes": entry.bytes,
    }


def _traffic(cost):
    return {
        "rank": cost.rank, "bytes": cost.bytes, "logical": cost.logical,
        "decoded": cost.decoded, "selected": cost.selected, "skipped": cost.skipped,
    }


class _Peaks:
    """Maintain the maximal exact ratios without constructing a Fraction for every element."""

    def __init__(self):
        self.maximum = self.distance = self.top = self.from_zero = 0
        self.bottom = 1
        self.nonfinite = self.opposite = 0

    def observe(self, result):
        self.nonfinite += result.special
        self.opposite += result.zero_sign
        if result.absolute is None:
            return
        delta, reference = result.absolute, result.reference
        self.maximum = max(delta, self.maximum)
        if result.ulps is not None:
            self.distance = max(self.distance, result.ulps)
        if reference == 0:
            self.from_zero += int(delta != 0)
        elif delta * self.bottom > self.top * reference:
            self.top, self.bottom = delta, reference

    def metrics(self, arithmetic, elements):
        if (arithmetic.scalar is Scalar.BOOL
                or self.nonfinite == elements * arithmetic.components):
            return None, None, None
        return (Fraction(self.maximum, arithmetic.unit), Fraction(self.top, self.bottom),
                self.distance if arithmetic.spec is not None else None)


class _Counter:
    def __init__(self, name, field, policy, capacity):
        self.name = name
        self.field = field
        self.math = Arithmetic(field.scalar, policy)
        self.capacity = capacity
        self.samples = []
        self.first = self.last = None
        self.bytes = self.changed = self.failures = self.components = 0
        self.peaks = _Peaks()

    def _sample(self, where, component, a, b, result):
        self.first = where if self.first is None else min(self.first, where)
        self.last = where if self.last is None else max(self.last, where)
        index = bisect_left(self.samples, where, key=lambda item: item.position)
        if index >= self.capacity:
            return
        width = self.math.width * 2
        delta = result.absolute
        absolute = None if delta is None else Fraction(delta, self.math.unit)
        relative = Fraction(delta, result.reference) if result.reference else None
        item = Sample(where, component, f"{a:0{width}x}", f"{b:0{width}x}", result.reason,
                      absolute, relative, result.ulps)
        self.samples.insert(index, item)
        if len(self.samples) > self.capacity:
            self.samples.pop()

    def update(self, rank, left, right):
        math = self.math
        box = self.field.mapping.local(rank)
        a = left.reshape(-1).view(math.dtype)
        b = right.reshape(-1).view(math.dtype)
        width = _TILE * math.components
        for start in range(0, a.size, width):
            self._tile(box, start, a[start:start + width], b[start:start + width])

    def _tile(self, box, start, left, right):
        math = self.math
        self.bytes += int(np.count_nonzero(left.view("u1") != right.view("u1")))
        changed = failed = None
        for at in math.candidates(left, right):
            # Complex components are adjacent. Tiles never split an
            # element so both counts below are per logical element.
            element, component = divmod(start + int(at), math.components)
            a, b = int(left[at]), int(right[at])
            if a != b and changed != element:
                self.changed += 1
                changed = element
            decision = math.check(a, b)
            self.peaks.observe(decision)
            if decision.reason is None:
                continue
            self.components += 1
            if failed != element:
                failed = element
                self.failures += 1
                where = _coordinate(box, element, self.field.single)
                self._sample(where, component, a, b, decision)

    def result(self):
        metrics = self.peaks.metrics(self.math, prod(self.field.shape))
        return FieldReport(
            self.name, self.field.shape, self.field.scalar, self.math.rule,
            self.changed, self.bytes, self.failures, self.components,
            self.peaks.nonfinite, self.peaks.opposite, self.peaks.from_zero, *metrics,
            self.first, self.last, tuple(self.samples),
        )


def _charge(local, a, b, counters, budget):
    masks = 0
    for name, spec in local.layouts.items():
        budget.tensor.admit(spec)
        math = counters[name].math
        elements = min(prod(spec.shape), _TILE)
        # The largest temporary phase either compares bytes, computes
        # unsigned component magnitudes with two masks, or extracts
        # candidate indices. Index extraction releases its mask before
        # entering the scalar loop.
        width = max(math.width + 2, np.dtype(np.intp).itemsize + 1)
        masks = max(masks, elements * math.components * width)
    demand = 2 * local.logical_bytes + max(masks, a.demand(local.rank), b.demand(local.rank))
    budget.admit(demand)
    return demand


def _partition(directories, local, a, b, counters):
    left, right = allocate(local), allocate(local)
    first = a.walk(directories[0], local.rank, left)
    second = b.walk(directories[1], local.rank, right)
    for name in left:
        counters[name].update(local.rank, left[name], right[name])
    return first, second


def compare(left, right, rules, placement, limits, budget):
    instance(rules, Rules, "comparison rules")
    instance(budget, Budget, "comparison budget")
    with ExitStack() as locks:
        # Acquire in filesystem identity order, including for callers
        # comparing the same two vaults in opposite directions.
        points = sorted((left, right), key=lambda point: point.vault.identity)
        held = {}
        for point in points:
            if id(point) not in held:
                held[id(point)] = locks.enter_context(point._pin())[0]
        directories = held[id(left)], held[id(right)]
        first = manifest.load(directories[0], left.entry)
        second = manifest.load(directories[1], right.entry)
        first.schema.check(second.schema)
        if placement is None:
            placement = second.schema.storage
        a, b = Restore(first, placement, limits), Restore(second, placement, limits)
        selected = rules.resolve(placement)
        counters = {key: _Counter(key, field, selected[key], rules.samples)
                    for key, field in placement.items()}
        arrays = max(_charge(placement.local(i), a, b, counters, budget)
                     for i in range(placement.size))
        reads = tuple(_partition(directories, placement.local(i), a, b, counters)
                      for i in range(placement.size))
        fields = tuple(item.result() for item in counters.values())
        return Diagnostics(left.entry, right.entry, fields, reads, arrays)
