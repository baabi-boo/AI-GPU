# SPDX-License-Identifier: Apache-2.0
"""Predict on fresh per-rank histories with per-query catalog suppression."""

from __future__ import annotations

from dataclasses import dataclass
import struct

import numpy as np

from .. import embedding, retrieval
from .._util import instance, integer
from ..embedding.inputs import indices
from ..managed import Receipt
from ..retrieval.request import Batch, _exclusions
from .attribution import Attributions, attribute
from .dataset import Contexts
from .settings import Resources


@dataclass(frozen=True, slots=True, eq=False)
class Recommendations:
    """Local answers for one optimizer history, with measured source and owner work."""

    updates: int
    identity: bytes
    contexts: Contexts
    matches: retrieval.Matches
    encoding: embedding.Work
    search: retrieval.Work
    receipt: Receipt
    attributions: Attributions | None

    def explain(self, query, position):
        if self.attributions is None:
            raise ValueError("recommendations were requested without attributions")
        return self.attributions.explain(query, position)


def _contexts(trainer, ids, offsets, resources, budget):
    items = indices(ids, "session items", trainer.table.rows - 1)
    if items.ndim != 1 or items.size > 1 << 26:
        raise ValueError("expected a bounded vector of session items")
    offsets = indices(offsets, "session offsets", items.size)
    if offsets.ndim != 1 or offsets.size < 1:
        raise ValueError("expected session offsets with a terminal sentinel")
    count = offsets.size - 1
    integer(count, "query count", min(resources.search.queries, resources.routing.bags))
    fixed = 96 * (count + 1)
    budget.admit(fixed)
    if offsets[0] or offsets[-1] != items.size:
        raise ValueError("session offsets must cover all item IDs")
    bounds = offsets.astype(np.intp)
    if np.any(np.diff(bounds) < trainer.sessions.minimum):
        raise ValueError("histories must have at least the configured prefix length")
    padding = trainer.optimizer.layout.padding
    if padding is not None:
        # Check the complete input, even items before the window.
        # Only the copied bounds are live alongside this bool vector.
        chunk = min(65536, budget.arrays - bounds.nbytes)
        for start in range(0, len(items), chunk):
            if np.any(items[start:start + chunk] == padding):
                raise ValueError("padding is not a valid history item")
    return Contexts._build(items, bounds[:-1], bounds[1:], trainer.options.context,
                           resources.routing.tokens, fixed, budget.arrays)


def _merge(contexts, supplied):
    if supplied is None:
        return contexts.exclusions
    if not contexts.exclude_seen:
        return supplied
    # Canonicalization, including duplicates between operator
    # exclusions and seen items, happens in retrieval.Batch.
    offsets, rows = supplied
    ends = offsets.astype(np.intp) + contexts.offsets.astype(np.intp)
    combined = np.empty(int(ends[-1]), dtype="u4")
    for i, start in enumerate(ends[:-1]):
        prefix = contexts.ids[contexts.offsets[i]:contexts.offsets[i + 1]]
        after = start + len(prefix)
        combined[start:after] = prefix
        combined[after:ends[i + 1]] = rows[offsets[i]:offsets[i + 1]]
    return ends, combined


def _retrieve(tx, index, state, contexts, queries, exclude, limits):
    supplied = _exclusions(exclude, index.table.rows, contexts.size, limits)
    count = supplied[1].size if supplied is not None else 0
    if contexts.exclude_seen:
        count += contexts.ids.size
    integer(count, "suppressed items", limits.exclusions)
    scratch = (24 * (contexts.size + 1) + 4 * count
               if supplied is not None and contexts.exclude_seen else 0)
    with tx.reserve(scratch):
        combined = _merge(contexts, supplied)
        batch = Batch.prepare(index.table, index.padding, queries, combined, None, False,
                              limits, tx.budget)
        del combined
    return index._search(tx, state._weights, batch, limits, None)


def recommend(tx, trainer, state, ids, offsets, k, exclude, explain, resources):
    instance(resources, Resources, "resources")
    if type(explain) is not bool:
        raise TypeError("explain must be bool")
    index = trainer._index(k, resources)
    tx.agree(b"RDEP", struct.pack("<I?", index.k, explain))
    contexts = _contexts(trainer, ids, offsets, resources, tx.budget)
    with tx.reserve(contexts.nbytes):
        queries, tape = trainer._encode(tx, state, contexts, resources)
        with tx.reserve(tape.work.forward_bytes):
            matches, work = _retrieve(tx, index, state, contexts, queries, exclude, resources.search)
            explanations = None
            if explain:
                size = matches.ids.nbytes + matches.scores.nbytes + matches.counts.nbytes
                with tx.reserve(size):
                    explanations = attribute(tx, state, tape, contexts, matches, resources)
    tx.barrier("recommended")
    return Recommendations(state.updates, state.identity, contexts, matches, tape.work, work,
                           tx.receipt(), explanations)
