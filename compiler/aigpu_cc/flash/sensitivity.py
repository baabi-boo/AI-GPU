# SPDX-License-Identifier: Apache-2.0
"""Separate warp reduction error from normalization and destination rounding.

This is an explicit CPU experiment for one output coordinate. It compares
the scheduled FP32 score tree with a sum of the same products in binary64.
The second softmax and the attribution summaries do not use a dense
batch-sized score matrix.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import heapq
import math
from typing import Mapping

import numpy as np

from ..ir import ArithmeticFault, InvalidIR, Tensor, TensorType
from ..ir.types import integer
from ..tile.block import LANES, ceil_div
from .online import State, number, read, reduce, score
from .problem import Operand, Problem, Row


@dataclass(frozen=True, slots=True)
class Limits:
    keys: int = 65_536
    terms: int = 4_194_304
    report: int = 8

    def __post_init__(self):
        integer(self.keys, "sensitivity key limit", 1, (1 << 31)-1)
        integer(self.terms, "sensitivity term limit", 1, (1 << 63)-1)
        integer(self.report, "reported score perturbations", 0, 256)

    def check(self, problem: Problem):
        if problem.keys > self.keys or problem.width*problem.keys > self.terms:
            raise InvalidIR("attention sensitivity experiment exceeds its key or term limit")


@dataclass(frozen=True, slots=True)
class _Point:
    index: int
    value: float
    baseline: float
    scheduled: float
    dot: float
    absolute_products: float
    partial_error: float

    @property
    def error(self):
        return self.scheduled-self.baseline

    @property
    def cancellation(self):
        if self.dot == 0.0:
            return math.inf if self.absolute_products else 1.0
        return self.absolute_products/abs(self.dot)


@dataclass(frozen=True, slots=True)
class Distribution:
    """Log-normalizer split into one maximum and a log1p tail."""

    peak: float
    winner: int
    tail: float

    @classmethod
    def build(cls, scores):
        index, value = max(enumerate(scores), key=lambda x: x[1])
        tail = math.fsum(math.exp(other-value) for i, other in enumerate(scores) if i != index)
        return cls(value, index, math.log1p(tail))

    def log_probability(self, score):
        return (score-self.peak)-self.tail

    def probability(self, score):
        return math.exp(self.log_probability(score))


def _difference(left: float, right: float):
    """exp(right)-exp(left), retaining changes when both are near one."""
    if left > right:
        return math.exp(left)*math.expm1(right-left)
    return -math.exp(right)*math.expm1(left-right)


@dataclass(frozen=True, slots=True)
class Impact:
    key: int
    value: float
    baseline_score: float
    scheduled_score: float
    reduction_error: float
    cancellation: float
    baseline_probability: float
    scheduled_probability: float
    probability_change: float
    output_change: float

    @classmethod
    def build(cls, point: _Point, baseline: Distribution, scheduled: Distribution):
        left = baseline.log_probability(point.baseline)
        right = scheduled.log_probability(point.scheduled)
        change = _difference(left, right)
        return cls(point.index, point.value, point.baseline, point.scheduled,
                   point.partial_error, point.cancellation, math.exp(left), math.exp(right),
                   change, point.value*change)

    def describe(self):
        return {**asdict(self), "cancellation": number(self.cancellation),
                "score_change": self.scheduled_score-self.baseline_score}


@dataclass(frozen=True, slots=True)
class Sensitivity:
    row: Row
    channel: int
    active: int
    masked: int
    baseline_winner: int | None
    scheduled_winner: int | None
    baseline_output: float
    scheduled_output: float
    online_output: float
    stored_output: float
    max_score_change: float
    score_spread: float
    total_variation: float
    score_contribution: float
    value_span: float
    impacts: tuple[Impact, ...]

    @property
    def variation_bound(self):
        # The likelihood ratio between the two softmax distributions
        # ranges over a factor exp(max delta - min delta). Its worst
        # two-point variation is tanh((max delta - min delta) / 4).
        return math.tanh(self.score_spread/4)

    def describe(self):
        return {
            "model": "binary64-sum-versus-fp32-butterfly",
            "row": asdict(self.row),
            "channel": self.channel,
            "active": self.active,
            "masked": self.masked,
            "baseline_winner": self.baseline_winner,
            "scheduled_winner": self.scheduled_winner,
            "maximum_absolute_score_change": self.max_score_change,
            "score_error_spread": self.score_spread,
            "total_variation": self.total_variation,
            "analytical_variation_bound": self.variation_bound,
            "value_span": self.value_span,
            "analytical_score_output_bound": self.variation_bound*self.value_span,
            "baseline_output": number(self.baseline_output),
            "scheduled_output": number(self.scheduled_output),
            "online_output": number(self.online_output),
            "stored_output": number(self.stored_output),
            "score_contribution": self.score_contribution,
            "online_roundoff": number(self.online_output-self.scheduled_output),
            "destination_roundoff": number(self.stored_output-self.online_output),
            "largest_probability_changes": [impact.describe() for impact in self.impacts],
        }


def _observe(p: Problem, args, row: Row, channel: int):
    q, k, v = args[:3]
    width = ceil_div(p.width, LANES)*LANES
    query = np.zeros(width, dtype=np.float32)
    key = np.zeros(width, dtype=np.float32)
    for i in range(p.width):
        query[i] = read(q, p.offset(Operand.QUERY, row.point(i)))
    scale = float(np.float32(p.scale))
    state = State(1)
    points = []
    for index in range(p.keys):
        origin = (row.batch, row.head//p.group, index)
        value = read(v, p.offset(Operand.VALUE, (*origin, channel)))
        if not math.isfinite(value):
            raise ArithmeticFault("attention sensitivity requires finite values, including masked keys")
        for i in range(p.width):
            key[i] = read(k, p.offset(Operand.KEY, (*origin, i)))
        mask = read(args[3], p.offset(Operand.MASK, row.point(index))) if p.mask else None
        sample = score(p, row, index, reduce(query, key), mask)
        state.advance(sample, (value,))
        if not sample.structural or mask is False:
            continue
        if not math.isfinite(sample.reduction.dot) or not math.isfinite(sample.scaled):
            raise ArithmeticFault(f"key {index}: nonfinite score reduction")
        if mask == -math.inf:
            continue
        if not math.isfinite(sample.result):
            raise ArithmeticFault(f"key {index}: nonfinite active score")
        products = [float(query[i])*float(key[i]) for i in range(p.width)]
        dot = math.fsum(products)
        additive = mask if type(mask) is float else 0.0
        points.append(_Point(index, value, dot*scale+additive, sample.result, dot,
                             math.fsum(map(abs, products)), sample.reduction.dot-dot))
    stored = Tensor.from_array(state.finish(p), TensorType((1,), p.dtype))
    online = state.numerator[0]/state.mass if state.mass else (0.0 if p.allow_empty else math.nan)
    return points, float(online), read(stored, 0)


def sensitivity(problem: Problem, inputs: Mapping[str, Tensor], row: Row, channel: int, *,
                limits: Limits = Limits()) -> Sensitivity:
    """Compare one channel, using at most one row of compact per-key diagnostics."""
    if type(problem) is not Problem or type(limits) is not Limits:
        raise InvalidIR("expected an attention problem and sensitivity limits")
    problem.number(row)
    integer(channel, "attention value channel", 0, problem.channels-1)
    limits.check(problem)
    points, online, stored = _observe(problem, problem.arguments(inputs), row, channel)
    if not points:
        return Sensitivity(row, channel, 0, problem.keys, None, None, online, online, online, stored,
                           0., 0., 0., 0., 0., ())
    left = Distribution.build([point.baseline for point in points])
    right = Distribution.build([point.scheduled for point in points])
    impacts = [Impact.build(point, left, right) for point in points]
    tv = math.fsum(abs(item.probability_change) for item in impacts)/2
    changed = math.fsum(item.output_change for item in impacts)
    initial = math.fsum(item.baseline_probability*item.value for item in impacts)
    final = math.fsum(item.scheduled_probability*item.value for item in impacts)
    # Softmax is invariant to a common shift. Form each error relative
    # to one key, in a single compensated sum, before finding extrema.
    # A large common offset can otherwise round all errors to the same
    # number and imply a zero bound for distinct distributions.
    anchor = points[0]
    low = high = 0.0
    for point in points[1:]:
        relative = math.fsum((point.scheduled, -point.baseline,
                              -anchor.scheduled, anchor.baseline))
        low = min(low, relative)
        high = max(high, relative)
    span = max(point.value for point in points)-min(point.value for point in points)
    largest = heapq.nlargest(limits.report, impacts, key=lambda v: (abs(v.probability_change), -v.key))
    return Sensitivity(row, channel, len(points), problem.keys-len(points),
                       points[left.winner].index, points[right.winner].index, initial, final, online, stored,
                       max(abs(p.error) for p in points), high-low, tv, changed, span, tuple(largest))
