# SPDX-License-Identifier: Apache-2.0
"""Ragged model input and explicit logit row selection for serving."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from .cache import Append
from .errors import InvalidModel, ResourceLimit, check, integer, readonly, state
from .geometry import Geometry
from .speculative import Offer


@dataclass(frozen=True, slots=True)
class Work:
    """One contiguous extension, always within a single logical sequence."""

    name: str
    ids: tuple[int, ...]
    prefill: bool
    predict: bool
    proposals: tuple[Offer, ...] = ()

    @property
    def rows(self):
        return 0 if not self.predict else 1 + len(self.proposals)

    def validate(self):
        state(bool(self.ids), "empty model input")
        state(self.prefill or self.predict, "decoding without prediction")
        state(not self.proposals or self.predict and not self.prefill, "draft in a prompt chunk")
        if not self.prefill:
            state(self.rows == len(self.ids), "decode length must include the uncached token")
            state(tuple(item.token for item in self.proposals) == self.ids[1:],
                  "draft does not match input suffix")


@dataclass(frozen=True, slots=True)
class Span:
    work: Work
    position: int
    offset: int
    logits: int

    @property
    def start(self):
        return self.offset

    @property
    def stop(self):
        return self.offset + len(self.work.ids)

    @property
    def positions(self):
        return range(self.position, self.position + len(self.work.ids))

    @property
    def token_slice(self):
        return slice(self.start, self.stop)

    @property
    def row_slice(self):
        return slice(self.logits, self.logits + self.work.rows)

    @property
    def row_ids(self):
        return range(self.stop - self.work.rows, self.stop)


class Batch:
    """Packed IDs, absolute rotary positions, sequence offsets and KV transaction."""

    def __init__(self, transaction, work):
        check(isinstance(transaction, Append) and transaction.open, "expected a live append")
        state(transaction.names == tuple(item.name for item in work), "batch ordering mismatch")
        self.kv = transaction
        self.geometry = transaction.geometry
        self._spans = {}
        positions = []
        ids = []
        offsets = [0]
        rows = []
        for item in work:
            item.validate()
            state(transaction.ids(item.name) == item.ids, "input and page table disagree")
            pos, _ = transaction.interval(item.name)
            span = Span(item, pos, len(ids), len(rows))
            self._spans[item.name] = span
            rows.extend(span.row_ids)
            positions.extend(span.positions)
            ids.extend(item.ids)
            offsets.append(span.stop)
        self.token_ids = readonly(np.asarray(ids, dtype=np.int64))
        self.positions = readonly(np.asarray(positions, dtype=np.int64))
        self.offsets = readonly(np.asarray(offsets, dtype=np.int64))
        self.logit_ids = readonly(np.asarray(rows, dtype=np.int64))

    @property
    def spans(self):
        return tuple(self._spans.values())

    def span(self, name):
        return self._spans[name]

    @property
    def count(self):
        return len(self.token_ids)

    @property
    def rows(self):
        return len(self.logit_ids)

    @property
    def sequences(self):
        return len(self._spans)

    def select(self, hidden):
        check(isinstance(hidden, np.ndarray) and hidden.ndim == 2 and hidden.shape[0] == self.count,
              "expected packed hidden states", InvalidModel)
        return hidden[self.logit_ids]

    def split(self, logits, vocab):
        check(isinstance(logits, np.ndarray) and logits.shape == (self.rows, vocab)
              and logits.dtype.kind == "f" and logits.dtype.itemsize in (2, 4, 8),
              f"model must return floating logits of shape {(self.rows, vocab)}", InvalidModel)
        state(not self.kv.pending(), "model did not complete all KV writes")
        return {span.work.name: logits[span.row_slice] for span in self.spans}

    def ensure_budget(self, vocab, limit):
        bytes_needed = self.rows * integer(vocab, "vocabulary", 1) * 8
        check(bytes_needed <= integer(limit, "logit budget", 1),
              "packed output exceeds logit budget", ResourceLimit)
        return bytes_needed


class Predictor(Protocol):
    """A causal model that writes every KV layer and returns selected logits."""

    vocab: int
    context: int
    geometry: Geometry

    def forward(self, batch: Batch) -> np.ndarray:
        ...
