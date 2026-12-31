# SPDX-License-Identifier: Apache-2.0
"""Hard-negative sampled softmax, both local pullbacks and globally weighted observations."""

from __future__ import annotations

from dataclasses import dataclass
import math
import struct

import numpy as np

from ..embedding.accumulation import Accumulator, publish
from ..embedding.inputs import immutable


def _difference(query, row, positive):
    # A large shared component in two dot products can erase all
    # discriminating features. Accumulate their difference directly.
    def terms():
        for feature, value, reference in zip(query, row, positive):
            yield float(feature) * float(value)
            yield -float(feature) * float(reference)
    return math.fsum(terms())


def _probabilities(relative):
    """Return cross entropy and the probabilities of the selected negatives."""
    peak = max(0.0, float(relative.max(initial=0)))
    with np.errstate(under="ignore"):
        negative = np.exp(relative - peak)
        total = math.fsum(map(float, negative))
        if not peak:
            return math.log1p(total), negative / (1 + total)
        mass = total + math.exp(-peak)
        return peak + math.log(mass), negative / mass


def requests(labels, matches):
    """Ragged lookup with the target first, then just the active hard negatives."""
    counts = matches.counts + 1
    offsets = np.empty(counts.size + 1, dtype=np.intp)
    offsets[0] = 0
    np.cumsum(counts, out=offsets[1:])
    ids = np.empty(int(offsets[-1]), dtype="i8")
    for i, start in enumerate(offsets[:-1]):
        ids[start] = labels[i]
        ids[start + 1:offsets[i + 1]] = matches.ids[i, :matches.counts[i]]
    return offsets, ids


@dataclass(frozen=True, slots=True, eq=False)
class Objective:
    """Mean over all source queries. The two local derivatives are already normalized."""

    local: np.ndarray
    mean: float
    queries: np.ndarray
    rows: np.ndarray


def differentiate(tx, queries, offsets, vectors, size, temperature, margin):
    """Take the derivative for a fixed candidate set. The ranking itself has no derivative."""
    loss = np.empty(len(queries), dtype="f8")
    features = Accumulator(len(queries), queries.shape[1])
    seeds = np.zeros_like(vectors, dtype="f8")
    factor = 1.0 / (max(1, size) * temperature)
    with np.errstate(under="ignore"):
        for i, query in enumerate(queries):
            first = offsets[i]
            positive = vectors[first]
            negatives = vectors[first + 1:offsets[i + 1]]
            relative = np.asarray([(_difference(query, row, positive) + margin) / temperature
                                   for row in negatives], dtype="f8")
            loss[i], probabilities = _probabilities(relative)
            vector = query.astype(np.float64)
            for j, (weight, negative) in enumerate(zip(probabilities, negatives)):
                coefficient = float(weight) * factor
                seeds[first + j + 1] = coefficient * vector
                features.add(i, coefficient * negative.astype(np.float64))
                features.add(i, -coefficient * positive.astype(np.float64))
            seeds[first] = -math.fsum(map(float, probabilities)) * factor * vector
    payload = struct.pack("<d", math.fsum(map(float, loss)))
    reports = tx._gather("sampled_loss", payload)
    if any(len(record) != 8 for record in reports):
        raise ValueError("invalid loss summary")
    values = [struct.unpack("<d", data)[0] for data in reports]
    if any(not math.isfinite(value) or value < 0 for value in values):
        raise ValueError("invalid loss value")
    mean = math.fsum(values) / max(1, size)
    return Objective(immutable(loss), mean, publish(features.result(), "query derivative"),
                     publish(seeds, "row derivative"))
