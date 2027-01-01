# SPDX-License-Identifier: Apache-2.0
"""Deterministic blocked top-k ranking and checked merge of rank-ordered owner streams."""

from __future__ import annotations

import heapq
import math

import numpy as np

from aigpu_drm.tensor.transfer import frozen_array

from .._util import instance
from ..conversions import decode
from ..embedding.accumulation import inner
from ..managed import Shard
from ..replicated.buckets import scalar_dtype
from .exchange import PAIR


def _offer(heap, count, row, score):
    # The weakest item is the lowest score or the largest global
    # row ID at equal score, irrespective of local shard order.
    key = (score, -row)
    if len(heap) < count:
        heapq.heappush(heap, key)
    elif key > heap[0]:
        heapq.heapreplace(heap, key)


def _norm(vector):
    return math.sqrt(inner(vector, vector))


def _metric(metric, left, right, normals):
    if metric == "l2":
        return -math.fsum((float(x) - float(y)) ** 2 for x, y in zip(left, right))
    product = inner(left, right)
    if metric == "dot":
        return product
    if not normals:
        return 0.0
    return min(1.0, max(-1.0, product / normals))


def _score(index, queries, norms, blocked, lower, tile, heaps, cap):
    upper = lower + len(tile)
    cosine = index.metric == "cosine"
    lengths = [_norm(row) for row in tile] if cosine else None
    for i, query in enumerate(queries):
        excluded = blocked.interval(i, lower, upper)
        cursor = 0
        for j, vector in enumerate(tile):
            row = lower + j
            if row == index.padding:
                continue
            if cursor < len(excluded) and row == excluded[cursor]:
                cursor += 1
                continue
            scale = norms[i] * lengths[j] if cosine else 1.0
            score = _metric(index.metric, query, vector, scale)
            _offer(heaps[i], cap, row, score)


def _pack(heaps, cap):
    result = np.empty((len(heaps), cap), dtype=PAIR)
    result["row"].fill(-1)
    result["score"].fill(-math.inf)
    for i, queue in enumerate(heaps):
        for j, (score, negative) in enumerate(sorted(queue, reverse=True)):
            result[i, j] = (-negative, score)
    return result


def capture(index, tx, source, versions):
    table = index.table
    if instance(source, Shard, "table shard").local != table.local(tx.rank):
        raise ValueError("retrieval source has the wrong owner or layout")
    return source.capture(versions=versions, limits=tx.budget.image)


def _tiles(first, end, height):
    for lower in range(first, end, height):
        yield lower, min(height, end - lower)


def visit(index, tx, image, windows, consume, *, compact=False):
    """Read a coherent snapshot in logical row order, one owner tile at a time.

    Direct storage uses the table scalar, including BF16 as uint16
    and exact FP8 code bytes interpreted with their original format.
    """
    table = index.table
    first, end = table.interval(tx.rank)
    spec = image.schema[table.name]
    scalar = scalar_dtype(table.scalar)
    with image.native() as data:
        cursor = first
        for lower, height in windows:
            upper = lower + height
            if lower != cursor or not lower < upper <= end:
                raise ValueError("invalid table tile sequence")
            block = spec[slice(lower - first, upper - first)]
            raw = frozen_array(data, table.name, block, True, tx.budget.tensor)
            tile = raw.view(scalar)
            if not compact:
                tile = decode(tile, library=tx.group.session._api.path)
            consume(lower, tile)
            del raw, tile
            cursor = upper
        if cursor != end:
            raise ValueError("incomplete table tile sequence")


class Reference:
    """Independent owner heaps with binary64 math.fsum scoring."""

    def __init__(self, index, queries, blocked, cap):
        self.index = index
        self.queries = queries
        self.blocked = blocked
        self.cap = cap
        self.heaps = [[] for _ in queries]
        self.norms = [_norm(q) for q in queries] if cap and index.metric == "cosine" else None

    def push(self, first, tile):
        _score(self.index, self.queries, self.norms, self.blocked, first, tile, self.heaps, self.cap)

    def finish(self):
        return _pack(self.heaps, self.cap)


def scan(index, tx, exchange, source, queries, blocked, versions):
    """Take one coherent snapshot and walk each logical owner tile exactly once."""
    with capture(index, tx, source, versions) as image:
        reference = Reference(index, queries, blocked, exchange.cap)
        if exchange.sent:
            first, end = index.table.interval(tx.rank)
            visit(index, tx, image, _tiles(first, end, index.block_rows), reference.push)
    return reference.finish()


def _merge_owner(index, heap, part, first, end, denied):
    """Refuse malformed candidates, including omitted available results or extra sentinels."""
    padding = index.padding
    capacity = end - first - int(padding is not None and first <= padding < end)
    expected = min(len(part), capacity - len(denied))
    previous = None
    seen = set()
    for position, candidate in enumerate(part):
        row = int(candidate["row"])
        score = float(candidate["score"])
        if position >= expected:
            if row != -1 or score != -math.inf:
                raise ValueError("invalid retrieval padding")
            continue
        if not first <= row < end or row == padding or row in seen:
            raise ValueError("invalid or duplicate owner candidate")
        if not math.isfinite(score) or index.metric == "l2" and score > 0:
            raise ValueError("invalid retrieval score")
        if index.metric == "cosine" and abs(score) > 1:
            raise ValueError("cosine score is outside [-1, 1]")
        if previous is not None and (score, -row) >= previous:
            raise ValueError("owner candidates are not in score and ID order")
        at = int(np.searchsorted(denied, row))
        if at < len(denied) and denied[at] == row:
            raise ValueError("excluded row in retrieval reply")
        previous = (score, -row)
        seen.add(row)
        _offer(heap, index.k, row, score)


def merge(index, exchange, packed, blocked):
    """Merge only the top-k from each disjoint owner. Return a dense, padded local batch."""
    heaps = [[] for _ in range(exchange.local)]
    start = 0
    for owner, capacity in enumerate(exchange.caps):
        first, end = index.table.interval(owner)
        for i, heap in enumerate(heaps):
            part = packed[start:start + capacity]
            excluded = blocked.interval(exchange.first + i, first, end)
            _merge_owner(index, heap, part, first, end, excluded)
            start += capacity
    if start != packed.size:
        raise ValueError("extra retrieval records")
    entries = _pack(heaps, index.k)
    counts = np.asarray([len(heap) for heap in heaps], dtype=np.intp)
    return entries["row"].copy(), entries["score"].copy(), counts
