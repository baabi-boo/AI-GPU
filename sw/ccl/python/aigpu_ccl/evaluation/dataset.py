# SPDX-License-Identifier: Apache-2.0
"""Typed ragged relevance labels, per-query weights and query exclusions."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .._util import instance, integer
from ..embedding.inputs import immutable, indices
from ..retrieval import operands
from ..retrieval.request import _exclusions


def _float(value, name, size, maximum):
    if value is None:
        return np.ones(size, dtype="f8")
    if (type(value) is not np.ndarray or value.dtype not in (np.dtype("f4"), np.dtype("f8"))
            or value.dtype.metadata is not None or not value.flags.c_contiguous):
        raise TypeError(f"{name} must be a plain contiguous FP32 or FP64 array")
    if value.shape != (size,):
        raise ValueError(f"incorrect {name} vector length")
    if not np.all(np.isfinite(value)) or np.any(value < 0) or np.any(value > maximum):
        raise ValueError(f"{name} must be finite and in [0, {maximum}]")
    if np.any((value != 0) & (value < 1e-30)):
        raise ValueError(f"positive {name} must be at least 1e-30")
    return value.astype("f8")


def _segments(value, queries):
    if value is None:
        return None
    codes = indices(value, "cohort IDs", 15)
    if codes.shape != (queries,):
        raise ValueError("expected one cohort ID per query")
    return immutable(codes.astype("i4"))


def _canonical(bounds, identifiers, grades):
    """Sort once and reject ambiguous duplicate annotations, including zero-grade rows."""
    rows = identifiers.astype("u4")
    for first, end in zip(bounds, bounds[1:]):
        if end - first < 2:
            continue
        region = slice(first, end)
        order = np.argsort(rows[region], kind="stable")
        ordered = rows[region][order]
        if np.any(ordered[1:] == ordered[:-1]):
            raise ValueError("a row can be judged only once per query")
        rows[region] = ordered
        grades[region] = grades[region][order]
    return immutable(rows), immutable(grades)


@dataclass(frozen=True, slots=True, init=False, eq=False)
class Judgments:
    """One local dataset of graded row IDs in a ragged representation.

    Supply one terminal sentinel in offsets. Unjudged rows and
    explicit zero grades are irrelevant. The default grade is one.
    Grades are independent of query weights and cohort IDs.
    """

    offsets: np.ndarray
    ids: np.ndarray
    grades: np.ndarray
    weights: np.ndarray
    cohorts: np.ndarray | None

    def __init__(self, offsets, ids, *, grades=None, weights=None, cohorts=None,
                 max_bytes=256 << 20):
        rows = indices(ids, "judged rows", (1 << 31) - 1)
        if rows.ndim != 1 or rows.size > 1 << 27:
            raise ValueError("expected a bounded judged-row vector")
        boundaries = indices(offsets, "judgment offsets", rows.size)
        if boundaries.ndim != 1 or not 1 <= boundaries.size <= (1 << 22) + 1:
            raise ValueError("expected a bounded vector of judgment offsets with sentinel")
        if boundaries[0] or boundaries[-1] != rows.size or np.any(boundaries[1:] < boundaries[:-1]):
            raise ValueError("judgment offsets must be nondecreasing and cover all row IDs")
        size = boundaries.size - 1
        limit = integer(max_bytes, "judgment byte budget", 1 << 32, 1)
        if 48 * boundaries.size + 64 * rows.size > limit:
            raise ValueError("judgment arrays exceed byte budget")
        bounds = boundaries.astype(np.intp)
        relevance = _float(grades, "relevance", rows.size, 50)
        names, values = _canonical(bounds, rows, relevance)
        object.__setattr__(self, "offsets", immutable(bounds))
        object.__setattr__(self, "ids", names)
        object.__setattr__(self, "grades", values)
        object.__setattr__(self, "weights", immutable(_float(weights, "weights", size, 1e12)))
        object.__setattr__(self, "cohorts", _segments(cohorts, size))

    @classmethod
    def single(cls, targets, **options):
        """Convenience constructor with one judged ID per query."""
        rows = indices(targets, "targets", (1 << 31) - 1)
        if rows.ndim != 1 or rows.size > 1 << 22:
            raise ValueError("expected a bounded vector of targets")
        return cls(np.arange(rows.size + 1, dtype="i8"), rows, **options)

    @property
    def size(self):
        return self.weights.size

    @property
    def nbytes(self):
        return sum(value.nbytes for value in (self.offsets, self.ids, self.grades,
                                               self.weights, self.cohorts) if value is not None)

    def labels(self, query):
        ordinal = integer(query, "query", self.size - 1)
        part = slice(self.offsets[ordinal], self.offsets[ordinal + 1])
        return self.ids[part], self.grades[part]

    def check(self, index, policy):
        if self.ids.size and int(self.ids.max()) >= index.table.rows:
            raise ValueError("judgment lies outside the catalog")
        if index.padding is not None and np.any(self.ids == index.padding):
            raise ValueError("padding cannot be a judged row")
        if bool(policy.cohorts) != (self.cohorts is not None):
            raise ValueError("provide cohort IDs exactly when the policy declares cohorts")
        if self.cohorts is not None and np.any(self.cohorts >= len(policy.cohorts)):
            raise ValueError("cohort ID lies outside the declared cohort list")


@dataclass(frozen=True, slots=True, eq=False)
class Dataset:
    queries: np.ndarray
    truth: Judgments
    offsets: np.ndarray | None
    denied: np.ndarray | None

    @property
    def size(self):
        return self.truth.size

    @property
    def entries(self):
        return self.truth.ids.size

    @property
    def exclusions(self):
        return 0 if self.denied is None else self.denied.size

    @property
    def nbytes(self):
        nbytes = self.queries.nbytes + self.truth.nbytes
        if self.denied is not None:
            nbytes += self.offsets.nbytes + self.denied.nbytes
        return nbytes

    @staticmethod
    def prepare(index, policy, queries, labels, exclude, budget, resources):
        instance(labels, Judgments, "judgments").check(index, policy)
        integer(labels.size, "query count", resources.queries)
        integer(labels.ids.size, "label count", resources.judgments)
        batch = operands.queries(queries, (labels.size, index.table.width), index.encoding)
        blocked = _exclusions(exclude, index.table.rows, labels.size, resources)
        bounds, denied = blocked if blocked is not None else (None, None)
        dataset = Dataset(batch, labels, bounds, denied)
        budget.admit(dataset.nbytes)
        return dataset

    def cohort(self, ordinal):
        return 0 if self.truth.cohorts is None else 1 + int(self.truth.cohorts[ordinal])

    def exclude(self, window):
        if self.denied is None:
            return None
        offsets = self.offsets[window.start:window.stop + 1]
        part = self.denied[int(offsets[0]):int(offsets[-1])]
        return offsets - offsets[0], part

    def relevant(self, ordinal, policy):
        rows, grades = self.truth.labels(ordinal)
        keep = grades > 0
        dropped = 0
        if self.denied is not None and policy.filtered != "retain":
            start = int(self.offsets[ordinal])
            end = int(self.offsets[ordinal + 1])
            blocked = self.denied[start:end]
            if start < end:
                overlap = np.isin(rows, blocked, kind="sort") & keep
                dropped = int(np.count_nonzero(overlap))
                if dropped and policy.filtered == "error":
                    raise ValueError("a relevant row was excluded from retrieval")
                keep &= ~overlap
        if not np.any(keep) and policy.empty == "error":
            raise ValueError("expected a positive judgment for each query")
        return rows[keep], grades[keep], dropped
