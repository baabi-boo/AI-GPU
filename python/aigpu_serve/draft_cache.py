# SPDX-License-Identifier: Apache-2.0
"""Checkpoint-backed speculative proposals with incremental, fork-safe history reuse."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import islice

from .batch import Batch, Work
from .cache import Cache, check_capacity
from .errors import Closed, Conflict, InvalidModel, check, integer, readonly, state, tokens
from .geometry import MAX_PAGES
from .speculative import ModelDraft


@dataclass(frozen=True, slots=True)
class DraftStats:
    calls: int
    exact_hits: int
    shared_tokens: int
    active_tokens: int
    evaluated_tokens: int
    rollbacks: int
    failures: int
    allocated_pages: int


def _common(left, right):
    n = min(len(left), len(right))
    for index, item in enumerate(islice(right, n)):
        if item != left[index]:
            return index
    return n


class DraftCursor:
    """Own a private KV ledger for a single serialized draft model.

    Reconcile against the whole target history on every call. No accepted
    length hint is needed, even when the last proposal was rejected, the
    target sampled an extra token or another request ran in between.
    """

    _name = "draft"

    @staticmethod
    def check_pair(target, context, draft, draft_context):
        check(target.vocab == draft.vocab and context <= draft_context,
              "incompatible draft vocabulary or context", InvalidModel)
        check(target.bos == draft.bos and target.eos == draft.eos and target.pad == draft.pad,
              "different target and draft special IDs", InvalidModel)

    @staticmethod
    def pages_for(geometry, context, prefix_pages):
        extra = integer(prefix_pages, "extra draft prefix pages", 0, MAX_PAGES)
        # A full published tail can become partial after rejection. The
        # next append may copy that page without evicting the old branch.
        return geometry.pages_for(context) + extra + int(extra > 0)

    def __init__(self, model, *, context=None, prefix_pages=0, chunk=128, byte_limit=1 << 30):
        self.model = model
        self.context = model.context if context is None else integer(context, "draft context", 1, model.context)
        self.chunk = min(integer(chunk, "draft chunk", 1), model.options.max_batch_tokens)
        pages = self.pages_for(model.geometry, self.context, prefix_pages)
        check_capacity(model, pages)
        self.cache = Cache(model.geometry, pages, vocab=model.vocab, context=self.context,
                           prefix_pages=prefix_pages, max_sequences=1, byte_limit=byte_limit)
        self.cache.create(self._name)
        self._logits = None
        self._busy = False
        self._closed = False
        self._calls = self._same = self._shared = self._active = 0
        self._evaluated = self._rollbacks = self._failures = 0

    def _reconcile(self, seq):
        previous = self.cache.ids(self._name)
        common = _common(previous, seq)
        if common == len(previous) == len(seq) and self._logits is not None:
            self._same += 1
            return len(seq)
        self._logits = None
        reusable = min(common, len(seq) - 1)
        match = self.cache.match(seq)
        if reusable < len(previous):
            self._rollbacks += 1
        if match > reusable:
            self.cache.release(self._name)
            ready = self.cache.create(self._name, seq)
            state(ready == match, "draft prefix changed during lookup")
            self._shared += ready
            return ready
        self.cache.truncate(self._name, reusable)
        self._active += reusable
        return reusable

    def _extend(self, seq, start):
        for offset in range(start, len(seq), self.chunk):
            piece = seq[offset:offset + self.chunk]
            project = offset + len(piece) == len(seq)
            with self.cache.begin({self._name: piece}) as tx:
                batch = Batch(tx, (Work(self._name, piece, True, project),))
                result = self.model.forward(batch)
                outputs = batch.split(result, self.model.vocab)[self._name]
                last = outputs[-1].copy() if project else None
            self._evaluated += len(piece)
            self._logits = last
        self.cache.publish(self._name)

    def __call__(self, history):
        check(not self._closed, "draft cache closed", Closed)
        check(not self._busy, "reentrant draft call", Conflict)
        self._busy = True
        try:
            seq = tokens(history, self.model.vocab, limit=self.context)
            self._calls += 1
            start = self._reconcile(seq)
            if start < len(seq):
                self._extend(seq, start)
            state(self._logits is not None, "missing draft prediction")
            return readonly(self._logits.copy())
        except BaseException:
            # Any committed prefix is reusable. A failed final prediction
            # must be re-evaluated even if the next input has identical IDs.
            self._logits = None
            self._failures += 1
            raise
        finally:
            self._busy = False

    def stats(self):
        return DraftStats(self._calls, self._same, self._shared, self._active, self._evaluated,
                          self._rollbacks, self._failures, self.cache.pool.total)

    def provider(self, target, *, seed=1, byte_limit=1 << 26):
        check(target is not self.model, "target and draft must be separate decoder instances")
        self.check_pair(target.config, target.context, self.model.config, self.context)
        return ModelDraft(self, seed=seed, byte_limit=byte_limit)

    def clear(self):
        check(not self._closed, "draft cache closed", Closed)
        check(not self._busy, "cannot clear a running draft", Conflict)
        self.cache.truncate(self._name, 0)
        self.cache.forget()
        self._logits = None

    def close(self):
        if not self._closed:
            check(not self._busy, "cannot close a running draft", Conflict)
            self.cache.close()
            self._logits = None
            self._closed = True

    def __enter__(self):
        check(not self._closed, "draft cache closed", Closed)
        return self

    def __exit__(self, *exc):
        self.close()
