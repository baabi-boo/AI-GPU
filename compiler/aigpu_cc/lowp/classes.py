# SPDX-License-Identifier: Apache-2.0
"""Class and token stability under approximate lowering, using the final axis as logits."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
import sys

import numpy as np

from ..ir import DType, InvalidIR, Tensor, TensorType
from ..ir.types import check_name, integer
from .bits import LANES
from .drift import _widen
from .windows import _order


@dataclass(frozen=True, slots=True)
class Classification:
    """Rate and loss limits apply to every case, averaging only over non-ignored rows."""

    output: str
    top_k: int = 1
    min_match: float | None = None
    min_overlap: float | None = None
    max_mean_kl: float | None = None
    max_tv: float | None = None
    max_accuracy_drop: float | None = None
    max_loss_increase: float | None = None
    ignore_index: int = -100

    def __post_init__(self):
        check_name(self.output)
        integer(self.top_k, "top_k", 1, 256)
        integer(self.ignore_index, "ignore_index", -(1 << 31), -1)
        for key in ("min_match", "min_overlap", "max_tv", "max_accuracy_drop",
                    "max_mean_kl", "max_loss_increase"):
            value = getattr(self, key)
            if value is None:
                continue
            unit = key not in ("max_mean_kl", "max_loss_increase")
            bound = 1. if unit else sys.float_info.max
            if type(value) not in (int, float) or not 0 <= value <= bound:
                raise InvalidIR(f"{key} must be {'in [0, 1]' if unit else 'finite and nonnegative'}")

    def check(self, spec: TensorType, *, labeled: bool) -> TensorType:
        if not spec.dtype.floating or not spec.rank or spec.shape[-1] < self.top_k:
            raise InvalidIR(f"{self.output}: expected floating logits with at least {self.top_k} classes")
        if not labeled and (self.max_accuracy_drop is not None or self.max_loss_increase is not None):
            raise InvalidIR("provide labels for accuracy and cross-entropy gates")
        return TensorType(spec.shape[:-1], DType.I32)


@dataclass(frozen=True, slots=True)
class Labeled:
    baseline_correct: int
    converted_correct: int
    baseline_top_k_correct: int
    converted_top_k_correct: int
    baseline_loss: float
    converted_loss: float
    accuracy_drop: float
    loss_increase: float


@dataclass(frozen=True, slots=True)
class Scores:
    rows: int
    ignored: int
    nonfinite: int
    top_one_equal: int
    top_k_intersection: int
    top_one_retained: int
    match: float
    overlap: float
    mean_kl: float
    max_tv: float
    max_tv_position: tuple[int, ...] | None
    labeled: Labeled | None
    rejected: tuple[str, ...]

    @property
    def accepted(self):
        return not self.rejected

    def describe(self):
        return {**asdict(self), "accepted": self.accepted}


@dataclass(frozen=True, slots=True)
class _Pair:
    first: np.ndarray
    second: np.ndarray
    before: np.ndarray
    after: np.ndarray
    log_ratio: np.ndarray
    kl: np.ndarray
    tv: np.ndarray


def _probabilities(values: np.ndarray, winner: np.ndarray):
    shift = values - values.max(axis=1, keepdims=True)
    # Subtract one peak's contribution *before* summation. A dominant
    # class can have sub-epsilon loss even when all logits are FP32.
    exponent = np.exp(shift)
    index = np.arange(len(values)), winner
    exponent[index] = 0.
    log_z = np.log1p(exponent.sum(axis=1, keepdims=True))
    return shift, log_z, np.exp(shift-log_z)


def _distance(p, q, delta):
    # delta = log(q/p). Sum the nonnegative terms p log(p/q) + q - p.
    # Choose the larger probability as a factor to avoid exp overflow
    # or loss of significance when the other probability underflows.
    gap = np.abs(delta)
    exp_diff = np.expm1(-gap)
    terms = np.where(delta > 0., q*(-exp_diff-gap*np.exp(-gap)), p*(exp_diff+gap))
    # The difference expm1(d) - d also loses precision near zero.
    small = gap < 1.e-3
    d = delta[small]
    terms[small] = p[small] * d*d * (.5 + d*(1/6 + d*(1/24 + d/120)))
    variation = np.maximum(p, q) * -exp_diff
    return terms.sum(axis=1), variation.sum(axis=1)/2.


def _pair(first: np.ndarray, second: np.ndarray, k: int):
    # Stable ordering gives the lower class ID precedence for ties.
    left = np.argsort(-first, axis=1, kind="stable")[:, :k]
    right = np.argsort(-second, axis=1, kind="stable")[:, :k]
    with np.errstate(under="ignore"):
        a, za, p = _probabilities(first, left[:, 0])
        b, zb, q = _probabilities(second, right[:, 0])
        raw = b-a
        correction = zb-za
        # For two nearly identical rows, compute log(Zb/Za) directly
        # via the expectation of exp(delta) under the first distribution.
        near = np.abs(raw).max(axis=1) < .5
        correction[near] = np.log1p((p[near] * np.expm1(raw[near])).sum(axis=1, keepdims=True))
        delta = raw-correction
        kl, tv = _distance(p, q, delta)
    return _Pair(left, right, a-za, b-zb, delta, kl, tv)


def _overlap(a: np.ndarray, b: np.ndarray, classes: int):
    """Count equal IDs in each row without a quadratic top-K broadcast."""
    if a.shape[1] == 1:
        return int(np.count_nonzero(a == b))
    first = np.arange(len(a))[:, None]*classes
    lhs = (a + first).reshape(-1)
    rhs = (b + first).reshape(-1)
    return int(np.intersect1d(lhs, rhs, assume_unique=True).size)


class _Reduce:
    def __init__(self, config: Classification, labels: Tensor | None):
        self.policy = config
        self.labels = _order(labels) if labels is not None else None
        self.compared = self.ignored = self.invalid = 0
        self.same = self.intersection = self.retained = 0
        self.divergence = []
        self.peak = 0.
        self.worst = None
        self.match_left = self.match_right = 0
        self.top_left = self.top_right = 0
        self.loss_left = []
        self.loss_right = []
        self.loss_delta = []

    def add(self, start: int, a: np.ndarray, b: np.ndarray):
        selected = np.isfinite(a).all(axis=1) & np.isfinite(b).all(axis=1)
        labels = None
        if self.labels is not None:
            labels = self.labels.flat[start:start+len(a)]
            used = labels != self.policy.ignore_index
            if np.any(used & ((labels < 0) | (labels >= a.shape[1]))):
                raise InvalidIR("classification label outside logit range")
            self.ignored += int(np.count_nonzero(~used))
            selected &= used
            self.invalid += int(np.count_nonzero(used & ~selected))
            labels = labels[selected]
        else:
            self.invalid += int(np.count_nonzero(~selected))
        if not np.any(selected):
            return

        pair = _pair(a[selected], b[selected], self.policy.top_k)
        x, y = pair.first, pair.second
        self.compared += len(x)
        self.same += int(np.count_nonzero(x[:, 0] == y[:, 0]))
        self.intersection += _overlap(x, y, a.shape[1])
        self.retained += int(np.count_nonzero(x[:, :1] == y))
        self.divergence.append(float(pair.kl.sum()))
        worst = int(pair.tv.argmax())
        if pair.tv[worst] > self.peak:
            self.peak = float(pair.tv[worst])
            self.worst = start + int(np.flatnonzero(selected)[worst])
        if labels is not None:
            self.match_left += int(np.count_nonzero(x[:, 0] == labels))
            self.match_right += int(np.count_nonzero(y[:, 0] == labels))
            self.top_left += int(np.count_nonzero(x == labels[:, None]))
            self.top_right += int(np.count_nonzero(y == labels[:, None]))
            rows = np.arange(len(labels))
            before = -pair.before[rows, labels]
            after = -pair.after[rows, labels]
            self.loss_left.append(float(before.sum()))
            self.loss_right.append(float(after.sum()))
            self.loss_delta.append(math.fsum(-pair.log_ratio[rows, labels]))

    def finish(self, shape: tuple[int, ...]):
        if not self.compared and not self.invalid:
            raise InvalidIR("all classification labels are ignored")
        count = max(1, self.compared)
        position = None
        if self.worst is not None:
            position = tuple(int(i) for i in np.unravel_index(self.worst, shape))
        labeled = None
        if self.labels is not None:
            before = math.fsum(self.loss_left)/count
            after = math.fsum(self.loss_right)/count
            labeled = Labeled(self.match_left, self.match_right, self.top_left, self.top_right,
                              before, after, (self.match_left - self.match_right)/count,
                              math.fsum(self.loss_delta)/count)
        policy = self.policy
        match = self.same/count
        overlap = self.intersection/(count*policy.top_k)
        divergence = math.fsum(self.divergence)/count
        maximum = min(1., self.peak)
        failed = []
        if self.invalid:
            failed.append("nonfinite")
        if policy.min_match is not None and match < policy.min_match:
            failed.append("min_match")
        if policy.min_overlap is not None and overlap < policy.min_overlap:
            failed.append("min_overlap")
        if policy.max_mean_kl is not None and divergence > policy.max_mean_kl:
            failed.append("max_mean_kl")
        if policy.max_tv is not None and maximum > policy.max_tv:
            failed.append("max_tv")
        if policy.max_accuracy_drop is not None and labeled.accuracy_drop > policy.max_accuracy_drop:
            failed.append("max_accuracy_drop")
        if policy.max_loss_increase is not None and labeled.loss_increase > policy.max_loss_increase:
            failed.append("max_loss_increase")
        return Scores(self.compared, self.ignored, self.invalid, self.same, self.intersection,
                      self.retained, match, overlap, divergence, maximum, position, labeled, tuple(failed))


def classify(original: Tensor, converted: Tensor, config: Classification, *, labels: Tensor | None = None,
             max_classes: int = 262_144) -> Scores:
    """Compare ranked predictions, KL in nats and total variation with bounded working rows."""
    if type(original) is not Tensor or type(converted) is not Tensor or original.type != converted.type:
        raise InvalidIR("compare two logit tensors of the same type")
    if type(config) is not Classification:
        raise InvalidIR("expected classification settings")
    spec = original.type
    label_type = config.check(spec, labeled=labels is not None)
    if labels is not None and (type(labels) is not Tensor or labels.type != label_type):
        raise InvalidIR(f"expected labels with type {label_type}")
    classes = spec.shape[-1]
    if classes > integer(max_classes, "maximum classes", 1, 1 << 24):
        raise InvalidIR("logits exceed the class limit")
    a, b = _order(original), _order(converted)
    result = _Reduce(config, labels)
    step = max(1, LANES // classes)
    for start in range(0, label_type.numel, step):
        region = slice(start*classes, (start+step)*classes)
        first = _widen(a.flat[region], spec.dtype).reshape(-1, classes)
        second = _widen(b.flat[region], spec.dtype).reshape(-1, classes)
        result.add(start, first, second)
    return result.finish(label_type.shape)
