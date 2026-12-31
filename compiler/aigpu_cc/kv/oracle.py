# SPDX-License-Identifier: Apache-2.0
"""Independent, unpadded history traversal and dense binary64 per-row attention."""

from __future__ import annotations

from dataclasses import dataclass, field
import math

import numpy as np

from ..ir import InvalidIR, Tensor
from ..ir.types import integer
from .plan import Step, coefficients
from .state import State, counter


@dataclass(frozen=True, slots=True)
class Budget:
    """Bound the per-step validation work, separate from TensorIR graph admission."""

    max_rows: int = 262144
    max_pairs: int = 32 << 20
    max_products: int = 500_000_000

    def __post_init__(self):
        for name in self.__slots__:
            integer(getattr(self, name), name, 1, (1 << 63)-1)

    def check(self, step):
        if type(step) is not Step:
            raise InvalidIR("expected a checked stream invocation")
        n = sum(step.chunk.active)*step.spec.heads
        if n > self.max_rows:
            raise InvalidIR("validation row count exceeds the oracle budget")
        pairs = step.scores
        if pairs > self.max_pairs:
            raise InvalidIR("validation score count exceeds the oracle budget")
        if pairs*(step.spec.width+step.spec.values) > self.max_products:
            raise InvalidIR("validation products exceed the oracle budget")


def _rotate(value, spec, tables):
    """Apply the declared storage rounding after an FP32 rotation of each new vector."""
    if spec.rotary is None:
        return value
    r = spec.rotary
    x = value.array().astype(np.float32)
    y = x.copy()
    cosine = tables["cosine"].array()
    sine = tables["sine"].array()
    if r.interleaved:
        pair = x[..., :r.width].reshape(*x.shape[:-1], r.width//2, 2)
        left = pair[..., 0]
        right = pair[..., 1]
        a, b = slice(0, r.width, 2), slice(1, r.width, 2)
    else:
        left, right = np.split(x[..., :r.width], 2, axis=-1)
        a, b = slice(0, r.width//2), slice(r.width//2, r.width)
    with np.errstate(over="ignore", invalid="ignore"):
        y[..., a] = left*cosine-right*sine
        y[..., b] = left*sine+right*cosine
    rounded = Tensor.from_array(y, value.type)
    if not np.isfinite(rounded.array()).all():
        raise InvalidIR("rotary transform produced nonfinite components")
    return rounded


@dataclass(frozen=True, slots=True)
class Row:
    """One valid query's score vector indexed by absolute source token positions."""

    lane: int
    head: int
    position: int
    first: int
    scores: tuple[float, ...] = field(repr=False)
    probabilities: tuple[float, ...] = field(repr=False)

    @property
    def peak(self):
        return self.first+max(range(len(self.scores)), key=self.scores.__getitem__)

    @property
    def entropy(self):
        return math.fsum(-p*math.log(p) for p in self.probabilities if p)

    def describe(self):
        return {
            "lane": self.lane, "head": self.head, "position": self.position, "first": self.first,
            "peak_position": self.peak, "entropy_nats": self.entropy,
            "scores": self.scores, "probabilities": self.probabilities,
        }


class _Rows:
    """Unpadded current features and previous suffixes, with no reference to generated indices."""

    def __init__(self, step):
        self.step = step
        self.spec = step.spec
        angles = coefficients(self.spec, step.state.position)
        x = step.chunk.features
        self.queries = _rotate(x["query"], self.spec, angles).array()
        self.keys = _rotate(x["key"], self.spec, angles).array()
        self.values = x["value"].array()
        self.past_key = step.state.buffers["past_key"].array()
        self.past_value = step.state.buffers["past_value"].array()

    def lane(self, i):
        tail = self.spec.capacity-self.step.state.valid[i]
        n = self.step.chunk.active[i]
        k = np.concatenate((self.past_key[i, :, tail:], self.keys[i, :, :n]), axis=1)
        v = np.concatenate((self.past_value[i, :, tail:], self.values[i, :, :n]), axis=1)
        return k, v

    def score(self, lane, head, row, k):
        spec = self.spec
        end = self.step.state.valid[lane]+row+1
        start = max(0, end-1-spec.history)
        group = head//spec.group_size
        q = self.queries[lane, head, row].astype(np.float64)
        keys = k[group, start:end].astype(np.float64)
        score = (keys @ q)*spec.scale
        if spec.slopes is not None:
            score += np.arange(1-len(score), 1, dtype=np.float64)*spec.slopes[head]
        with np.errstate(under="ignore"):
            weights = np.exp(score-score.max())
        weights /= weights.sum()
        return group, start, end, score, weights


def trace(step, lane, head, row, *, budget=Budget()):
    """Inspect the exact token numbering, normalized mass and entropy for one active query."""
    if type(budget) is not Budget:
        raise InvalidIR("expected a KV oracle budget")
    budget.check(step)
    integer(lane, "trace lane", 0, step.spec.batch-1)
    integer(head, "trace query head", 0, step.spec.heads-1)
    integer(row, "trace query index", 0, step.spec.chunk-1)
    if row >= step.chunk.active[lane]:
        raise InvalidIR("cannot trace a padded query")
    view = _Rows(step)
    k, _ = view.lane(lane)
    _, _, _, scores, weights = view.score(lane, head, row, k)
    position = step.state.position[lane]+row
    return Row(lane, head, position, position-len(scores)+1, tuple(scores.tolist()), tuple(weights.tolist()))


@dataclass(frozen=True, slots=True)
class Expected:
    context: Tensor
    state: State

    @property
    def outputs(self):
        return {"context": self.context, "next_key": self.state.buffers["past_key"],
                "next_value": self.state.buffers["past_value"],
                "next_valid": counter(self.state.spec, self.state.valid)}


def oracle(step, *, budget=Budget()):
    """Compute context and accepted state from independently sliced, chronological buffers."""
    if type(budget) is not Budget:
        raise InvalidIR("expected a KV oracle budget")
    budget.check(step)
    view = _Rows(step)
    spec = step.spec
    output = np.zeros(spec.context.shape, dtype=np.float64)
    caches = {key: np.zeros(t.shape, dtype=np.float32) for key, t in spec.cache.items()}
    next_positions = []
    visited = 0
    for i, length in enumerate(step.chunk.active):
        keys, values = view.lane(i)
        for h in range(spec.heads):
            for row in range(length):
                group, first, stop, _, p = view.score(i, h, row, keys)
                output[i, h, row] = p @ values[group, first:stop].astype(np.float64)
                visited += len(p)
        n = step.chunk.accept[i]
        next_positions.append(step.state.position[i]+n)
        stop = keys.shape[1]-length+n
        first = max(0, stop-spec.capacity)
        begin = spec.capacity-(stop-first)
        caches["past_key"][i, :, begin:] = keys[:, first:stop]
        caches["past_value"][i, :, begin:] = values[:, first:stop]
    if visited != step.scores:
        raise InvalidIR("active score accounting differs from independent history traversal")
    tensors = {key: Tensor.from_array(caches[key], t) for key, t in spec.cache.items()}
    state = State(spec, tensors, next_positions, origin=step.state.origin)
    return Expected(Tensor.from_array(output, spec.context), state)
