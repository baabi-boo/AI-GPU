# SPDX-License-Identifier: Apache-2.0
"""Bounded row diagnostics for reduction ordering, affine rounding and scale drift."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import math

import numpy as np

from ..ir import ArithmeticFault, Builder, InvalidIR, Tensor, TensorType
from ..ir.types import integer
from ..lowp import Packed
from .arithmetic import Moments, _parameters, _rows, _typed, diagnostic, encode, moments, normalize
from .routes import operand_byte
from .signature import Algorithm, Output, Problem, check_segments


@dataclass(frozen=True, slots=True)
class Example:
    """A compact logical row preserving broadcasts, storage rounding and group boundaries."""

    problem: Problem
    args: tuple[Tensor, ...]
    row: int

    def __post_init__(self):
        _typed(self.problem, self.args)
        integer(self.row, "original row", 0, (1 << 48)-1)
        if self.problem.rows != 1:
            raise InvalidIR("expected one isolated normalization row")

    def reorder(self, algorithm: Algorithm, warps: int):
        """Vary the reduction order while preserving storage and quantization choices."""
        algo = Algorithm.parse(algorithm)
        check_segments(warps)
        attrs = self.problem.operation.options
        attrs.update(algorithm=algo.value, warps=warps)
        node = replace(self.problem.operation, attrs=tuple(attrs.items()))
        return Example(Problem(node, self.problem.inputs), self.args, self.row)


def isolate(problem: Problem, args: tuple[Tensor, ...], row: int, *, max_width: int = 65536):
    """Read a single row directly from element storage without widening every BF16 tensor."""
    _typed(problem, args)
    integer(row, "normalization row", 0, problem.rows-1)
    integer(max_width, "normalization diagnostic width limit", 1, 1 << 24)
    if problem.width > max_width:
        raise InvalidIR("normalization row exceeds the diagnostic width limit")
    b = Builder("isolated")
    names = []
    values = []
    for slot, source in enumerate(args):
        stride = 1
        shape = problem.suffix
        if slot == problem.first_scale and problem.output is Output.FIXED:
            stride = problem.blocks.format.group
            shape = (*shape[:-1], problem.blocks.groups)
        dtype = source.type.dtype
        spec = TensorType(shape, dtype)
        result = bytearray(spec.nbytes)
        for index in range(spec.numel):
            feature = index
            if stride > 1:
                line, group = divmod(index, problem.blocks.groups)
                feature = line*problem.blocks.length+group*stride
            offset = operand_byte(problem, slot, row, feature)
            start = index*dtype.bytes
            result[start:start+dtype.bytes] = source.data[offset:offset+dtype.bytes]
        names.append(b.input(f"arg{slot}", spec))
        values.append(Tensor(spec, bytes(result)))
    attrs = problem.operation.options
    attrs["axis"] = 0
    value = b.op("normalize_apply", *names, name="normalized", **attrs)
    return Example(Problem.from_graph(b.finish(value), value), tuple(values), row)


def _finite(example: Example):
    p = example.problem
    with np.errstate(over="ignore", invalid="ignore"):
        source = _rows(p, example.args).reshape(-1).astype(np.float64)
        params = tuple(v.reshape(-1).astype(np.float64) for v in _parameters(p, example.args))
    if not np.isfinite(source).all() or any(not np.isfinite(v).all() for v in params):
        raise ArithmeticFault("precision study requires finite residual sums and affine parameters")
    return source, params


def _baseline(example: Example):
    """Compensated binary64 two-pass reference after the typed residual boundary."""
    p = example.problem
    source, params = _finite(example)
    mean = math.fsum(map(float, source))/p.width if p.center else 0.0
    centered = source-mean
    variance = math.fsum(float(v)*float(v) for v in centered)/p.width
    epsilon = float(np.float32(p.epsilon))
    if variance+epsilon <= 0:
        raise ArithmeticFault("precision study requires a positive normalization denominator")
    raw = centered/math.sqrt(variance+epsilon)
    if params:
        raw *= params[0]
    if len(params) > 1:
        raw += params[1]
    return raw


def _decode(example: Example, encoded: Tensor):
    p = example.problem
    if p.output is Output.FLOAT:
        return encoded.array().reshape(-1).astype(np.float64), None
    if p.output is Output.INTEGER:
        integer = encoded.array().astype(np.float64)
        scales, *zero = example.args[p.first_scale:]
        if zero:
            integer -= zero[0].array().astype(np.float64)
        return (integer*scales.array()).reshape(-1), None
    if p.bundle:
        values, scales = p.bundle.split(encoded)
    else:
        values = encoded
        scales = example.args[p.first_scale]
    packed = Packed(p.blocks, values, scales)
    return packed.unpack().array().reshape(-1).astype(np.float64), packed


@dataclass(frozen=True, slots=True)
class Errors:
    """Worst absolute error with an exact tie break by first feature."""

    changed: int
    worst: int
    expected: float
    observed: float
    absolute: float
    rms: float

    @classmethod
    def between(cls, reference, observed):
        errors = observed-reference
        worst = int(np.argmax(np.abs(errors)))
        return cls(int(np.count_nonzero(errors)), worst, float(reference[worst]), float(observed[worst]),
                   abs(float(errors[worst])),
                   math.sqrt(math.fsum(float(v)*float(v) for v in errors)/errors.size))


@dataclass(frozen=True, slots=True)
class Trial:
    algorithm: Algorithm
    warps: int
    stats: Moments
    nonfinite: int
    reduction: Errors | None
    encoded: Errors | None
    noise: Errors | None
    changed_scales: int
    changed_codes: int
    result_sha256: str | None
    watched: dict | None

    def describe(self):
        record = asdict(self)
        record["stats"] = self.stats.describe()
        return record


def _compare(example: Example, baseline, expected: Tensor, reference_packed, feature):
    p = example.problem
    stats = replace(moments(p, example.args, 0), row=example.row)
    normalized = normalize(p, example.args)
    stored = normalized.array().reshape(-1).astype(np.float64)
    nonfinite = int(np.count_nonzero(~np.isfinite(stored)))
    watch = None if feature is None else {
        "feature": feature,
        "baseline": float(baseline[feature]),
        "scheduled": diagnostic(stored[feature]),
    }
    if nonfinite:
        return Trial(p.algorithm, p.warps, stats, nonfinite, None, None, None, 0, 0, None, watch)
    encoded = encode(p, normalized, example.args)
    decoded, packed = _decode(example, encoded)
    changed_scales = 0
    if packed is not None:
        expected_codes = reference_packed.values.data
        actual_codes = packed.values.data
        changed_scales = sum(a != b for a, b in zip(packed.scales.data, reference_packed.scales.data))
        mask = (1 << p.blocks.format.bits)-1
        # Count logical code changes. Comparing byte totals double
        # counts a six-bit element straddling two adjacent stores.
        def different(i):
            line, k = divmod(i, p.blocks.length)
            byte, bit = divmod(k*p.blocks.format.bits, 8)
            byte += line*p.blocks.width
            a = int.from_bytes(expected_codes[byte:byte+2], "little")
            b = int.from_bytes(actual_codes[byte:byte+2], "little")
            return bool(((a ^ b) >> bit) & mask)
        changed_codes = sum(different(i) for i in range(p.width)) if expected_codes != actual_codes else 0
    else:
        unit = encoded.type.dtype.bytes
        changed_codes = sum(expected.data[i:i+unit] != encoded.data[i:i+unit]
                            for i in range(0, len(encoded.data), unit))
    if watch is not None:
        watch["reconstructed"] = float(decoded[feature])
        coords = tuple(int(t) for t in np.unravel_index(feature, p.source.shape))
        if packed is not None:
            watch["baseline_code"] = asdict(reference_packed.sample(coords))
            watch["scheduled_code"] = asdict(packed.sample(coords))
        elif p.output is Output.INTEGER:
            watch["baseline_code"] = int(expected.array()[coords])
            watch["scheduled_code"] = int(encoded.array()[coords])
    return Trial(p.algorithm, p.warps, stats, 0, Errors.between(baseline, stored),
                 Errors.between(baseline, decoded), Errors.between(stored, decoded),
                 changed_scales, changed_codes, encoded.digest(), watch)


@dataclass(frozen=True, slots=True)
class Study:
    row: int
    features: int
    reference_sha256: str
    storage_floor: Errors
    encoding_floor: Errors
    trials: tuple[Trial, ...]

    def describe(self):
        return {
            "baseline": "compensated-fp64-after-residual-rounding",
            "row": self.row,
            "features": self.features,
            "reference_row_sha256": self.reference_sha256,
            "storage_only": asdict(self.storage_floor),
            "storage_and_codec": asdict(self.encoding_floor),
            "trials": [t.describe() for t in self.trials],
        }


def study(example: Example, *, feature: int | None = None,
          choices: tuple[tuple[Algorithm, int], ...] | None = None):
    """Compare selected summation schedules against an independent binary64 target.

    The baseline codec rounds through the declared element type. The
    final errors include that same cast in each variant. A variant with
    nonfinite normalized features is recorded without running a codec.
    """
    if type(example) is not Example:
        raise InvalidIR("expected an isolated normalization row")
    p = example.problem
    if feature is not None:
        integer(feature, "watched normalization feature", 0, p.width-1)
    if choices is None:
        choices = tuple((a, p.warps) for a in Algorithm)
    if (type(choices) is not tuple or not 1 <= len(choices) <= 12
            or any(type(c) is not tuple or len(c) != 2 for c in choices)):
        raise InvalidIR("expected one to twelve normalization precision choices")
    variants = tuple(example.reorder(*choice) for choice in choices)
    if len(variants) != len({v.problem.operation for v in variants}):
        raise InvalidIR("duplicate normalization precision choice")
    raw = _baseline(example)
    with np.errstate(over="ignore"):
        rounded = Tensor.from_array(raw.astype(np.float32).reshape(p.source.shape), p.source)
    cast = rounded.array().reshape(-1).astype(np.float64)
    if not np.isfinite(cast).all():
        raise ArithmeticFault("reference normalization cannot be represented in the requested dtype")
    expected = encode(p, rounded, example.args)
    decoded, packed = _decode(example, expected)
    trials = tuple(_compare(v, raw, expected, packed, feature) for v in variants)
    return Study(example.row, p.width, expected.digest(), Errors.between(raw, cast),
                 Errors.between(raw, decoded), trials)
