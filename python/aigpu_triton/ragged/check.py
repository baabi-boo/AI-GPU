# SPDX-License-Identifier: Apache-2.0
"""Independent compact-row oracles and first-error witnesses in original coordinates."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from types import MappingProxyType
from typing import Mapping

import numpy as np

from aigpu_cc import DType, Tensor, rv64
from aigpu_cc.ir import ArithmeticFault

from ..contracts import require
from .operations import Kind
from .program import Call, _finite, _raw
from .result import Result, _allocate, _freeze


def _read(value, window):
    raw = _raw(value)[window]
    if value.type.dtype is DType.BF16:
        return (raw.astype("<u4") << 16).view("<f4")
    return raw


def _moments(out, row, x):
    if len(x):
        values = x.astype(np.float64)
        total = math.fsum(values)
        mean = total/len(values)
        variance = math.fsum((values-mean)**2)/len(values)
        low = int(np.argmin(x))
        high = int(np.argmax(x))
        minimum, maximum = x[low], x[high]
    else:
        total = mean = variance = minimum = maximum = 0.
        low = high = -1
    out["totals"][row] = total
    out["means"][row] = mean
    out["variances"][row] = variance
    out["minima"][row] = minimum
    out["maxima"][row] = maximum
    out["imin"][row] = low
    out["imax"][row] = high


def _ranking(out, row, x, k, high):
    selected = np.argsort(-x if high else x, kind="stable")[:k]
    ids = out["ids"][row]
    scores = out["scores"][row]
    ids.fill(-1)
    scores.fill(0)
    ids[:len(selected)] = selected
    scores[:len(selected)] = x[selected]


def _normalize(out, row, x, window, gradients):
    if not len(x):
        if gradients is None:
            out["peak"][row] = 0.
            out["log_partition"][row] = 0.
        return
    peak = int(np.argmax(x))
    anchor = float(x[peak])
    mass = np.exp(x.astype(np.float64)-anchor)
    mass[peak] = 0.
    tail = math.fsum(mass)
    mass[peak] = 1.
    weights = mass/(1.+tail)
    out["probabilities"][window] = weights
    if gradients is None:
        out["peak"][row] = anchor
        out["log_partition"][row] = math.log1p(tail)
    else:
        g = _read(gradients, window).astype(np.float64)
        # Center against the maximum-probability output. This also
        # preserves a tiny nonzero derivative when its weight rounds to 1.
        centered = g-g[peak]
        weighted = math.fsum(mass*centered)/(1.+tail)
        out["dx"][window] = weights*(centered-weighted)


def _prefix(out, x, window, resets, seed, reverse):
    """A scalar reference using the sequential FP32 contract, or exact signed integers."""
    left = out["exclusive"][window]
    right = out["inclusive"][window]
    floating = left.dtype.kind == "f"
    initial = np.float32(seed) if floating else int(seed)
    carry = initial
    order = reversed(range(len(x))) if reverse else range(len(x))
    for index in order:
        if resets[index]:
            carry = np.float32(0.) if floating else 0
        left[index] = carry
        carry += np.float32(x[index]) if floating else int(x[index])
        if not floating and not -(1 << 31) <= carry < (1 << 31):
            raise ArithmeticFault("compressed row prefix exceeds I32 range")
        right[index] = carry


def _inverse(out, row, x, ticket, window):
    values = np.cumsum(x, dtype=np.int64)
    out["cumulative"][window] = values
    out["totals"][row] = values[-1] if len(values) else 0
    if ticket < 0:
        selected, start, stop = -1, 0, 0
    else:
        selected = int(np.searchsorted(values, ticket, side="right"))
        start = values[selected-1] if selected else 0
        stop = values[selected]
    out["selected"][row] = selected
    out["starts"][row] = start
    out["stops"][row] = stop


def oracle(call: Call) -> Mapping[str, Tensor]:
    """Compute directly on individual logical rows, without padding or compilation."""
    require(type(call) is Call, "expected a ragged call")
    out = _allocate(call.program)
    inputs = call.inputs
    operation = call.program.operation
    shape = call.program.shape
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        for row in range(shape.rows):
            part = shape.row(row)
            x = _read(inputs["data"], part)
            if operation.kind is Kind.MOMENTS:
                _moments(out, row, x)
            elif operation.kind is Kind.RANKING:
                _ranking(out, row, x, operation.k, operation.largest)
            elif operation.kind in (Kind.SOFTMAX, Kind.DERIVATIVE):
                _normalize(out, row, x, part, inputs.get("gradients"))
            elif operation.kind is Kind.PREFIX:
                _prefix(out, x, part, _read(inputs["resets"], part),
                        _read(inputs["seeds"], row), operation.reverse)
            else:
                _inverse(out, row, x, _read(inputs["tickets"], row), part)
    values = _freeze(call.program, out)
    for name, tensor in values.items():
        _finite(name, tensor)
    return MappingProxyType(values)


@dataclass(frozen=True, slots=True)
class Witness:
    name: str
    row: int
    index: int | None
    tile: int
    program: int
    expected: int | float
    actual: int | float

    @classmethod
    def first(cls, program, comparison, expected, actual):
        coordinate = comparison.first_mismatch
        name = comparison.name
        port = next(p for p in program.signature.outputs if p.name == name)
        if port.sample:
            row, idx = program.shape.locate(coordinate[0])
        else:
            row = coordinate[0]
            idx = coordinate[1] if port.k else None
        tile, lane = program.layout.placement[row]
        return cls(name, row, idx, tile, lane,
                   expected.array()[coordinate].item(), actual.array()[coordinate].item())


@dataclass(frozen=True, slots=True)
class Check:
    call_sha256: str
    result_sha256: str
    tolerance: rv64.Tolerance
    comparisons: tuple[rv64.Comparison, ...]
    witnesses: tuple[Witness, ...]

    @property
    def passed(self):
        return not self.witnesses

    @property
    def exact(self):
        return all(c.exact for c in self.comparisons)

    def describe(self):
        return {
            "call_sha256": self.call_sha256,
            "result_sha256": self.result_sha256,
            "tolerance": asdict(self.tolerance),
            "passed": self.passed,
            "exact": self.exact,
            "comparisons": [c.describe() for c in self.comparisons],
            "witnesses": [asdict(w) for w in self.witnesses],
        }

    def raise_for_error(self):
        if not self.passed:
            raise rv64.Mismatch(self.comparisons)


def check(call: Call, result: Result, *, tolerance=rv64.Tolerance()) -> Check:
    """Require exact indices and counts and an explicit policy for numeric drift."""
    require(type(call) is Call and type(result) is Result, "expected a call and a ragged result")
    require(type(tolerance) is rv64.Tolerance, "expected a comparison policy")
    require(result.program == call.program and result.call_sha256 == call.digest(),
            "result belongs to a different call")
    return _compare(call, result, tolerance, oracle(call))


def _compare(call, result, tolerance, expected):
    references = []
    witnesses = []
    for name, value in expected.items():
        actual = result.outputs[name]
        comparison = rv64.compare_tensor(name, value, actual, tolerance)
        if not comparison.passed:
            witnesses.append(Witness.first(call.program, comparison, value, actual))
        references.append(comparison)
    return Check(result.call_sha256, result.digest(), tolerance, tuple(references), tuple(witnesses))
