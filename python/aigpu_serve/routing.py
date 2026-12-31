# SPDX-License-Identifier: Apache-2.0
"""Deterministic grouped expert selection and compact token dispatch."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Mixture
from .errors import NumericalError, ResourceLimit, array, check, integer, readonly, state


def sigmoid(x):
    with np.errstate(under="ignore"):
        z = np.exp(-np.abs(x))
    return np.where(x >= 0, 1 / (1 + z), z / (1 + z))


def gate_scores(logits, function):
    check(isinstance(logits, np.ndarray) and logits.ndim == 2 and logits.shape[1] > 0,
          "invalid router logits")
    array(logits, logits.shape, "router")
    x = logits.astype(np.float64, copy=False)
    if function == "sigmoid":
        return sigmoid(x)
    check(function == "softmax", "unknown expert scoring function")
    with np.errstate(over="ignore", under="ignore"):
        weights = np.exp(x - np.max(x, axis=1, keepdims=True))
        return weights / np.sum(weights, axis=1, keepdims=True)


def _top(scores, count):
    """Stable row order. Lower expert IDs win exact ties."""
    if count == 1:
        return np.argmax(scores, axis=1)[:, None]
    return np.argsort(-scores, axis=1, kind="stable")[:, :count]


def _eligible(spec, rank_scores):
    if spec.groups == spec.selected_groups:
        return rank_scores
    grouped = rank_scores.reshape(len(rank_scores), spec.groups, spec.group_size)
    if spec.correction:
        top = np.partition(grouped, -2, axis=-1)[:, :, -2:]
        priorities = top.sum(axis=2)
    else:
        priorities = grouped.max(axis=2)
    chosen = _top(priorities, spec.selected_groups)
    mask = np.zeros((len(grouped), spec.groups), dtype=bool)
    np.put_along_axis(mask, chosen, True, axis=1)
    return np.where(mask[:, :, None], grouped, -np.inf).reshape(rank_scores.shape)


@dataclass(frozen=True, slots=True)
class Dispatch:
    expert: int
    rows: np.ndarray
    choices: np.ndarray
    coefficients: np.ndarray

    def __len__(self):
        return len(self.rows)

    def gather(self, hidden):
        return hidden[self.rows]

    def combine(self, out, values):
        array(values, (len(self), out.shape[1]), "expert output")
        # Each token selects a given expert at most once.
        out[self.rows] += values * self.coefficients[:, None]


@dataclass(frozen=True, slots=True)
class Routes:
    indices: np.ndarray
    weights: np.ndarray
    counts: np.ndarray
    offsets: np.ndarray
    order: np.ndarray

    @classmethod
    def pack(cls, indices, weights, experts):
        flat = indices.reshape(-1)
        counts = np.bincount(flat, minlength=experts)
        offsets = np.empty(experts + 1, dtype=np.int64)
        offsets[0] = 0
        np.cumsum(counts, out=offsets[1:])
        order = np.argsort(flat, kind="stable")
        return cls(readonly(indices), readonly(weights), readonly(counts),
                   readonly(offsets), readonly(order))

    @property
    def active_experts(self):
        return int(np.count_nonzero(self.counts))

    @property
    def selected(self):
        return self.indices.shape[1]

    @property
    def load_ratio(self):
        total = self.indices.size
        return int(self.counts.max()) * len(self.counts) / total if total else 0.

    def dispatches(self, *, chunk=None):
        maximum = self.indices.size or 1
        chunk = maximum if chunk is None else integer(chunk, "dispatch chunk", 1)
        for expert in np.flatnonzero(self.counts):
            stop = int(self.offsets[expert + 1])
            for start in range(int(self.offsets[expert]), stop, chunk):
                positions = self.order[start:min(start + chunk, stop)]
                rows, slots = np.divmod(positions, self.selected)
                coeff = self.weights[rows, slots]
                yield Dispatch(int(expert), readonly(rows), readonly(slots), readonly(coeff))

    def audit(self):
        state(self.indices.shape == self.weights.shape, "routing weight mismatch")
        state(np.all(np.isfinite(self.weights)) and np.all(self.weights >= 0), "invalid route weight")
        state(int(self.counts.sum()) == self.indices.size, "route ledger mismatch")
        state(np.array_equal(self.counts, np.diff(self.offsets)), "expert offsets mismatch")
        state(not np.any(np.diff(np.sort(self.indices, axis=1), axis=1) == 0),
              "duplicate expert in a route")
        state(np.array_equal(np.sort(self.order), np.arange(self.indices.size)),
              "dispatch is not a permutation")


def route(logits, spec, *, correction=None, score_limit=1 << 24):
    """Rank with optional group correction but mix the original gate scores."""
    check(isinstance(spec, Mixture), "expected mixture configuration")
    check(isinstance(logits, np.ndarray) and logits.ndim == 2, "invalid expert gate")
    check(logits.size <= integer(score_limit, "router score limit", 1),
          "routing table too large", ResourceLimit)
    array(logits, (len(logits), spec.experts), "gate logits")
    scores = gate_scores(logits, spec.scoring)
    if spec.correction:
        array(correction, (spec.experts,), "expert correction")
        ranks = scores + correction[None, :]
    else:
        check(correction is None, "unexpected expert correction")
        ranks = scores
    eligible = _eligible(spec, ranks)
    indices = _top(eligible, spec.selected)
    weights = np.take_along_axis(scores, indices, axis=1)
    if spec.normalize:
        mass = np.sum(weights, axis=1, keepdims=True)
        check(np.all(mass > 0), "selected experts have zero mass", NumericalError)
        weights /= mass
    with np.errstate(over="ignore"):
        scaled = (weights * spec.scale).astype(np.float32)
    check(np.isfinite(scaled).all(), "nonfinite expert weight", NumericalError)
    return Routes.pack(indices, scaled, spec.experts)


@dataclass(frozen=True, slots=True)
class DispatchStats:
    tokens: int
    calls: int
    assignments: int
    active_experts: int
    max_tokens: int
    load_ratio: float
    counts: tuple[int, ...]


class GroupedExperts:
    """Compute each active expert once per bounded token block."""

    def __init__(self, spec, *, chunk=256, score_limit=1 << 24):
        check(isinstance(spec, Mixture), "expected expert configuration")
        self.spec = spec
        self.chunk = integer(chunk, "expert chunk", 1, 1 << 20)
        self.score_limit = integer(score_limit, "score limit", 1)

    def execute(self, hidden, logits, evaluate, *, correction=None):
        def by_number(dispatch, gathered):
            return evaluate(dispatch.expert, gathered)
        return self.execute_indexed(hidden, logits, by_number, correction=correction)

    def execute_indexed(self, hidden, logits, evaluate, *, correction=None):
        """Preserve the original packed token indices through expert permutation."""
        check(isinstance(hidden, np.ndarray) and hidden.ndim == 2, "expected token matrix")
        array(hidden, hidden.shape, "expert inputs", exact_dtype=np.float32)
        check(len(hidden) == len(logits), "expert input count mismatch")
        plan = route(logits, self.spec, correction=correction, score_limit=self.score_limit)
        out = np.zeros_like(hidden, dtype=np.float32)
        calls = 0
        for batch in plan.dispatches(chunk=self.chunk):
            result = evaluate(batch, batch.gather(hidden))
            with np.errstate(over="ignore", invalid="ignore"):
                batch.combine(out, result)
            calls += 1
        check(np.isfinite(out).all(), "nonfinite mixture output", NumericalError)
        stats = DispatchStats(len(hidden), calls, plan.indices.size, plan.active_experts,
                              int(plan.counts.max()), plan.load_ratio, tuple(map(int, plan.counts)))
        return out, stats
