# SPDX-License-Identifier: Apache-2.0
"""Stable logit selection, external route validation and bounded load statistics."""

from __future__ import annotations

from bisect import insort
from collections import Counter
from dataclasses import asdict, dataclass
import hashlib
import math
import struct

import numpy as np

from ..ir import ArithmeticFault, InvalidIR, Tensor
from ..ir.types import integer
from .signature import Problem, Router


def _number(value):
    if math.isfinite(value):
        return float(value)
    if math.isnan(value):
        return "nan"
    return "+inf" if value > 0 else "-inf"


@dataclass(frozen=True, slots=True)
class Choice:
    expert: int
    weight: float
    logit: float | None = None
    physical: int | None = None

    @property
    def table(self):
        return self.expert if self.physical is None else self.physical

    def describe(self):
        return {"expert": self.expert, "table": self.table, "weight": _number(self.weight),
                "logit": _number(self.logit) if self.logit is not None else None}


@dataclass(frozen=True, slots=True)
class Row:
    token: int
    choices: tuple[Choice, ...]
    next_expert: int | None = None
    next_logit: float | None = None

    def describe(self):
        margin = None
        if self.next_expert is not None:
            selected = self.choices[-1].logit
            margin = 0.0 if selected == self.next_logit else selected-self.next_logit
        return {
            "token": self.token, "routes": [c.describe() for c in self.choices],
            "first_excluded": self.next_expert,
            "cutoff_margin": _number(margin) if margin is not None else None,
            "weight_sum": _number(sum(c.weight for c in self.choices)),
            "distinct_experts": len({c.expert for c in self.choices}),
        }


def _rank(scores, k):
    """Return the best K and the runner-up, without allocating an E-element argsort."""
    best = []
    for i, value in enumerate(scores):
        if np.isnan(value):
            raise ArithmeticFault(f"top-k requires ordered data, NaN at expert {i}")
        pair = (-float(value), i)
        if len(best) > k and pair > best[-1]:
            continue
        insort(best, pair)
        if len(best) > k+1:
            best.pop()
    return tuple((expert, -key) for key, expert in best)


def _mass(value, peak):
    delta = np.float32(value)-np.float32(peak)
    return np.float32(math.exp(float(delta)))


class Routes:
    """Zero-copy read of the logits or the two external routing tables."""

    def __init__(self, problem: Problem, args: tuple[Tensor, ...]):
        if type(problem) is not Problem:
            raise InvalidIR("expected a typed expert layer")
        problem.validate(args)
        self.problem = problem
        self._data = args[problem.first_route].array()
        self._weights = None
        self._map = args[problem.mapping].array() if problem.mapped else None
        if problem.router == Router.EXTERNAL:
            self._weights = args[problem.first_route+1].array()

    def _physical(self, token, expert):
        if self._map is None:
            return None
        index = int(self._map[expert])
        if not 0 <= index < self.problem.resident:
            raise ArithmeticFault(f"expert {expert} not resident for token {token}")
        return index

    def at(self, token: int) -> Row:
        p = self.problem
        integer(token, "token", 0, p.tokens-1)
        data = self._data[token]
        if p.router == Router.EXTERNAL:
            pairs = []
            for i, (expert, weight) in enumerate(zip(data, self._weights[token])):
                if not 0 <= expert < p.experts:
                    raise ArithmeticFault(f"index outside [0, {p.experts}) at token {token}, rank {i}")
                pairs.append(Choice(int(expert), float(weight), physical=self._physical(token, expert)))
            return Row(token, tuple(pairs))
        ordered = _rank(data, p.k)
        chosen = ordered[:p.k]
        peak = ordered[0][1]
        domain = data if p.router == Router.FULL else (score for _, score in chosen)
        with np.errstate(over="ignore", invalid="ignore", under="ignore"):
            denominator = np.float32(0)
            for score in domain:
                denominator += _mass(score, peak)
            choices = tuple(Choice(i, float(_mass(score, peak)/denominator), score,
                                   self._physical(token, i))
                            for i, score in chosen)
        excluded = ordered[p.k] if p.k < p.experts else (None, None)
        return Row(token, choices, *excluded)

    def rows(self):
        for token in range(self.problem.tokens):
            yield self.at(token)


@dataclass(frozen=True, slots=True)
class Balance:
    tokens: int
    experts: int
    k: int
    active: int
    hottest: int
    hottest_routes: int
    distinct_pairs: int
    invalid_weights: int
    zero_weights: int
    saturated_tokens: int
    tied_cutoffs: int
    entropy_bits: float
    route_sha256: str
    histogram: tuple[tuple[int, int], ...]

    @property
    def selections(self):
        return self.tokens*self.k

    @property
    def peak_to_mean(self):
        return self.hottest_routes*self.experts/self.selections

    def describe(self):
        return {
            **asdict(self), "peak_to_mean": self.peak_to_mean, "inactive": self.experts-self.active,
            "repeated_pairs": self.selections-self.distinct_pairs,
            "histogram": [{"visits": n, "experts": count} for n, count in self.histogram],
        }


def balance(routes: Routes, *, max_routes=1 << 20) -> Balance:
    """Count actual selections, including repeated external IDs and zero weights."""
    if type(routes) is not Routes:
        raise InvalidIR("expected checked expert routes")
    p = routes.problem
    integer(max_routes, "route statistics limit", 1, 1 << 31)
    if p.tokens*p.k > max_routes:
        raise InvalidIR("route statistics exceed the route limit")
    digest = hashlib.sha256()
    digest.update(struct.pack("<III", p.tokens, p.experts, p.k))
    counts = Counter()
    nonfinite = zeros = saturated = distinct = ties = 0
    for row in routes.rows():
        distinct += len({c.expert for c in row.choices})
        saturated += any(c.weight == 1 for c in row.choices)
        if row.next_expert is not None:
            ties += row.choices[-1].logit == row.next_logit
        for choice in row.choices:
            counts[choice.expert] += 1
            nonfinite += not math.isfinite(choice.weight)
            zeros += choice.weight == 0
            digest.update(struct.pack("<If", choice.expert, choice.weight))
    top = min(counts, key=lambda index: (-counts[index], index))
    histogram = Counter(counts.values())
    total = p.tokens*p.k
    entropy = -math.fsum(freq*(n/total)*math.log2(n/total) for n, freq in histogram.items())
    if len(counts) < p.experts:
        histogram[0] = p.experts-len(counts)
    return Balance(p.tokens, p.experts, p.k, len(counts), top, counts[top], distinct,
                   nonfinite, zeros, saturated, ties, entropy, digest.hexdigest(),
                   tuple(sorted(histogram.items())))
