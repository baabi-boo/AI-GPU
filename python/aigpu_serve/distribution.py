# SPDX-License-Identifier: Apache-2.0
"""Numerically stable next-token distributions and deterministic filtering."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from .errors import (InvalidRequest, NumericalError, check, integer, number, readonly)


def checked_logits(raw, vocab=None):
    check(isinstance(raw, np.ndarray) and raw.ndim == 1 and len(raw) > 0 and
          raw.dtype.kind == "f" and raw.dtype.itemsize in (2, 4, 8),
          "expected a floating-point logit vector")
    if vocab is not None:
        check(len(raw) == vocab, "vocabulary size mismatch")
    check(not np.any(np.isnan(raw) | np.isposinf(raw)), "nonfinite logits", NumericalError)
    return raw.astype(np.float64, copy=True)


def normalize(scores):
    """Compute probabilities and log probabilities, retaining tiny nonpeak mass."""
    peak = int(np.argmax(scores))
    maximum = scores[peak]
    check(np.isfinite(maximum), "no admissible tokens", InvalidRequest)
    with np.errstate(over="ignore", under="ignore"):
        centered = scores - maximum
        weights = np.exp(centered)
    weights[peak] = 0
    tail = float(np.sum(weights))
    weights[peak] = 1
    with np.errstate(under="ignore"):
        weights /= 1 + tail
    return weights, centered - math.log1p(tail)


def ordered_top(values, count):
    """Return up to count indices ordered by decreasing value then vocabulary ID."""
    n = min(count, values.size)
    if not n:
        return np.empty(0, dtype=np.int64)
    if n == 1:
        return np.array([np.argmax(values)], dtype=np.int64)
    if n == len(values):
        return np.argsort(-values, kind="stable")
    cutoff = np.partition(values, len(values) - n)[len(values) - n]
    above = np.flatnonzero(values > cutoff)
    ties = np.flatnonzero(values == cutoff)[:n - len(above)]
    return np.concatenate((above[np.argsort(-values[above], kind="stable")], ties))


def _nucleus(scores, probabilities, order, threshold):
    mass = np.cumsum(probabilities[order])
    end = int(np.searchsorted(mass, threshold, side="left")) + 1
    scores[order[end:]] = -np.inf


@dataclass(frozen=True, slots=True)
class Filters:
    temperature: float = 1.0
    top_k: int = 0
    top_p: float = 1.0
    min_p: float = 0.0
    typical_p: float = 1.0
    epsilon: float = 0.0

    def __post_init__(self):
        object.__setattr__(self, "temperature", number(self.temperature, "temperature", 0, 100))
        object.__setattr__(self, "top_k", integer(self.top_k, "top_k", 0, 1 << 31))
        for name in ("top_p", "typical_p"):
            value = number(getattr(self, name), name, 0, 1)
            check(value > 0, f"{name} must be positive")
            object.__setattr__(self, name, value)
        for name in ("min_p", "epsilon"):
            object.__setattr__(self, name, number(getattr(self, name), name, 0, 1))

    @property
    def greedy(self):
        return self.temperature == 0

    def apply(self, logits):
        """Apply temperature, top-k, relative/absolute floors, nucleus, then typical mass."""
        scores = checked_logits(logits)
        if self.greedy:
            probabilities, logs = normalize(scores)
            choice = int(np.argmax(scores))
            probabilities.fill(0)
            probabilities[choice] = 1
            # Report the score under the untempered model even for a greedy choice.
            return Distribution(readonly(probabilities), readonly(logs), choice)
        maximum = np.max(scores)
        check(np.isfinite(maximum), "no admissible tokens")
        with np.errstate(over="ignore", under="ignore"):
            scores -= maximum
            scores /= self.temperature
        if 0 < self.top_k < len(scores):
            keep = ordered_top(scores, self.top_k)
            clipped = np.full_like(scores, -np.inf)
            clipped[keep] = scores[keep]
            scores = clipped
        if self.min_p > 0 or self.epsilon > 0:
            probabilities, _ = normalize(scores)
            peak = int(np.argmax(scores))
            cutoff = max(self.min_p * probabilities[peak], self.epsilon)
            drop = probabilities < cutoff
            drop[peak] = False
            scores[drop] = -np.inf
        if self.top_p < 1:
            probabilities, _ = normalize(scores)
            order = np.argsort(-scores, kind="stable")
            _nucleus(scores, probabilities, order, self.top_p)
        if self.typical_p < 1:
            probabilities, logs = normalize(scores)
            live = probabilities > 0
            entropy = -float(probabilities[live] @ logs[live])
            order = np.argsort(np.abs(-logs - entropy), kind="stable")
            _nucleus(scores, probabilities, order, self.typical_p)
        return Distribution.from_scores(scores)


@dataclass(frozen=True, slots=True)
class Alternative:
    token: int
    logprob: float

    def as_record(self):
        return {"token": self.token, "logprob": self.logprob}


@dataclass(frozen=True, slots=True, eq=False)
class Distribution:
    probabilities: np.ndarray
    logprobs: np.ndarray
    greedy: int | None = None

    @classmethod
    def from_scores(cls, scores):
        values = checked_logits(scores)
        probabilities, logs = normalize(values)
        return cls(readonly(probabilities), readonly(logs))

    @classmethod
    def from_weights(cls, weights):
        check(isinstance(weights, np.ndarray) and weights.ndim == 1 and
              weights.dtype.kind == "f" and len(weights) > 0,
              "expected a vector of probability weights")
        check(np.isfinite(weights).all() and np.all(weights >= 0),
              "invalid probability weights", NumericalError)
        largest = float(weights.max())
        check(largest > 0, "no positive probability weights")
        with np.errstate(under="ignore"):
            prob = weights.astype(np.float64, copy=True) / largest
            prob /= float(prob.sum())
        logs = np.full_like(prob, -np.inf)
        np.log(prob, where=prob > 0, out=logs)
        return cls(readonly(prob), readonly(logs))

    @property
    def vocab(self):
        return len(self.probabilities)

    @property
    def mode(self):
        return int(np.argmax(self.probabilities))

    def probability(self, token):
        return float(self.probabilities[integer(token, "token", 0, self.vocab - 1)])

    def logprob(self, token):
        return float(self.logprobs[integer(token, "token", 0, self.vocab - 1)])

    def top(self, count):
        keep = ordered_top(self.logprobs, integer(count, "top logprobs", 0, 256))
        return tuple(Alternative(int(idx), float(self.logprobs[idx]))
                     for idx in keep if np.isfinite(self.logprobs[idx]))

    def quantile(self, uniform):
        """Draw from a half-open CDF including only positive-mass tokens."""
        sample = number(uniform, "sample", 0, 1)
        check(sample < 1, "sample must be less than one")
        if self.greedy is not None:
            return self.greedy
        cumulative = np.cumsum(self.probabilities)
        index = int(np.searchsorted(cumulative, sample, side="right"))
        if index == len(cumulative):
            index = int(np.flatnonzero(self.probabilities > 0)[-1])
        return index

    def draw(self, rng):
        return self.greedy if self.greedy is not None else self.quantile(rng.random())

    def residual(self, draft):
        check(isinstance(draft, Distribution) and draft.vocab == self.vocab,
              "incompatible speculative distributions")
        return Distribution.from_weights(np.maximum(self.probabilities - draft.probabilities, 0.0))

    def overlap(self, other):
        check(isinstance(other, Distribution) and other.vocab == self.vocab,
              "incompatible distributions")
        return min(1.0, float(np.minimum(self.probabilities, other.probabilities).sum()))
