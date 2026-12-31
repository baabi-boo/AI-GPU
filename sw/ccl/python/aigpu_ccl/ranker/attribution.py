# SPDX-License-Identifier: Apache-2.0
"""Optional additive explanations for recommendations from a tied dot-product model."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from .._util import integer
from ..embedding import Embedding, Work
from ..embedding.accumulation import inner
from ..embedding.inputs import immutable
from ..retrieval import Matches
from .dataset import Contexts


@dataclass(frozen=True, slots=True, eq=False)
class Explanation:
    """One candidate score decomposed by history position, in chronological order.

    Terms use the exact stored FP32 coefficients and FP32 table
    values with FP64 inner products. The actual search used the
    pooled query rounded to FP32. The difference is reported as a
    residual instead of being attributed to any history position.
    """

    row: int
    score: float
    items: np.ndarray
    weights: np.ndarray
    contributions: np.ndarray
    residual: float

    def by_item(self):
        """Merge repeated history items without losing small terms to cancellation."""
        groups = {}
        for item, score in zip(self.items, self.contributions, strict=True):
            groups.setdefault(int(item), []).append(float(score))
        return {row: math.fsum(scores) for row, scores in groups.items()}


@dataclass(frozen=True, slots=True, eq=False)
class Attributions:
    """Packed score contributions for all active candidates. No entries for suffix padding."""

    contexts: Contexts
    matches: Matches
    offsets: np.ndarray
    contributions: np.ndarray
    work: Work

    def matrix(self, query):
        """A [returned candidates, retained history events] view for one source query."""
        i = integer(query, "query", self.contexts.size - 1)
        begin, end = self.offsets[i:i + 2]
        width = int(self.contexts.offsets[i + 1] - self.contexts.offsets[i])
        return self.contributions[begin:end].reshape(int(self.matches.counts[i]), width)

    def explain(self, query, position):
        """Select a zero-based position among the candidates returned for a local query."""
        i = integer(query, "query", self.contexts.size - 1)
        j = integer(position, "candidate position", int(self.matches.counts[i]) - 1)
        scores = self.matrix(i)[j]
        ids, weights = self.contexts.history(i)
        answer = float(self.matches.scores[i, j])
        difference = math.fsum([answer, *(-float(score) for score in scores)])
        return Explanation(int(self.matches.ids[i, j]), answer, ids, weights, scores, difference)


def _lengths(contexts, matches, resources, budget):
    budget.admit(32 * (contexts.size + 1))
    lengths = np.diff(contexts.offsets).astype("<i8")
    offsets = np.zeros(contexts.size + 1, dtype="<i8")
    np.cumsum(lengths * matches.counts, out=offsets[1:])
    total = int(offsets[-1])
    if total > resources.explanations:
        raise ValueError("explanations exceed the contribution limit")
    if total * matches.table.width > resources.search.products:
        raise ValueError("explanation work exceeds the product limit")
    return offsets


def _candidate_table(tx, state, matches, resources):
    _, rows = matches.packed()
    lookup = Embedding(matches.table, padding=state.layout.padding)
    values, candidate = lookup._lookup(tx, state._weights, rows, None, None, None,
                                        state.identity, resources.routing)
    return values, candidate.work


def _contributions(tape, contexts, offsets, matches, candidates):
    # Reuse the unique context vectors already retained by the
    # weighted lookup tape. A repeated row gets one contribution
    # per occurrence, even across overlapping sessions.
    adjoint = tape._adjoint
    vectors = adjoint.saved
    remap = adjoint.outbound.positions
    if vectors is None or remap.size != contexts.ids.size:
        raise RuntimeError("explanations require an unpadded weighted lookup tape")
    result = np.empty(int(offsets[-1]), dtype="<f8")
    head = 0
    for query, count in enumerate(matches.counts):
        start, end = contexts.offsets[query:query + 2]
        weights = contexts.weights[start:end]
        columns = remap[start:end]
        block = result[offsets[query]:offsets[query + 1]].reshape(int(count), len(weights))
        for i in range(int(count)):
            candidate = candidates[head + i]
            for j, (weight, column) in enumerate(zip(weights, columns, strict=True)):
                block[i, j] = float(weight) * inner(vectors[column], candidate)
        head += int(count)
    if head != len(candidates):
        raise RuntimeError("attribution and candidate counts differ")
    return immutable(result)


def attribute(tx, state, tape, contexts, matches, resources):
    offsets = _lengths(contexts, matches, resources, tx.budget)
    # Charge the offsets and contributions, plus row IDs and the
    # mask produced by packing the dense search answers.
    count = int(matches.counts.sum())
    charge = (3 * offsets.nbytes + 16 * int(offsets[-1])
              + matches.ids.size + 8 * count)
    with tx.reserve(charge):
        candidates, work = _candidate_table(tx, state, matches, resources)
        tx.budget.admit(candidates.nbytes)
        terms = _contributions(tape, contexts, offsets, matches, candidates)
    return Attributions(contexts, matches, immutable(offsets), terms, work)
