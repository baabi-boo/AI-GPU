# SPDX-License-Identifier: Apache-2.0
"""Explicit host A/B evaluation of approximate rewrites against the original graph."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import math
import sys

import numpy as np

from ..ir import DType, InvalidIR, Tensor
from ..ir.types import MAX_ADDRESS, integer
from ..reference import Limits, evaluate
from .bits import LANES
from .checkpoint import Archive
from .rewrite import Change
from .windows import _order


@dataclass(frozen=True, slots=True)
class Thresholds:
    """Unspecified numerical gates are disabled. Nonfloating outputs always require exact equality."""

    max_abs: float | None = None
    max_relative_l2: float | None = None
    min_cosine: float | None = None

    def __post_init__(self):
        for name in self.__slots__:
            number = getattr(self, name)
            if number is None:
                continue
            if type(number) not in (float, int) or abs(number) > sys.float_info.max or not math.isfinite(number):
                raise InvalidIR(f"{name} must be a finite real number")
            if name == "min_cosine":
                if not -1 <= number <= 1:
                    raise InvalidIR("minimum cosine must lie in [-1, 1]")
            elif number < 0:
                raise InvalidIR(f"{name} must be nonnegative")


@dataclass(frozen=True, slots=True)
class Difference:
    name: str
    before_sha256: str
    after_sha256: str
    elements: int
    bitwise_changes: int
    nonfinite: int
    max_abs: float
    max_position: tuple[int, ...] | None
    mae: float
    rmse: float
    relative_l2: float | None
    cosine: float | None
    rejected: tuple[str, ...]

    @property
    def accepted(self):
        return not self.rejected

    def describe(self):
        return {**asdict(self), "accepted": self.accepted}


@dataclass(frozen=True, slots=True)
class Assessment:
    policy: Thresholds
    outputs: tuple[Difference, ...]
    taps: tuple[Difference, ...]

    @property
    def accepted(self):
        return all(v.accepted for v in (*self.outputs, *self.taps))

    def describe(self):
        return {
            "execution": "cpu_reference",
            "thresholds": asdict(self.policy),
            "accepted": self.accepted,
            "outputs": [v.describe() for v in self.outputs],
            "additional_taps": [v.describe() for v in self.taps],
        }


def _widen(tile, dtype: DType):
    if dtype is DType.BF16:
        tile = (tile.astype("<u4") << 16).view("<f4")
    with np.errstate(invalid="ignore"):
        return tile.astype(np.float64)


def difference(name: str, original: Tensor, converted: Tensor, policy: Thresholds) -> Difference:
    """Measure only finite pairs numerically. Any nonfinite pair fails the gate."""
    if type(original) is not Tensor or type(converted) is not Tensor or converted.type != original.type:
        raise InvalidIR(f"{name}: cannot compare outputs of different types")
    if type(policy) is not Thresholds:
        raise InvalidIR("expected drift thresholds")
    a, b = _order(original), _order(converted)
    spec = original.type
    unsigned = f"<u{spec.dtype.bytes}"
    changes = invalid = 0
    maximum = 0.
    location = None
    source, result, products, l1, l2 = [], [], [], [], []
    for start in range(0, spec.numel, LANES):
        end = min(start+LANES, spec.numel)
        left = a.flat[start:end]
        right = b.flat[start:end]
        changes += int(np.count_nonzero(left.view(unsigned) != right.view(unsigned)))
        x = _widen(left, spec.dtype)
        y = _widen(right, spec.dtype)
        finite = np.isfinite(x) & np.isfinite(y)
        invalid += int(finite.size - np.count_nonzero(finite))
        x[~finite] = 0.
        y[~finite] = 0.
        source.append(float(np.sum(x*x)))
        result.append(float(np.sum(y*y)))
        products.append(float(np.sum(x*y)))
        delta = np.abs(x-y)
        l1.append(float(np.sum(delta)))
        l2.append(float(np.sum(delta*delta)))
        index = int(np.argmax(delta))
        if delta[index] > maximum:
            maximum = float(delta[index])
            location = tuple(int(i) for i in np.unravel_index(start+index, spec.shape))
    before = math.fsum(source)
    after = math.fsum(result)
    error = math.fsum(l2)
    count = max(1, spec.numel-invalid)
    cosine = None
    if before and after:
        cosine = min(1., max(-1., math.fsum(products)/math.sqrt(before*after)))
    relative = math.sqrt(error/before) if before else None
    failures = []
    if invalid:
        failures.append("nonfinite")
    if not spec.dtype.floating:
        if changes:
            failures.append("nonfloating result changed")
    else:
        if policy.max_abs is not None and maximum > policy.max_abs:
            failures.append("max_abs")
        if policy.max_relative_l2 is not None and error and (relative is None or relative > policy.max_relative_l2):
            failures.append("max_relative_l2")
        if policy.min_cosine is not None and error and (cosine is None or cosine < policy.min_cosine):
            failures.append("min_cosine")
    return Difference(name, original.digest(), converted.digest(), spec.numel, changes, invalid,
                      maximum, location, math.fsum(l1)/count, math.sqrt(error/count),
                      relative, cosine, tuple(failures))


def assess(change: Change, inputs: Mapping[str, Tensor], *, archive: Archive | None = None,
           policy: Thresholds = Thresholds(), taps: bool = False, limits: Limits = Limits(),
           max_results_bytes: int = 256 << 20) -> Assessment:
    """Run both live graphs. Include selected products after their full epilogues on request."""
    if (type(change) is not Change or type(taps) is not bool
            or type(policy) is not Thresholds or type(limits) is not Limits):
        raise InvalidIR("expected a rewrite and explicit comparison settings")
    source = change.selection.graph
    outputs = source.outputs
    used = set(outputs)
    extra = tuple(p.node for p in change.selection.products if taps and p.node not in used)
    names = outputs + extra
    total = 2*sum(source.types[name].nbytes for name in names)
    if total > integer(max_results_bytes, "drift results budget", 1, MAX_ADDRESS):
        raise InvalidIR("selected comparison outputs exceed results budget")
    a = source.slice(names, keep_inputs=True)
    b = change.graph.slice(names, keep_inputs=True)
    limits.check(a)
    limits.check(b)
    bound = change.replay_inputs(inputs, archive=archive)
    original = evaluate(a, inputs, limits=limits)
    converted = evaluate(b, bound, limits=limits)
    compared = tuple(difference(n, original[n], converted[n], policy) for n in names)
    count = len(outputs)
    return Assessment(policy, compared[:count], compared[count:])
