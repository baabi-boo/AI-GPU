# SPDX-License-Identifier: Apache-2.0
"""Paired, teacher-forced next-token measurements for two local decoders."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from heapq import heappush, heapreplace
import math

import numpy as np

from ..distribution import normalize, ordered_top
from ..errors import array, check, integer, state
from ..scoring import Accumulator, Summary, TokenScore


def _relative(p, logp, q, logq):
    """Sum generalized KL terms, avoiding cancellation for nearby distributions."""
    # q - p + p log(p/q) has the same sum as KL for probability vectors.
    # Express small log ratios with expm1 so first-order terms cancel locally.
    # Large positive ratios must use q directly to avoid exp overflow.
    delta = logq - logp
    small = np.abs(delta) < 0.5
    terms = q - p - p * delta
    x = delta[small]
    terms[small] = p[small] * (np.expm1(x) - x)
    return max(0., float(terms.sum()))


def _changes(p, logp, q, logq):
    if np.array_equal(logp, logq):
        return 0., 0., 0., 0.
    with np.errstate(under="ignore"):
        forward = _relative(p, logp, q, logq)
        reverse = _relative(q, logq, p, logp)
        average = (p + q) * .5
        mixture = np.logaddexp(logp, logq) - math.log(2.)
        js = (_relative(p, logp, average, mixture) + _relative(q, logq, average, mixture)) * .5
        tv = float(np.abs(p - q).sum()) * .5
    return forward, reverse, js, tv


def _target(values, logp, token, position, start):
    value = values[token]
    rank = 1 + int(np.count_nonzero(values > value)) + int(np.count_nonzero(values[:token] == value))
    return TokenScore(position, token, start, float(logp[token]), rank, ())


@dataclass(frozen=True, slots=True)
class Difference:
    """Metrics for one prediction at a fixed position and context."""

    reference: TokenScore
    candidate: TokenScore
    reference_top: int
    candidate_top: int
    intersection: int
    k: int
    squared_error: float
    peak_error: float
    forward_kl: float
    reverse_kl: float
    js: float
    variation: float
    nll_delta: float

    @property
    def agreement(self):
        return self.reference_top == self.candidate_top


def difference(reference, candidate, token, *, position=1, start=0, top=1):
    """Compare finite decoder logits, with ties broken by ascending token ID."""
    check(isinstance(reference, np.ndarray) and reference.ndim == 1 and reference.size,
          "expected a nonempty logit vector")
    for vector in reference, candidate:
        array(vector, reference.shape, "decoder scores")
        check(vector.dtype.itemsize <= 4, "expected half or single precision scores")
    token = integer(token, "token ID", 0, reference.size - 1)
    k = integer(top, "top-k comparison", 1, min(reference.size, 256))
    position = integer(position, "target position", 1)
    start = integer(start, "context start", 0, position - 1)
    a = reference.astype(np.float64)
    b = candidate.astype(np.float64)
    p, logp = normalize(a)
    q, logq = normalize(b)
    first = ordered_top(a, k)
    second = ordered_top(b, k)
    common = len(set(first).intersection(second))
    error = a - b
    # A target probability can be too small for the difference of two
    # rounded log probabilities to retain a change in the target score.
    # Keep both peaks and their log-normalizers separate until the final sum.
    change = math.fsum((a[token], -b[token], -a[first[0]], b[second[0]],
                       logp[first[0]], -logq[second[0]]))
    return Difference(_target(a, logp, token, position, start), _target(b, logq, token, position, start),
                      int(first[0]), int(second[0]), common, k,
                      float(np.mean(error * error)), float(np.max(np.abs(error))),
                      *_changes(p, logp, q, logq), change)


class _Sum:
    """Neumaier sum for nonmonotone loss changes and small divergence terms."""

    def __init__(self):
        self.main = self.correction = 0.

    def add(self, value):
        combined = self.main + value
        if abs(self.main) >= abs(value):
            self.correction += (self.main - combined) + value
        else:
            self.correction += (value - combined) + self.main
        self.main = combined

    def mean(self, count):
        return (self.main + self.correction) / count


@dataclass(frozen=True, slots=True)
class Outlier:
    document: int
    position: int
    context_start: int
    target: int
    reference_top: int
    candidate_top: int
    kl: float
    nll_delta: float
    peak_error: float


@dataclass(frozen=True, slots=True)
class Comparison:
    """A token-weighted comparison. Logarithmic metrics use natural logs."""

    reference: Summary
    candidate: Summary
    top: int
    same_top: int
    lost: int
    gained: int
    common: int
    logit_rms: float
    logit_max: float
    mean_kl: float
    max_kl: float
    reverse_kl: float
    mean_js: float
    mean_variation: float
    max_variation: float
    mean_nll_delta: float
    worst: tuple[Outlier, ...]

    @property
    def count(self):
        return self.reference.count

    @property
    def greedy_agreement(self):
        return self.same_top / self.count

    @property
    def top_overlap(self):
        return self.common / (self.top * self.count)

    @property
    def perplexity_ratio(self):
        try:
            return math.exp(self.mean_nll_delta)
        except OverflowError:
            return math.inf

    def describe(self):
        return {
            "tokens": self.count,
            "reference": self.reference.as_record(),
            "candidate": self.candidate.as_record(),
            "top": self.top,
            "greedy_agreement": self.greedy_agreement,
            "top_overlap": self.top_overlap,
            "correct_lost": self.lost,
            "correct_gained": self.gained,
            "logit_rms": self.logit_rms,
            "logit_max": self.logit_max,
            "mean_kl": self.mean_kl,
            "max_kl": self.max_kl,
            "reverse_kl": self.reverse_kl,
            "mean_js": self.mean_js,
            "mean_variation": self.mean_variation,
            "max_variation": self.max_variation,
            "mean_nll_delta": self.mean_nll_delta,
            "perplexity_ratio": self.perplexity_ratio,
            "worst": [asdict(item) for item in self.worst],
        }


class Totals:
    """Accumulate in document order, only retaining requested high-KL examples."""

    def __init__(self, *, top, examples):
        self.top = integer(top, "top-k comparison", 1, 256)
        self.examples = integer(examples, "example count", 0, 65536)
        self.worst = []
        self.first, self.second = Accumulator(), Accumulator()
        self.lost = self.gained = self.same = self.common = 0
        self.peak = self.max_kl = self.max_tv = 0.
        self.squares = _Sum()
        self.kl = _Sum()
        self.reverse = _Sum()
        self.js = _Sum()
        self.tv = _Sum()
        self.change = _Sum()

    def add(self, document, item):
        state(item.k == self.top, "inconsistent top-k comparison")
        self.first.observe(item.reference)
        self.second.observe(item.candidate)
        self.lost += int(item.reference.correct and not item.candidate.correct)
        self.gained += int(item.candidate.correct and not item.reference.correct)
        self.same += int(item.agreement)
        self.common += item.intersection
        self.peak = max(self.peak, item.peak_error)
        self.max_kl = max(self.max_kl, item.forward_kl)
        self.max_tv = max(self.max_tv, item.variation)
        self.squares.add(item.squared_error)
        self.kl.add(item.forward_kl)
        self.reverse.add(item.reverse_kl)
        self.js.add(item.js)
        self.tv.add(item.variation)
        self.change.add(item.nll_delta)
        if self.examples:
            self._retain(document, item)

    def _retain(self, document, item):
        key = item.forward_kl, -self.first.count
        if len(self.worst) == self.examples and key <= self.worst[0][0]:
            return
        value = Outlier(document, item.reference.position, item.reference.context_start,
                        item.reference.token, item.reference_top, item.candidate_top,
                        item.forward_kl, item.nll_delta, item.peak_error)
        if len(self.worst) < self.examples:
            heappush(self.worst, (key, value))
        else:
            heapreplace(self.worst, (key, value))

    def result(self):
        count = self.first.count
        check(count, "comparison has no targets")
        state(self.second.count == count, "unpaired target scores")
        return Comparison(self.first.summary(), self.second.summary(), self.top,
                          self.same, self.lost, self.gained, self.common,
                          math.sqrt(self.squares.mean(count)), self.peak,
                          self.kl.mean(count), self.max_kl, self.reverse.mean(count),
                          self.js.mean(count), self.tv.mean(count), self.max_tv,
                          self.change.mean(count),
                          tuple(value for _, value in sorted(self.worst, reverse=True)))
