# SPDX-License-Identifier: Apache-2.0
"""Explicit host implementation of the ordered and lane-partitioned reductions."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from ..ir import DType, InvalidIR, Node, Tensor
from ..ir.types import integer
from ..lowp import block_quantize, pack
from ..reference.arithmetic import quantized
from ..tile.block import LANES
from .signature import Algorithm, Output, Problem, check_segments


BUFFER = 65536


def diagnostic(value):
    value = float(value)
    if math.isfinite(value):
        return value
    return "nan" if math.isnan(value) else "-inf" if value < 0 else "+inf"


def _combine(data, axis):
    """At each exchange keep only the lower copy of each pair of equal results."""
    current = data
    while current.shape[axis] > 1:
        left, right = np.split(current, 2, axis=axis)
        current = np.add(left, right)
    return current.squeeze(axis=axis)


def _partition(values, algorithm: Algorithm, warps: int):
    """Return the per-thread accumulators before any exchanges.

    Use increasing element order in each lane. The zero-initialized
    partial preserves the signed-zero behavior of a scalar loop. Long
    rows are not padded by duplicating their full reduction domain.
    """
    lanes = 1 if algorithm is Algorithm.ORDERED else warps*LANES
    rows, width = values.shape
    chunks, tail = divmod(width, lanes)
    sums = np.zeros((rows, lanes), dtype=values.dtype)
    if chunks:
        full = values[:, :chunks*lanes].reshape(rows, chunks, lanes)
        # Accumulate carries the first element as its initial value.
        # Adding zero restores positive zero for all-negative-zero runs.
        sums[:] = np.add.accumulate(full, axis=1)[:, -1]
        sums += values.dtype.type(0)
    if tail:
        sums[:, :tail] += values[:, chunks*lanes:]
    return sums.reshape(rows, -1, 1 if algorithm is Algorithm.ORDERED else LANES)


def _sum(values, algorithm, warps):
    lanes = _partition(values, algorithm, warps)
    return _combine(_combine(lanes, 2), 1)[:, None]


@dataclass(frozen=True, slots=True)
class Reduction:
    lanes: tuple[tuple[float, ...], ...]
    partials: tuple[float, ...]
    total: float

    def describe(self):
        return {
            "lanes": [list(map(diagnostic, warp)) for warp in self.lanes],
            "warp_totals": list(map(diagnostic, self.partials)),
            "total": diagnostic(self.total),
        }


def inspect_sum(values, algorithm: Algorithm, warps: int):
    """Explain one row, exposing the exact lane and warp summation boundaries."""
    check_segments(warps)
    algorithm = Algorithm.parse(algorithm)
    dtype = np.float64 if algorithm is Algorithm.WIDE else np.float32
    row = np.asarray(values, dtype=dtype)
    if row.ndim != 1 or row.size == 0:
        raise InvalidIR("expected a nonempty feature row")
    with np.errstate(invalid="ignore", over="ignore", under="ignore"):
        lanes = _partition(row[None, :], algorithm, warps)
        partials = _combine(lanes, 2)
        total = _combine(partials, 1)
    return Reduction(tuple(tuple(map(float, part)) for part in lanes[0]),
                     tuple(map(float, partials[0])), float(total[0]))


def _typed(problem: Problem, args):
    if (type(problem) is not Problem or type(args) is not tuple
            or any(type(x) is not Tensor for x in args) or tuple(x.type for x in args) != problem.inputs):
        raise InvalidIR("expected typed normalization arguments in operand order")
    aliases = {}
    for name, tensor in zip(problem.operation.inputs, args):
        if aliases.setdefault(name, tensor) != tensor:
            raise InvalidIR("duplicate operands have differing data")


def _widen(tensor: Tensor):
    return tensor.array().astype(np.float32, copy=False)


def _round(values, spec):
    """Force a semantic storage boundary before using the result in the same kernel."""
    if spec.dtype is DType.FP32:
        return np.asarray(values, dtype=np.float32)
    return _widen(Tensor.from_array(values, spec))


def _rows(problem, args):
    x = _widen(args[0])
    if problem.residual:
        x = _round(x + _widen(args[1]), problem.source)
    return x.reshape(problem.rows, problem.width)


def _parameters(problem, args):
    return tuple(_widen(tensor).reshape(1, problem.width)
                 for tensor in args[problem.first_parameter:problem.first_scale])


def _normalize(problem, values, params):
    precision = np.float64 if problem.algorithm is Algorithm.WIDE else np.float32
    x = values.astype(precision, copy=False)
    count = precision(problem.width)
    if problem.center:
        mean = _sum(x, problem.algorithm, problem.warps)/count
        x = x-mean
    total = _sum(x*x, problem.algorithm, problem.warps)
    denominator = np.sqrt(total/count+precision(np.float32(problem.epsilon)))
    y = x/denominator
    if params:
        y *= params[0]
    if len(params) > 1:
        y += params[1]
    return y.astype(np.float32, copy=False)


def normalize(problem: Problem, args: tuple[Tensor, ...]):
    """Reconstruct the precise intermediate rounding boundary for the requested schedule."""
    _typed(problem, args)
    output = np.empty((problem.rows, problem.width), dtype=np.float32)
    chunk = max(1, BUFFER//max(problem.width, LANES*problem.warps))
    with np.errstate(invalid="ignore", over="ignore", under="ignore", divide="ignore"):
        matrix = _rows(problem, args)
        params = _parameters(problem, args)
        for row in range(0, problem.rows, chunk):
            extent = slice(row, row+chunk)
            output[extent] = _normalize(problem, matrix[extent], params)
        return Tensor.from_array(output.reshape(problem.source.shape), problem.source)


def encode(problem: Problem, values: Tensor, args: tuple[Tensor, ...]):
    """Apply the integer or microscale codec to rounded normalized values."""
    _typed(problem, args)
    if type(values) is not Tensor or values.type != problem.source:
        raise InvalidIR("intermediate normalization result has the wrong type")
    encoded = args[problem.first_scale:]
    if problem.output is Output.FLOAT:
        return values
    if problem.output is Output.INTEGER:
        result = problem.operation.type
        scales = problem.operation.inputs[problem.first_scale:]
        target = Node(problem.operation.name, "quantize", ("normalized", *scales), result,
                      (("dtype", result.dtype.value),))
        return quantized(target, (values, *encoded))
    if problem.output is Output.FIXED:
        return block_quantize(values, encoded[0], problem.blocks.format)
    packed = pack(values, problem.blocks.format)
    return problem.bundle.combine(packed.values, packed.scales)


def execute(problem: Problem, args: tuple[Tensor, ...]):
    return encode(problem, normalize(problem, args), args)


@dataclass(frozen=True, slots=True)
class Moments:
    row: int
    mean: float
    sum: Reduction | None
    square_sum: Reduction
    variance: float
    epsilon: float
    denominator: float
    baseline_mean: float | None
    baseline_variance: float | None

    def describe(self):
        return {
            "row": self.row,
            "mean": diagnostic(self.mean),
            "sum": self.sum.describe() if self.sum is not None else None,
            "squares": self.square_sum.describe(),
            "mean_square": diagnostic(self.variance),
            "epsilon": self.epsilon,
            "denominator": diagnostic(self.denominator),
            "fp64_mean": self.baseline_mean,
            "fp64_mean_square": self.baseline_variance,
        }


def moments(problem: Problem, args: tuple[Tensor, ...], row: int):
    """Compare the scheduled two-pass statistics with compensated FP64 sums."""
    _typed(problem, args)
    integer(row, "normalization row", 0, problem.rows-1)
    algo = problem.algorithm
    dtype = np.float64 if algo is Algorithm.WIDE else np.float32
    with np.errstate(invalid="ignore", over="ignore", under="ignore", divide="ignore"):
        x = _rows(problem, args)[row].astype(dtype, copy=False)
        first = inspect_sum(x, algo, problem.warps) if problem.center else None
        mean = dtype(0) if first is None else dtype(first.total)/dtype(problem.width)
        centered = x-mean
        squares = inspect_sum(centered*centered, algo, problem.warps)
        moment = dtype(squares.total)/dtype(problem.width)
        epsilon = dtype(np.float32(problem.epsilon))
        denominator = np.sqrt(moment+epsilon)
    avg = variance = None
    if np.isfinite(x).all():
        avg = math.fsum(map(float, x))/x.size if problem.center else 0.0
        variance = math.fsum((float(t)-avg)**2 for t in x)/x.size
    return Moments(row, float(mean), first, squares, float(moment), float(epsilon),
                   float(denominator), avg, variance)
