# SPDX-License-Identifier: Apache-2.0
"""Bounded causal scoring, sliding-context perplexity and shared-prefix reranking."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from .batch import Batch, Work
from .cache import Cache, check_capacity
from .distribution import Alternative, Distribution
from .errors import ResourceLimit, check, integer, number, state, tokens


@dataclass(frozen=True, slots=True)
class TokenScore:
    position: int
    token: int
    context_start: int
    logprob: float
    rank: int
    alternatives: tuple[Alternative, ...]

    @property
    def correct(self):
        return self.rank == 1

    @property
    def context(self):
        return self.position - self.context_start


def measure(logits, token, position, *, start=0, top=0):
    """One-based rank with the same lower-ID tie rule as greedy decoding."""
    law = Distribution.from_scores(logits)
    score = law.logprob(token)
    value = logits[token]
    rank = 1 + int(np.count_nonzero(logits > value)) + int(np.count_nonzero(logits[:token] == value))
    return TokenScore(position, token, start, score, rank, law.top(top))


@dataclass(frozen=True, slots=True)
class Summary:
    count: int
    total_logprob: float
    top1: int
    reciprocal_rank: float

    @property
    def cross_entropy(self):
        return -self.total_logprob / self.count if self.count else None

    @property
    def perplexity(self):
        if not self.count:
            return None
        try:
            return math.exp(self.cross_entropy)
        except OverflowError:
            return math.inf

    @property
    def accuracy(self):
        return self.top1 / self.count if self.count else None

    @property
    def mrr(self):
        return self.reciprocal_rank / self.count if self.count else None

    def as_record(self):
        return {"tokens": self.count, "logprob": self.total_logprob,
                "cross_entropy": self.cross_entropy, "perplexity": self.perplexity,
                "top1_accuracy": self.accuracy, "mean_reciprocal_rank": self.mrr}


class Accumulator:
    """Kahan accumulation of token log probabilities without storing the corpus."""

    def __init__(self):
        self.count = self.top1 = 0
        self.logprob = self.carry = self.reciprocal_rank = 0.0

    def _add(self, value):
        if value == -math.inf or self.logprob == -math.inf:
            self.logprob = -math.inf
            self.carry = 0.0
            return
        adjusted = value - self.carry
        total = self.logprob + adjusted
        self.carry = total - self.logprob - adjusted
        self.logprob = total

    def observe(self, score):
        self._add(score.logprob)
        self.count += 1
        self.top1 += int(score.correct)
        self.reciprocal_rank += 1 / score.rank

    def extend(self, scores):
        for score in scores:
            self.observe(score)
        return self

    def merge(self, summary):
        self._add(summary.total_logprob)
        self.count += summary.count
        self.top1 += summary.top1
        self.reciprocal_rank += summary.reciprocal_rank

    def summary(self):
        return Summary(self.count, self.logprob, self.top1, self.reciprocal_rank)


def windows(length, window, prefix=1, stride=None):
    """Yield (context start, first target, exclusive target end) in token coordinates."""
    length = integer(length, "sequence length", 1)
    window = integer(window, "scoring context", 1)
    prefix = integer(prefix, "unscored prefix", 1, length)
    if stride is None:
        stride = max(1, window // 2)
    stride = integer(stride, "scoring stride", 1, window)
    target = prefix
    while target < length:
        if target <= window:
            end = min(length, window + 1)
        else:
            end = min(length, target + stride)
        start = max(0, end - 1 - window)
        state(start < target, "empty context for scoring target")
        yield start, target, end
        target = end


def score_tokens(model, token_ids, *, prefix=1, stride=None, chunk=128, top=0,
                 token_limit=1 << 24, byte_limit=1 << 30):
    """Yield the conditional likelihood of every target after the prefix.

    The first window scores as many targets as fit. Later windows move by
    stride positions and rescore just enough history to fill context. A
    stride of one gives every late target the maximum available context.
    Each window uses positions starting at zero.
    """
    seq = tokens(token_ids, model.vocab, limit=integer(token_limit, "token limit", 1))
    top = integer(top, "top logprobs", 0, 256)
    for start, target, end in windows(len(seq), model.context, prefix, stride):
        for tile in model.chunks(seq[start:end - 1], chunk=chunk, byte_limit=byte_limit):
            for offset, row in enumerate(tile.logits):
                i = start + tile.start + offset + 1
                if i >= target:
                    yield measure(row, seq[i], i, start=start, top=top)


def perplexity(model, documents, *, bos=None, **kwargs):
    """Micro-average across documents. No KV pages cross document boundaries."""
    if bos is not None:
        bos = integer(bos, "begin token", 0, model.vocab - 1)
    total = Accumulator()
    for document in documents:
        if bos is not None:
            from itertools import chain
            document = chain((bos,), document)
        total.extend(score_tokens(model, document, **kwargs))
    return total.summary()


@dataclass(frozen=True, slots=True)
class Candidate:
    index: int
    ids: tuple[int, ...]
    score: float
    summary: Summary


@dataclass(frozen=True, slots=True)
class Ranking:
    items: tuple[Candidate, ...]
    prefix: int
    forwarded: int
    copied_pages: int
    peak_pages: int

    @property
    def best(self):
        return self.items[0]


def _forward(model, cache, name, seq, *, chunk, all_rows):
    for start in range(0, len(seq), chunk):
        part = seq[start:start + chunk]
        last = start + chunk >= len(seq)
        with cache.begin({name: part}) as tx:
            batch = Batch(tx, (Work(name, part, True, last),))
            value = model.forward(batch, all_rows=all_rows)
        if all_rows or last:
            yield value


def rank(model, prompt, continuations, *, length_penalty=0., chunk=128,
         byte_limit=1 << 30, max_candidates=1024, token_limit=1 << 20):
    """Score alternatives using a common prefill and a single live fork.

    The first token of each candidate is predicted by the final prompt row.
    The prompt is never included in the length-normalized score.
    """
    prefix = tokens(prompt, model.vocab, limit=model.context)
    limit = integer(max_candidates, "candidate limit", 1)
    budget = integer(token_limit, "candidate token budget", 1)
    penalty = number(length_penalty, "length penalty", 0, 8)
    block = min(integer(chunk, "chunk", 1), model.options.max_batch_tokens)
    block = min(block, model.weights.storage.output_bytes // (4 * model.vocab))
    check(block >= 1, "scoring output budget too small", ResourceLimit)
    options = []
    for values in continuations:
        check(len(options) < limit, "too many candidates", ResourceLimit)
        suffix = tokens(values, model.vocab, limit=model.context + 1 - len(prefix))
        budget -= len(suffix)
        check(budget >= 0, "candidate token budget exceeded", ResourceLimit)
        options.append(suffix)
    check(options, "no continuations to score")
    geo = model.geometry
    tail = max(len(x) for x in options) - 1
    pages = geo.pages_for(len(prefix) + tail)
    if tail and len(prefix) % geo.page_size:
        pages += 1
    check_capacity(model, pages)
    ranked = []
    processed = len(prefix)
    with Cache(geo, pages, vocab=model.vocab, context=model.context, byte_limit=byte_limit) as cache:
        cache.create("root")
        last, = _forward(model, cache, "root", prefix, chunk=block, all_rows=False)
        for index, option in enumerate(options):
            acc = Accumulator()
            acc.observe(measure(last[0], option[0], len(prefix)))
            if len(option) > 1:
                cache.fork("root", "choice")
                try:
                    for chunk_logits in _forward(model, cache, "choice", option[:-1],
                                                 chunk=block, all_rows=True):
                        for row in chunk_logits:
                            position = acc.count
                            acc.observe(measure(row, option[position], len(prefix) + position))
                    processed += len(option) - 1
                finally:
                    cache.release("choice")
            state(acc.count == len(option), "candidate token accounting mismatch")
            summary = acc.summary()
            score = summary.total_logprob / len(option) ** penalty
            ranked.append(Candidate(index, option, score, summary))
        stats = cache.pool.stats()
    ranked.sort(key=lambda item: (-item.score, item.index))
    return Ranking(tuple(ranked), len(prefix), processed, stats.copied_pages, stats.high_water)
