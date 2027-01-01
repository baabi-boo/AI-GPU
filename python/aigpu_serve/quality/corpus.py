# SPDX-License-Identifier: Apache-2.0
"""Bounded corpus comparison at identical target positions and context boundaries."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from itertools import zip_longest

from ..errors import InvalidRequest, ResourceLimit, check, integer, state, tokens
from ..model import Decoder
from ..scoring import windows
from .metrics import Comparison, Totals, difference


@dataclass(frozen=True, slots=True)
class CompareOptions:
    """Limits across one comparison. Each decoder has its own KV byte budget."""

    top: int = 1
    examples: int = 0
    chunk: int = 32
    context: int | None = None
    stride: int | None = None
    cache_bytes: int = 1 << 28
    row_bytes: int = 1 << 27
    tokens: int = 1 << 24
    documents: int = 100000
    forwarded: int = 1 << 26

    def __post_init__(self):
        for name, low, high in (
                ("top", 1, 256), ("examples", 0, 65536), ("chunk", 1, 1 << 20),
                ("cache_bytes", 1, 1 << 50), ("row_bytes", 1, 1 << 40),
                ("tokens", 1, 1 << 32), ("documents", 1, 1 << 31), ("forwarded", 1, 1 << 48)):
            object.__setattr__(self, name, integer(getattr(self, name), name, low, high))
        if self.context is not None:
            object.__setattr__(self, "context", integer(self.context, "comparison context", 1, 1 << 30))
        if self.stride is not None:
            object.__setattr__(self, "stride", integer(self.stride, "comparison stride", 1, 1 << 30))


@dataclass(frozen=True, slots=True)
class Document:
    """The first prefix tokens supply context and do not count as targets."""

    ids: object
    prefix: int = 1

    def __post_init__(self):
        object.__setattr__(self, "prefix", integer(self.prefix, "comparison prefix", 1))


@dataclass(frozen=True, slots=True)
class Plan:
    context: int
    stride: int
    chunk: int
    vocab: int
    metric_bytes: int

    def describe(self):
        return {"context": self.context, "stride": self.stride, "chunk": self.chunk,
                "vocab": self.vocab, "metric_bytes": self.metric_bytes,
                "paired_tile_bytes": self.chunk * self.vocab * 8,
                "row_bytes": self.metric_bytes + self.chunk * self.vocab * 16}


def plan(reference, candidate, options=CompareOptions()):
    """Pick a common host logit tile and check the basic token contract."""
    check(isinstance(options, CompareOptions), "invalid comparison options")
    models = reference, candidate
    check(all(isinstance(model, Decoder) and not model.weights.closed for model in models),
          "comparison requires two open decoders")
    vocab = reference.vocab
    check(candidate.vocab == vocab, "different vocabulary sizes")
    for name in ("bos", "eos", "pad"):
        check(getattr(reference.config, name) == getattr(candidate.config, name),
              f"different {name} token configuration")
    check(options.top <= vocab, "top-k comparison exceeds vocabulary")
    maximum = min(model.context for model in models)
    context = maximum if options.context is None else options.context
    check(context <= maximum, "requested comparison context exceeds smaller decoder context")
    stride = options.stride if options.stride is not None else max(1, context // 2)
    check(stride <= context, "stride exceeds comparison context")
    # Reserve space for the per-row FP64 distributions, centered logits,
    # divergence terms and top-k selection arrays. During iterator advance
    # the caller may still hold the previous pair of FP32 logit tiles.
    metric_bytes = 24 * 8 * vocab
    row = 4 * vocab
    chunk = min(options.chunk, context, (options.row_bytes - metric_bytes) // (4 * row))
    for model in models:
        chunk = min(chunk, model.options.max_batch_tokens, model.weights.storage.output_bytes // row)
    check(chunk >= 1, "one paired logit row exceeds comparison budget", ResourceLimit)
    return Plan(context, stride, chunk, vocab, metric_bytes)


@dataclass(frozen=True, slots=True)
class Report:
    layout: Plan
    documents: int
    input_tokens: int
    windows: int
    forwarded: int
    summary: Comparison

    def describe(self):
        return {"layout": self.layout.describe(), "documents": self.documents, "input_tokens": self.input_tokens,
                "windows": self.windows, "forwarded_per_decoder": self.forwarded,
                "summary": self.summary.describe()}


def _paired(reference, candidate, ids, layout, options):
    def feed(model):
        return model.chunks(ids, chunk=layout.chunk, byte_limit=options.cache_bytes)

    with closing(feed(reference)) as first, closing(feed(candidate)) as second:
        cursor = 0
        for a, b in zip_longest(first, second):
            state(a is not None and b is not None, "unequal decoder stream lengths")
            state(a.start == b.start == cursor and a.stop == b.stop and a.start < a.stop <= len(ids),
                  "unequal decoder tile boundaries")
            state(a.ids == b.ids == ids[cursor:a.stop], "different decoder input IDs")
            state(a.logits.shape == b.logits.shape == (len(a.ids), layout.vocab), "different decoder tile shapes")
            yield a, b
            cursor = a.stop
        state(cursor == len(ids), "incomplete decoder output")


def _sequence(document, vocab, remaining):
    check(remaining > 0, "comparison input token limit exceeded", ResourceLimit)
    if not isinstance(document, Document):
        document = Document(document)
    # Read at most one extra element, so an oversized iterator cannot expand
    # into an unbounded list while reporting a corpus-wide budget failure.
    def limited():
        check(not isinstance(document.ids, (str, bytes, dict)), "expected a token sequence")
        try:
            iterator = iter(document.ids)
        except TypeError as exc:
            raise InvalidRequest("expected an iterable token sequence") from exc
        for index, token in enumerate(iterator):
            check(index < remaining, "comparison input token limit exceeded", ResourceLimit)
            yield token

    sequence = tokens(limited(), vocab, limit=remaining)
    check(document.prefix < len(sequence), "a comparison document must have a target after its prefix")
    return sequence, document.prefix


def compare(reference, candidate, documents, *, options=CompareOptions()):
    """Score an iterable of Document or token sequences with teacher forcing.

    No sampled output is fed into the other model. Both streams see the same
    input tokens from the same position zero at the start of each window.
    Each target contributes once even if the window contains replayed input.
    """
    layout = plan(reference, candidate, options)
    totals = Totals(top=options.top, examples=options.examples)
    count = used = work = targets = intervals = 0
    try:
        corpus = iter(documents)
    except TypeError as exc:
        raise InvalidRequest("expected an iterable of comparison documents") from exc
    for document in corpus:
        check(count < options.documents, "comparison document limit exceeded", ResourceLimit)
        seq, prefix = _sequence(document, layout.vocab, options.tokens - used)
        used += len(seq)
        targets += len(seq) - prefix
        for start, target, end in windows(len(seq), layout.context, prefix, layout.stride):
            work += end - 1 - start
            check(work <= options.forwarded, "comparison forward token limit exceeded", ResourceLimit)
            intervals += 1
            inputs = seq[start:end - 1]
            with closing(_paired(reference, candidate, inputs, layout, options)) as pairs:
                for left, right in pairs:
                    first = start + left.start + 1
                    for offset in range(max(0, target - first), len(left.ids)):
                        position = first + offset
                        item = difference(left.logits[offset], right.logits[offset], seq[position],
                                          position=position, start=start, top=options.top)
                        totals.add(count, item)
        count += 1
    check(count, "empty comparison corpus")
    result = totals.result()
    state(targets == result.count, "comparison target accounting mismatch")
    return Report(layout, count, used, intervals, work, result)
