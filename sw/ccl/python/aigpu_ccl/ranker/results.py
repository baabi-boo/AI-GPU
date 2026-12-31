# SPDX-License-Identifier: Apache-2.0
"""Per-step and per-evaluation reports with exact transaction receipts."""

from __future__ import annotations

from dataclasses import dataclass, replace
import struct

import numpy as np

from .. import embedding, evaluation, retrieval, sparse
from .schedule import Window

_COUNTS = struct.Struct("<IIII")


@dataclass(frozen=True, slots=True)
class Counts:
    """Global counts for one batch, including examples with no eligible negatives."""

    targets: int
    context_items: int
    repeated_targets: int
    negatives: int
    unopposed: int

    @classmethod
    def measure(cls, trainer, tx, updates, local, answers):
        row = _COUNTS.pack(len(local.ids), int(local.repeated.sum()),
                           int(answers.counts.sum()), int(np.count_nonzero(answers.counts == 0)))
        records = tx._gather("examples", row)
        if len(records) != tx.size or records[tx.rank] != row:
            raise ValueError("inconsistent local example counts")
        items = repeats = negatives = unopposed = 0
        for rank, record in enumerate(records):
            if len(record) != _COUNTS.size:
                raise ValueError("invalid source count summary")
            count, seen, selected, alone = _COUNTS.unpack(record)
            source = trainer.schedule.window(updates, rank, tx.size).local_size
            lower = trainer.sessions.minimum * source
            upper = trainer.options.context.width * source
            if not lower <= count <= upper or seen > source or alone > source:
                raise ValueError("inconsistent history counts")
            present = source - alone
            if not present <= selected <= present * answers.k:
                raise ValueError("inconsistent candidate counts")
            items += count
            repeats += seen
            negatives += selected
            unopposed += alone
        return cls(trainer.schedule.window(updates).size, items, repeats, negatives, unopposed)

    @property
    def occurrences(self):
        """Number of rows before merging duplicates in the two optimizer tapes."""
        return self.targets + self.negatives + self.context_items


@dataclass(frozen=True, slots=True)
class Activity:
    """Rank-local routing and mining charges. Products count the full eligible scan bound."""

    context: embedding.Work
    search: retrieval.Work
    candidates: embedding.Work

    @property
    def logical_reads(self):
        """Bytes read by the two sparse lookups, excluding the dense retrieval scan."""
        return self.context.logical_reads + self.candidates.logical_reads


@dataclass(frozen=True, slots=True, eq=False)
class Step:
    """Owns a reference to the updated, or numerically vetoed, optimizer state.

    The mean loss and counts are shared. The individual losses and
    negative IDs use this source's order within the training window.
    Inputs and this result may be closed independently.
    """

    update: sparse.Step
    window: Window
    counts: Counts
    mean: float
    local: np.ndarray
    negatives: retrieval.Matches
    activity: Activity

    @property
    def state(self):
        return self.update.state

    @property
    def observation(self):
        return self.update.observation

    @property
    def receipt(self):
        return self.update.receipt

    def retain(self):
        return replace(self, update=self.update.retain())

    def __copy__(self):
        return self.retain()

    def close(self):
        self.update.close()

    def __enter__(self):
        self.update.__enter__()
        return self

    def __exit__(self, *args):
        self.close()


@dataclass(frozen=True, slots=True, eq=False)
class Validation:
    """Global ranking report and the local range of chronological holdout ordinals."""

    updates: int
    start: int
    stop: int
    encoding: embedding.Work
    result: evaluation.Result

    @property
    def receipt(self):
        return self.result.receipt

    @property
    def report(self):
        return self.result.report

    @property
    def matches(self):
        return self.result.matches
