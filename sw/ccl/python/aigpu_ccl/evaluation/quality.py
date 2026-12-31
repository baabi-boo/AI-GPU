# SPDX-License-Identifier: Apache-2.0
"""Per-query ranking metrics and weighted reductions across local examples."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from ..embedding.accumulation import Accumulator


COUNTERS = ("queries", "empty", "zero_weight", "used", "positives", "dropped", "returned",
            "hits", "slots")
SCORES = ("hit_rate", "reciprocal_rank", "average_precision", "ndcg", "precision",
          "available_precision", "recall", "f1")
COLUMNS = (*COUNTERS, "weight", *SCORES)
WIDTH = len(COLUMNS)


def _divide(top, bottom):
    return top / bottom if bottom else 0.0


def _gains(grades, policy):
    if policy.gain == "linear":
        return grades
    # Use expm1 to retain fractional labels very close to zero.
    return np.expm1(math.log(2.0) * grades)


def _prefix(values, cutoff):
    count = min(cutoff, len(values))
    return values[count - 1] if count else 0.0


@dataclass(frozen=True, slots=True, eq=False)
class Ranking:
    """Prefix scans shared by all requested cutoffs for one query."""

    relevant: int
    returned: int
    first: int
    hits: np.ndarray
    precisions: np.ndarray
    gains: np.ndarray
    ideal: np.ndarray

    @staticmethod
    def evaluate(ids, grades, ranked, discounts, policy):
        """Match sorted relevance judgments without a catalog-sized lookup vector."""
        scores = _gains(grades, policy)
        ideal = np.sort(scores)[::-1][:policy.depth]
        ideal_gain = np.cumsum(ideal * discounts[:ideal.size])
        actual = np.zeros(len(ranked), dtype="f8")
        if ids.size and ranked.size:
            at = np.searchsorted(ids, ranked)
            safe = np.minimum(at, ids.size - 1)
            found = ids[safe] == ranked
            actual[found] = scores[safe[found]]
        positive = actual > 0
        first = 1 + int(np.argmax(positive)) if np.any(positive) else 0
        hits = np.cumsum(positive, dtype="i8")
        precision = hits / np.arange(1, len(ranked) + 1, dtype="f8")
        return Ranking(len(ids), len(ranked), first, hits, np.cumsum(positive * precision),
                       np.cumsum(actual * discounts[:len(ranked)]), ideal_gain)

    def observe(self, cutoff, weight, dropped, include_empty):
        """Return additive sufficient statistics for one requested depth."""
        used = weight > 0 and (self.relevant or include_empty)
        count = min(cutoff, self.returned)
        include = bool(used)
        hits = int(_prefix(self.hits, cutoff)) if include else 0
        counters = (1, int(not self.relevant), int(not weight), int(include),
                    self.relevant if include else 0, dropped, count, hits, count if include else 0)
        if not include:
            return (*counters, 0.0, *(0.0 for _ in SCORES))
        found = self.first and self.first <= cutoff
        values = (
            float(bool(found)),
            1.0 / self.first if found else 0.0,
            _divide(_prefix(self.precisions, cutoff), min(self.relevant, cutoff)),
            _divide(_prefix(self.gains, cutoff), _prefix(self.ideal, cutoff)),
            hits / cutoff,
            _divide(hits, count),
            _divide(hits, self.relevant),
            _divide(2 * hits, cutoff + self.relevant),
        )
        return (*counters, weight, *(weight * value for value in values))


class Quality:
    """Accumulate in query order with one residual word per statistic."""

    def __init__(self, policy):
        self.policy = policy
        self.count = len(policy.cutoffs)
        self.totals = Accumulator(len(policy.labels) * self.count, WIDTH)
        self.discounts = 1.0 / np.log2(np.arange(2, policy.depth + 2, dtype="f8"))

    def add(self, dataset, window, matches):
        for local, ordinal in enumerate(range(window.start, window.stop)):
            ids, grades, dropped = dataset.relevant(ordinal, self.policy)
            selected = min(self.policy.depth, int(matches.counts[local]))
            ranked = matches.ids[local, :selected]
            result = Ranking.evaluate(ids, grades, ranked, self.discounts, self.policy)
            weight = float(dataset.truth.weights[ordinal])
            cohort = dataset.cohort(ordinal)
            for i, cutoff in enumerate(self.policy.cutoffs):
                record = result.observe(cutoff, weight, dropped, self.policy.empty == "zero")
                terms = np.asarray(record, dtype="f8")
                self.totals.add(i, terms)
                if cohort:
                    self.totals.add(cohort * self.count + i, terms)

    def result(self):
        return self.totals.result().reshape(len(self.policy.labels), self.count, WIDTH)


def charge(policy, dataset):
    """Permanent counters and peak scratch for processing a single query.

    Individual queries can have more relevance labels than retrieved
    candidates. Account separately for the largest judgment and
    exclusion ranges, including stable sorts for their intersection.
    """
    maximum = int(np.diff(dataset.truth.offsets).max(initial=0))
    denied = 0
    if dataset.offsets is not None:
        denied = int(np.diff(dataset.offsets).max(initial=0))
    totals = len(policy.labels) * len(policy.cutoffs) * WIDTH * 16
    return totals + 160 * (policy.depth + maximum + denied)
