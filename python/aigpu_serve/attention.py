# SPDX-License-Identifier: Apache-2.0
"""Online grouped-query attention over non-contiguous KV pages."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from .blocks import View
from .errors import (NumericalError, ResourceLimit, array, check, integer, state)
from .masks import Mask, Policy


@dataclass(frozen=True, slots=True)
class AttentionCost:
    query_tiles: int
    page_visits: int
    key_vectors: int
    evaluated_pairs: int
    visible_pairs: int
    largest_score_tile: int


@dataclass(frozen=True, slots=True)
class AttentionResult:
    output: np.ndarray
    logsumexp: np.ndarray
    cost: AttentionCost

    @property
    def empty(self):
        return np.isneginf(self.logsumexp)


class Online:
    """Unnormalized softmax state, rescaled around a per-row maximum."""

    def __init__(self, queries, heads, groups, width):
        shape = (queries, heads, groups, 1)
        self.maximum = np.full(shape, -np.inf, dtype=np.float64)
        self.mass = np.zeros(shape, dtype=np.float64)
        self.numerator = np.zeros((*shape[:3], width), dtype=np.float64)

    @staticmethod
    def _weights(old, new):
        # For fully masked rows both maxima are -inf. They carry zero
        # probability mass, so the choice of origin is arbitrary.
        shifted = np.full_like(old, -np.inf)
        np.subtract(old, new, out=shifted, where=np.isfinite(old))
        with np.errstate(under="ignore"):
            return np.exp(shifted)

    def _rescale(self, maximum):
        origin = np.maximum(self.maximum, maximum)
        previous = self._weights(self.maximum, origin)
        self.mass *= previous
        self.numerator *= previous
        self.maximum = origin

    def add(self, scores, values):
        maximum = np.max(scores, axis=-1, keepdims=True)
        self._rescale(maximum)
        weights = self._weights(scores, self.maximum)
        self.mass += np.sum(weights, axis=-1, keepdims=True)
        self.numerator += np.einsum("qhgk,khd->qhgd", weights, values, dtype=np.float64)

    def merge(self, other):
        """Combine independently computed key partitions without normalizing."""
        check(isinstance(other, Online) and self.numerator.shape == other.numerator.shape,
              "incompatible attention partials")
        state(self is not other, "cannot merge attention state into itself")
        self._rescale(other.maximum)
        fraction = self._weights(other.maximum, self.maximum)
        self.mass += fraction * other.mass
        self.numerator += fraction * other.numerator

    def finish(self):
        valid = self.mass > 0
        normalized = np.zeros_like(self.numerator)
        np.divide(self.numerator, self.mass, where=valid, out=normalized)
        partition = np.full_like(self.mass, -np.inf)
        np.log(self.mass, where=valid, out=partition)
        np.add(self.maximum, partition, where=valid, out=partition)
        q, h, g, d = normalized.shape
        with np.errstate(over="ignore"):
            out = normalized.reshape(q, h * g, d).astype(np.float32)
        check(np.isfinite(out).all(), "attention output overflow", NumericalError)
        return out, partition.reshape(q, h * g)


@dataclass(slots=True)
class Tally:
    queries: int = 0
    visits: int = 0
    keys: int = 0
    evaluated: int = 0
    visible: int = 0
    peak: int = 0

    def add(self, scores, tile):
        self.visits += 1
        self.keys += tile.count * tile.keys.shape[1]
        self.evaluated += scores.size
        self.visible += int(np.count_nonzero(np.isfinite(scores)))
        self.peak = max(self.peak, scores.size)

    def finish(self):
        return AttentionCost(self.queries, self.visits, self.keys, self.evaluated,
                             self.visible, self.peak)


def _positions(value, count, length):
    if value is None:
        check(count <= length, "more queries than cached positions")
        return np.arange(length - count, length, dtype=np.int64)
    data = np.asarray(value)
    check(data.dtype.kind in "iu" and data.shape == (count,), "invalid query positions")
    check(np.all(data >= 0) and np.all(data < length), "query position outside cache")
    return data.astype(np.int64, copy=False)


def _score(query, tile, positions, scale, policy, mask, offset):
    with np.errstate(over="ignore", invalid="ignore"):
        scores = np.einsum("qhgd,khd->qhgk", query, tile.keys, dtype=np.float64)
        scores *= scale
    check(np.isfinite(scores).all(), "nonfinite attention score", NumericalError)
    if policy.softcap is not None:
        with np.errstate(over="ignore"):
            scores /= policy.softcap
        np.tanh(scores, out=scores)
        scores *= policy.softcap
    keys = np.arange(tile.start, tile.stop, dtype=np.int64)
    visible, distance = policy.visibility(positions, keys)
    if policy.slopes is not None:
        slopes = np.asarray(policy.slopes).reshape(1, *scores.shape[1:3], 1)
        scores -= np.abs(distance[:, None, None, :]) * slopes
    with np.errstate(over="ignore", invalid="ignore"):
        mask.apply(scores, offset, tile.start, tile.stop)
    check(not np.any(np.isnan(scores) | np.isposinf(scores)), "invalid attention bias", NumericalError)
    np.copyto(scores, -np.inf, where=~visible[:, None, None, :])
    return scores


def attend(query, view, layer, *, positions=None, policy=None, mask=None,
           query_tile=32, split=1, score_limit=1 << 22, output_limit=1 << 30):
    """Evaluate one sequence. No concatenated KV buffer or context-square mask.

    Query shape is [tokens, heads, key_width]. Consecutive groups of query
    heads share a KV head. Keys already include any rotary transformation.
    The optional additive mask uses -inf to exclude individual scores.
    Fully masked rows return zero and a log partition of -inf.
    """
    check(isinstance(view, View), "expected a cache view")
    geo = view.geometry
    check(isinstance(query, np.ndarray) and query.ndim == 3, "expected rank-three queries")
    count, heads, width = query.shape
    check(count > 0 and heads > 0 and heads % geo.heads == 0, "invalid query group size")
    array(query, (count, heads, geo.key_width), "query")
    view.table(layer)
    groups = heads // geo.heads
    policy = Policy() if policy is None else policy
    check(isinstance(policy, Policy), "expected an attention policy")
    check(policy.slopes is None or len(policy.slopes) == heads, "ALiBi head count mismatch")
    query_tile = integer(query_tile, "query tile", 1, 4096)
    split = integer(split, "key splits", 1, 256)
    score_limit = integer(score_limit, "score limit", 1)
    output_limit = integer(output_limit, "output limit", 1)
    chunk = min(view.length, geo.page_size)
    check(count * heads * (geo.value_width * 4 + 8) <= output_limit,
          "attention output too large", ResourceLimit)
    pos = _positions(positions, count, view.length)
    actual_tile = min(query_tile, count, score_limit // (heads * chunk))
    check(actual_tile > 0, "a single score page exceeds the workspace limit", ResourceLimit)
    masking = Mask(mask, count, heads, view.length)
    scale = policy.scale if policy.scale is not None else 1.0 / math.sqrt(width)
    out = np.empty((count, heads, geo.value_width), dtype=np.float32)
    logz = np.empty((count, heads), dtype=np.float64)
    tally = Tally()

    for start in range(0, count, actual_tile):
        stop = min(count, start + actual_tile)
        n = stop - start
        q = query[start:stop].reshape(n, geo.heads, groups, width)
        indices = pos[start:stop]
        tally.queries += 1
        total = Online(n, geo.heads, groups, geo.value_width)
        spans = tuple(policy.ranges(indices, view.length))
        granularity = (view.length + split - 1) // split
        for boundary in range(0, view.length, granularity):
            limit = min(view.length, boundary + granularity)
            partial = None
            for lo, hi in spans:
                a, b = max(lo, boundary), min(hi, limit)
                if a >= b:
                    continue
                if partial is None:
                    partial = total if split == 1 else Online(n, geo.heads, groups, geo.value_width)
                for tile in view.tiles(layer, start=a, stop=b):
                    scores = _score(q, tile, indices, scale, policy, masking, start)
                    tally.add(scores, tile)
                    partial.add(scores, tile.values)
            if partial is not None and partial is not total:
                total.merge(partial)
        out[start:stop], logz[start:stop] = total.finish()
    return AttentionResult(out, logz, tally.finish())


def attend_batch(query, reservation, layer, *, policy=None, masks=None, output_limit=1 << 30, **kwargs):
    """Attend in the same ragged packing order as Append.write_batch."""
    check(isinstance(query, np.ndarray) and query.ndim == 3 and len(query) == reservation.count,
          "wrong packed query shape")
    check(masks is None or isinstance(masks, dict) and masks.keys() <= set(reservation.names),
          "mask for unknown sequence")
    offset = 0
    heads = query.shape[1]
    width = reservation.geometry.value_width
    check(heads > 0 and heads % reservation.geometry.heads == 0, "invalid query group size")
    required = reservation.count * heads * (width * 4 + 8)
    check(required <= integer(output_limit, "output limit", 1), "batch output too large", ResourceLimit)
    outputs = np.empty((reservation.count, heads, width), np.float32)
    costs = {}
    for name in reservation.names:
        stop = offset + len(reservation.ids(name))
        mask = None if masks is None else masks.get(name)
        result = attend(query[offset:stop], reservation.view(name), layer,
                        positions=reservation.positions(name), policy=policy, mask=mask,
                        output_limit=output_limit, **kwargs)
        outputs[offset:stop] = result.output
        costs[name] = result.cost
        offset = stop
    return outputs, costs
