# SPDX-License-Identifier: Apache-2.0
"""Embedding gathers, ragged reductions and their source-local transposes."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .accumulation import Accumulator, inner, publish
from .inputs import Batch, Outbound, immutable, numeric


def _unpooled(batch, outbound, received):
    shape = batch.shape
    output = np.zeros((shape.tokens, shape.width), dtype=np.float32)
    if batch.weights is None:
        output[batch.active] = received[outbound.positions]
    else:
        for i, (token, row) in enumerate(zip(batch.active, outbound.positions)):
            product = received[row].astype(np.float64) * float(batch.weights[i])
            output[token] = publish(product, "weighted embedding")
    return output.reshape(shape.output)


def _sum(batch, outbound, received, mean):
    shape = batch.shape
    sums = Accumulator(shape.rows, shape.width)
    for i, (bag, row) in enumerate(zip(batch.output_rows, outbound.positions)):
        value = received[row].astype(np.float64)
        if batch.weights is not None:
            value *= float(batch.weights[i])
        sums.add(bag, value)
    result = sums.result()
    if mean:
        result /= np.maximum(1, batch.lengths[:, None])
    return publish(result, "pooled embedding")


def _maximum(batch, outbound, received):
    shape = batch.shape
    output = np.zeros(shape.output, dtype=np.float32)
    winners = np.full(shape.output, -1, dtype=np.intp)
    for i, (bag, row) in enumerate(zip(batch.output_rows, outbound.positions)):
        values = received[row]
        # The first active position wins a tie, including for -0/+0.
        mask = (winners[bag] < 0) | (values > output[bag])
        np.copyto(output[bag], values, where=mask)
        winners[bag, mask] = i
    return output, immutable(winners)


@dataclass(frozen=True, slots=True, eq=False)
class Adjoint:
    """Immutable saved data for a reusable local transpose.

    Weight pullbacks require the values from the original table read.
    A max pullback saves one winner per feature. All other pullbacks
    need only the routing maps.
    """

    batch: Batch
    outbound: Outbound
    mode: str
    winners: np.ndarray | None
    saved: np.ndarray | None

    @staticmethod
    def forward(mode, batch, outbound, received):
        expected = (outbound.identifiers.size, batch.shape.width)
        numeric(received, expected, "received embeddings")
        winners = None
        if mode == "none":
            result = _unpooled(batch, outbound, received)
        elif mode == "max":
            result, winners = _maximum(batch, outbound, received)
        else:
            result = _sum(batch, outbound, received, mode == "mean")
        saved = immutable(received) if batch.weights is not None else None
        return result, Adjoint(batch, outbound, mode, winners, saved)

    def _gradient(self, index, row, upstream):
        value = upstream[row].astype(np.float64)
        if self.mode == "max":
            value[self.winners[row] != index] = 0
        elif self.mode == "mean":
            value /= self.batch.lengths[row]
        return value

    def backward(self, upstream):
        shape = self.batch.shape
        seed = numeric(upstream, shape.output, "embedding upstream").reshape(shape.rows, shape.width)
        result = Accumulator(self.outbound.identifiers.size, shape.width)
        samples = np.zeros(shape.tokens, dtype=np.float64) if self.saved is not None else None
        for i, (target, row) in enumerate(zip(self.batch.output_rows, self.outbound.positions)):
            gradient = self._gradient(i, target, seed)
            if samples is not None:
                samples[self.batch.active[i]] = inner(seed[target], self.saved[row])
                gradient *= float(self.batch.weights[i])
            result.add(row, gradient)
        if samples is not None:
            samples = publish(samples, "sample-weight gradient").reshape(shape.indices)
        return result.packets(), samples
