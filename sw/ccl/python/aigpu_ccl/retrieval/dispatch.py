# SPDX-License-Identifier: Apache-2.0
"""Deliver one distributed scan through an explicitly borrowed owner backend."""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from . import activity, operands, ranking, scorer
from .exchange import PAIR


class Mismatch(ArithmeticError):
    """First differing candidate of a verified engine result, in global query order."""

    def __init__(self, rank, query, slot, expected, observed):
        self.rank = rank
        self.query = query
        self.slot = slot
        self.expected = self._describe(expected)
        self.observed = self._describe(observed)
        super().__init__(f"rank {rank} at query {query} slot {slot} expected "
                         f"{self.expected}, received {self.observed}")

    @staticmethod
    def _describe(record):
        # Include the sign of a zero score, lost by a numerical allclose.
        return int(record["row"]), float(record["score"]).hex()


def _verify(rank, observed, expected):
    if not expected.size:
        return
    left = memoryview(observed).cast("B")
    right = memoryview(expected).cast("B")
    if left == right:
        return
    # Locate a failure without allocating a full-size mask under the
    # table reader's array budget. Compare complete PAIR records.
    low, high = 0, expected.size
    while high - low > 1:
        middle = (low + high) // 2
        part = slice(low * PAIR.itemsize, middle * PAIR.itemsize)
        if left[part] == right[part]:
            low = middle
        else:
            high = middle
    query, slot = divmod(low, expected.shape[1])
    raise Mismatch(rank, query, slot, expected[query, slot], observed[query, slot])


def _scan(index, tx, image, forecast, queries, blocked):
    engine = index.scorer.engine
    plan = forecast.plan
    offsets = blocked.offsets.view(np.uint64)
    check = None
    if forecast.verify:
        reference = operands.floats(queries, tx)
        check = ranking.Reference(index, reference, blocked, plan.capacity)
    with engine.begin(forecast.shape, queries, offsets=offsets, exclusions=blocked.rows) as scan:
        if scan.plan != plan:
            raise ValueError("owner engine admission changed between estimate and begin")

        def submit(lower, tile):
            # The engine consumes the frozen tile before verification.
            # The optional checker independently decodes its elements.
            scan.push(lower, tile)
            if check is not None:
                check.push(lower, operands.floats(tile, tx))

        if plan.maximum_tile:
            ranking.visit(index, tx, image, forecast.tiles(), submit,
                          compact=index.scorer.compact)
        result = scan.finish()
    entries = result.entries
    if (entries.dtype != PAIR or entries.shape != (len(queries), plan.capacity)
            or not entries.flags.c_contiguous):
        raise ValueError("unexpected owner output layout")
    if check is not None:
        _verify(tx.rank, entries, check.finish())
    return result


def execute(index, tx, exchange, source, batch, limits, versions):
    """Check the actual shard's storage and issue one scan for every owner.

    Each owner publishes execution counters before the candidate
    shuffle. Local failures propagate via the enclosing group abort.
    A failed call never switches back to Python scoring.
    """
    activity.room(tx)
    with ranking.capture(index, tx, source, versions) as image:
        layout = None if image is None else image.schema[index.table.name]
        forecast = scorer.plan(index, exchange, layout, tx.budget, limits)
        queries, blocked = exchange.gather(index, tx, batch)
        result = _scan(index, tx, image, forecast, queries, blocked)
    execution = activity.publish(tx, index, exchange, blocked, forecast, result.receipt)
    return result.entries, blocked, replace(forecast.work, execution=execution)
