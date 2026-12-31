# SPDX-License-Identifier: Apache-2.0
"""Explicit, independent comparison with the unscheduled graph's CPU oracle."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import sys
from typing import Mapping

import numpy as np

from ..ir import DType, Graph, InvalidIR, Tensor
from ..ir.shape import MOVEMENT
from ..reference import Limits, evaluate


@dataclass(frozen=True, slots=True)
class Tolerance:
    """Zero tolerances select raw-byte equality, including both signs of zero."""

    rtol: float = 0.0
    atol: float = 0.0
    equal_nan: bool = False

    def __post_init__(self):
        for key in ("atol", "rtol"):
            value = getattr(self, key)
            if type(value) not in (int, float) or not 0 <= value <= sys.float_info.max:
                raise InvalidIR(f"expected a finite nonnegative {key}")
            object.__setattr__(self, key, float(value))
        if type(self.equal_nan) is not bool:
            raise InvalidIR("equal_nan must be boolean")

    @property
    def numerical(self) -> bool:
        return self.atol > 0 or self.rtol > 0


@dataclass(frozen=True, slots=True)
class Comparison:
    name: str
    reference_sha256: str
    device_sha256: str
    elements: int
    different_bits: int
    unacceptable: int
    first_mismatch: tuple[int, ...] | None
    max_absolute_finite: float
    max_relative_nonzero_finite: float

    @property
    def exact(self) -> bool:
        return self.different_bits == 0

    @property
    def passed(self) -> bool:
        return self.unacceptable == 0

    def describe(self) -> dict:
        return {**asdict(self), "exact": self.exact, "passed": self.passed}


class Mismatch(ArithmeticError):
    """A returned device value failed the requested independent check."""

    def __init__(self, comparisons: tuple[Comparison, ...]):
        self.comparisons = comparisons
        bad = next(c for c in comparisons if not c.passed)
        super().__init__(f"{bad.name}: {bad.unacceptable} unacceptable elements, "
                         f"first mismatch at {bad.first_mismatch}")


def _flat(data: Tensor, start: int, stop: int):
    spec = data.type
    words = np.frombuffer(data.data, dtype=f"<u{spec.dtype.bytes}")
    return words.reshape(spec.physical_shape).transpose(spec.storage_order).flat[start:stop]


def _widen(words, dtype: DType):
    if dtype == DType.BF16:
        high = words.astype("<u4")
        high <<= 16
        source = high.view("<f4")
    else:
        source = words.view("<f2" if dtype == DType.FP16 else "<f4")
    with np.errstate(invalid="ignore"):
        return source.astype(np.float64)


def compare_tensor(name: str, reference: Tensor, actual: Tensor,
                   tolerance: Tolerance = Tolerance()) -> Comparison:
    """Bound comparison scratch to blocks of 64K elements in logical C order."""
    if type(tolerance) is not Tolerance:
        raise InvalidIR("expected an explicit floating-point comparison policy")
    if type(reference) is not Tensor or type(actual) is not Tensor or reference.type != actual.type:
        raise InvalidIR(f"{name}: output tensor type mismatch")
    spec = reference.type
    a_hash = reference.digest()
    b_hash = actual.digest()
    if reference.data == actual.data:
        return Comparison(name, a_hash, b_hash, spec.numel, 0, 0, None, 0.0, 0.0)
    different_bits = unacceptable = 0
    first = None
    max_abs = max_rel = 0.0
    chunk = 65536
    for start in range(0, spec.numel, chunk):
        stop = min(start + chunk, spec.numel)
        ref = _flat(reference, start, stop)
        got = _flat(actual, start, stop)
        unequal = ref != got
        different_bits += int(np.count_nonzero(unequal))
        if spec.dtype.floating:
            left = _widen(ref, spec.dtype)
            right = _widen(got, spec.dtype)
            finite = np.isfinite(left) & np.isfinite(right)
            expected = np.abs(left[finite])
            delta = np.abs(left[finite] - right[finite])
            max_abs = max(max_abs, float(delta.max(initial=0.0)))
            nonzero = expected > 0
            relative = delta[nonzero] / expected[nonzero]
            max_rel = max(max_rel, float(relative.max(initial=0.0)))
            if tolerance.numerical:
                with np.errstate(over="ignore"):
                    unequal[finite] = delta > tolerance.atol + tolerance.rtol * expected
            if tolerance.equal_nan:
                unequal[np.isnan(left) & np.isnan(right)] = False
        count = int(np.count_nonzero(unequal))
        if count and first is None:
            index = start + int(np.argmax(unequal))
            first = tuple(int(i) for i in np.unravel_index(index, spec.shape))
        unacceptable += count
    return Comparison(name, a_hash, b_hash, spec.numel, different_bits, unacceptable,
                      first, max_abs, max_rel)


def compare_graph(graph: Graph, inputs: Mapping[str, Tensor], outputs: Mapping[str, Tensor],
                  tolerance: Tolerance = Tolerance(), *, limits: Limits = Limits()) -> tuple[Comparison, ...]:
    """Movement-only paths and nonfloating results always require exact output bytes."""
    if set(outputs) != set(graph.outputs):
        raise InvalidIR("result set differs from graph outputs")
    if type(tolerance) is not Tolerance or type(limits) is not Limits:
        raise InvalidIR("expected a comparison policy and CPU reference limits")
    expected = evaluate(graph, inputs, limits=limits)
    return compare_outputs(graph, expected, outputs, tolerance)


def compare_outputs(graph: Graph, expected: Mapping[str, Tensor], outputs: Mapping[str, Tensor],
                    tolerance: Tolerance = Tolerance()) -> tuple[Comparison, ...]:
    """Apply the graph's movement and integer equality rules to a prepared oracle."""
    if set(expected) != set(graph.outputs) or set(outputs) != set(graph.outputs):
        raise InvalidIR("result set differs from graph outputs")
    if type(tolerance) is not Tolerance:
        raise InvalidIR("expected an explicit output tolerance")
    for name in graph.outputs:
        if type(expected[name]) is not Tensor or expected[name].type != graph.types[name]:
            raise InvalidIR(f"{name}: oracle tensor type mismatch")
    raw = {value.name for value in (*graph.inputs, *graph.constants)}
    for node in graph.nodes:
        if node.kind in MOVEMENT and node.kind != "scatter_add" and all(k in raw for k in node.inputs):
            raw.add(node.name)
    comparisons = tuple(
        compare_tensor(name, expected[name], outputs[name], Tolerance() if name in raw else tolerance)
        for name in graph.outputs
    )
    if not all(item.passed for item in comparisons):
        raise Mismatch(comparisons)
    return comparisons
