# SPDX-License-Identifier: Apache-2.0
"""Immutable distributed retrieval reports and portable JSON export."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math

from .._util import integer
from .settings import Policy


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else 0.0


@dataclass(frozen=True, slots=True)
class CatalogStats:
    """Unweighted exposure over all returned positions, including skipped queries."""

    items: int
    positions: int
    unique: int
    maximum: int
    squared: float
    log_sum: float

    @property
    def coverage(self):
        """Fraction of all nonpadding catalog rows that appeared at least once."""
        return _ratio(self.unique, self.items)

    @property
    def top_share(self):
        return _ratio(self.maximum, self.positions)

    @property
    def concentration(self):
        """Probability that two draws with replacement expose the same row."""
        return _ratio(self.squared, self.positions ** 2)

    @property
    def entropy(self):
        """Shannon entropy in nats. An empty ranking has zero entropy."""
        if self.unique <= 1:
            return 0.0
        value = math.log(self.positions) - self.log_sum / self.positions
        return min(math.log(self.unique), max(0.0, value))

    @property
    def effective_items(self):
        """Uniform catalog size with the same entropy as the observed distribution."""
        if not self.positions:
            return 0.0
        return min(float(self.unique), math.exp(self.entropy))

    def as_dict(self):
        result = asdict(self)
        for name in ("coverage", "top_share", "concentration", "entropy", "effective_items"):
            result[name] = getattr(self, name)
        return result


@dataclass(frozen=True, slots=True)
class At:
    """Weighted macro scores and unweighted micro counts at one cutoff."""

    cutoff: int
    hits: int
    slots: int
    positives: int
    hit_rate: float
    reciprocal_rank: float
    average_precision: float
    ndcg: float
    precision: float
    available_precision: float
    recall: float
    f1: float
    catalog: CatalogStats

    @property
    def micro_precision(self):
        """Pooled precision with the number of available slots as denominator."""
        return _ratio(self.hits, self.slots)

    @property
    def micro_recall(self):
        return _ratio(self.hits, self.positives)

    @property
    def micro_f1(self):
        return _ratio(2 * self.hits, self.slots + self.positives)

    def as_dict(self):
        result = asdict(self)
        result["catalog"] = self.catalog.as_dict()
        for name in ("micro_precision", "micro_recall", "micro_f1"):
            result[name] = getattr(self, name)
        return result


@dataclass(frozen=True, slots=True)
class GroupReport:
    """One named cohort or the aggregate across all queries."""

    name: str
    queries: int
    used: int
    empty: int
    zero_weight: int
    weight: float
    positives: int
    dropped: int
    cutoffs: tuple[At, ...]

    def __getitem__(self, cutoff):
        depth = integer(cutoff, "cutoff", 65536, 1)
        for result in self.cutoffs:
            if result.cutoff == depth:
                return result
        raise KeyError(depth)

    def as_dict(self):
        result = {name: getattr(self, name) for name in self.__slots__ if name != "cutoffs"}
        result["cutoffs"] = [item.as_dict() for item in self.cutoffs]
        return result


@dataclass(frozen=True, slots=True)
class Report:
    """Agreed global evaluation. No embeddings, queries, or row IDs are exported."""

    policy: Policy
    metric: str
    catalog_size: int
    groups: tuple[GroupReport, ...]

    @property
    def overall(self):
        return self.groups[0]

    def cohort(self, name):
        if type(name) is not str:
            raise TypeError("cohort name must be a string")
        for group in self.groups:
            if group.name == name:
                return group
        raise KeyError(name)

    def __getitem__(self, cutoff):
        return self.overall[cutoff]

    def as_dict(self):
        return {
            "format": "aigpu.retrieval.evaluation.v1",
            "metric": self.metric,
            "catalog_size": self.catalog_size,
            "policy": json.loads(self.policy.encode()),
            "groups": [item.as_dict() for item in self.groups],
        }

    def json(self):
        """Serialize all primary and derived scores without rank-local activity."""
        return json.dumps(self.as_dict(), sort_keys=True, allow_nan=False, separators=(",", ":"))
