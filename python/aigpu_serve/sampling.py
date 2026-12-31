# SPDX-License-Identifier: Apache-2.0
"""Request-local logits processing, sampling and streaming termination."""

from __future__ import annotations

from dataclasses import dataclass, field
from copy import copy, deepcopy

import numpy as np

from .decoding import History, Patterns, StreamStop, TokenGraph
from .distribution import Alternative, Distribution, Filters, checked_logits
from .errors import (InvalidRequest, NumericalError, check, integer, number, state, tokens)


def _bounded_patterns(values, label):
    check(isinstance(values, (list, tuple)), f"{label} must contain token sequences")
    result = []
    length = 0
    for seq in values:
        item = tokens(seq, 1 << 31, limit=512, name=label)
        length += len(item)
        check(length <= 8192, f"{label} too long")
        result.append(item)
    return tuple(result)


def _biases(values):
    values = values.items() if isinstance(values, dict) else values
    result = {}
    try:
        for key, value in values:
            key = integer(key, "bias token", 0, (1 << 31) - 1)
            check(key not in result, "duplicate logit bias")
            check(len(result) < 8192, "too many biased tokens")
            result[key] = number(value, "logit bias", -100, 100)
    except InvalidRequest:
        raise
    except (TypeError, ValueError) as exc:
        raise InvalidRequest("expected token-to-logit bias pairs") from exc
    return tuple(sorted(result.items()))


@dataclass(frozen=True, slots=True)
class Sampling:
    max_tokens: int = 16
    min_tokens: int = 0
    seed: int = 0
    filters: Filters = field(default_factory=Filters)
    repetition_penalty: float = 1.0
    presence_penalty: float = 0.0
    frequency_penalty: float = 0.0
    no_repeat_ngram: int = 0
    bias: tuple[tuple[int, float], ...] = ()
    eos: tuple[int, ...] = ()
    stop: tuple[tuple[int, ...], ...] = ()
    forbidden: tuple[tuple[int, ...], ...] = ()
    allowed: tuple[int, ...] | None = None
    top_logprobs: int = 0
    blocked: tuple[int, ...] = ()

    def __post_init__(self):
        maximum = integer(self.max_tokens, "max tokens", 1, 1 << 24)
        object.__setattr__(self, "max_tokens", maximum)
        object.__setattr__(self, "min_tokens", integer(self.min_tokens, "min tokens", 0, maximum))
        object.__setattr__(self, "seed", integer(self.seed, "seed", 0, (1 << 64) - 1))
        check(isinstance(self.filters, Filters), "expected sampling filters")
        repetition = number(self.repetition_penalty, "repetition penalty", .01, 100)
        object.__setattr__(self, "repetition_penalty", repetition)
        for name in ("presence_penalty", "frequency_penalty"):
            object.__setattr__(self, name, number(getattr(self, name), name, -2, 2))
        object.__setattr__(self, "no_repeat_ngram", integer(self.no_repeat_ngram, "ngram", 0, 128))
        object.__setattr__(self, "bias", _biases(self.bias))
        eos = tokens(self.eos, 1 << 31, limit=256, empty=True, name="EOS")
        object.__setattr__(self, "eos", tuple(sorted(set(eos))))
        for attr in ("stop", "forbidden"):
            object.__setattr__(self, attr, _bounded_patterns(getattr(self, attr), attr))
        if self.allowed is not None:
            ids = tokens(self.allowed, 1 << 31, limit=1 << 20, name="allowed tokens")
            object.__setattr__(self, "allowed", tuple(sorted(set(ids))))
        object.__setattr__(self, "top_logprobs", integer(self.top_logprobs, "top logprobs", 0, 256))
        blocked = tokens(self.blocked, 1 << 31, limit=1 << 21, name="blocked tokens", empty=True)
        object.__setattr__(self, "blocked", tuple(sorted(set(blocked))))

    def validate(self, vocab):
        vocab = integer(vocab, "vocabulary size", 1, 1 << 31)
        for group in (self.eos, self.allowed or (), self.blocked, *(self.stop + self.forbidden)):
            check(all(token < vocab for token in group), "sampling token outside vocabulary")
        check(all(token < vocab for token, _ in self.bias), "biased token outside vocabulary")
        return self

    @property
    def greedy(self):
        return self.filters.greedy


@dataclass(frozen=True, slots=True)
class Choice:
    token: int
    logprob: float
    alternatives: tuple[Alternative, ...] = ()

    def as_record(self):
        return {"token": self.token, "logprob": self.logprob,
                "top_logprobs": [item.as_record() for item in self.alternatives]}


@dataclass(frozen=True, slots=True)
class Step:
    selected: Choice
    emitted: tuple[Choice, ...]
    finish: str | None
    stop_tokens: tuple[int, ...] | None
    generated: int

    @property
    def tokens(self):
        return tuple(item.token for item in self.emitted)


class Processor:
    """Logit transformation with reversible penalties and grammar state."""

    def __init__(self, prompt, vocab, options, *, graph=None, limit=1 << 24):
        check(isinstance(options, Sampling), "expected sampling options")
        self.options = options.validate(vocab)
        self.vocab = integer(vocab, "vocabulary size", 1, 1 << 31)
        forbidden = Patterns(options.forbidden, vocab)
        self.history = History(prompt, vocab, ngram=options.no_repeat_ngram,
                               forbidden=forbidden, limit=limit)
        check(len(self.history) + options.max_tokens <= self.history.limit, "sampling length exceeds limit")
        check(graph is None or isinstance(graph, TokenGraph) and graph.vocab == vocab,
              "token graph vocabulary mismatch")
        if graph is not None:
            graph.validate_sampling(options)
        self.graph = graph
        self.nodes = [] if graph is None else [graph.start]
        self.allowed = None if options.allowed is None else frozenset(options.allowed)
        self.bias_tokens = np.array([k for k, _ in options.bias], dtype=np.int64)
        self.bias = np.array([v for _, v in options.bias], dtype=np.float64)

    @property
    def generated(self):
        return self.history.generated

    def admissible(self):
        allowed = self.allowed
        if self.graph is not None:
            choices = self.graph.allowed_at(self.nodes[-1], self.options, self.generated)
            allowed = set(choices) if allowed is None else allowed.intersection(choices)
        excluded = self.history.excluded()
        excluded.update(self.options.blocked)
        if self.generated < self.options.min_tokens:
            excluded.update(self.options.eos)
        return allowed, excluded

    def _constraints(self, scores):
        allowed, excluded = self.admissible()
        if allowed is not None:
            keep = np.fromiter(allowed, dtype=np.int64)
            constrained = np.full_like(scores, -np.inf)
            constrained[keep] = scores[keep]
            scores = constrained
        if excluded:
            scores[np.fromiter(excluded, dtype=np.int64)] = -np.inf
        return scores

    def _penalties(self, scores):
        opts = self.options
        history = self.history
        if opts.repetition_penalty != 1 and history.all_counts:
            ids = np.fromiter(history.all_counts, dtype=np.int64)
            raw = scores[ids]
            factor = opts.repetition_penalty
            scores[ids] = np.where(raw > 0, raw / factor, raw * factor)
        if (opts.presence_penalty or opts.frequency_penalty) and history.output_counts:
            ids = np.fromiter(history.output_counts, dtype=np.int64)
            counts = np.fromiter(history.output_counts.values(), dtype=np.float64)
            scores[ids] -= opts.presence_penalty + opts.frequency_penalty * counts

    def process(self, logits):
        state(self.generated < self.options.max_tokens, "token budget exhausted")
        scores = checked_logits(logits, self.vocab)
        with np.errstate(over="ignore", invalid="ignore"):
            scores[self.bias_tokens] += self.bias
            self._penalties(scores)
        check(not np.any(np.isfinite(logits) & ~np.isfinite(scores)),
              "penalty produced nonfinite logits", NumericalError)
        return self._constraints(scores)

    def distribution(self, logits):
        return self.options.filters.apply(self.process(logits))

    def push(self, token):
        state(self.generated < self.options.max_tokens, "token budget exhausted")
        token = integer(token, "sampled token", 0, self.vocab - 1)
        allowed, excluded = self.admissible()
        check(token not in excluded and (allowed is None or token in allowed),
              f"token {token} violates decoding constraints")
        if self.graph is not None:
            node = self.nodes[-1]
            if token not in self.options.eos:
                node = self.graph.advance(node, token)
            self.nodes.append(node)
        self.history.push(token)

    def truncate(self, count):
        self.history.truncate(count)
        if self.graph is not None:
            del self.nodes[count + 1:]

    def clone(self):
        # External draft providers may customize constraints and penalties.
        # Their graph edges, token histories, pattern states and bias arrays
        # must be private, including the caches nested in pattern matchers.
        return deepcopy(self)

    def _branch(self):
        # Search siblings stay on one owner thread. Their grammar and
        # penalty tables are read-only and the matcher cache is shared.
        other = copy(self)
        other.history = self.history.clone()
        other.nodes = self.nodes.copy()
        return other


@dataclass(slots=True)
class Bookmark:
    owner: object
    count: int
    rng_state: dict
    stop: StreamStop
    emitted: int
    finish: str | None
    match: tuple[int, ...] | None
    tail: Choice | None


class Sampler:
    """Own one RNG per request. Batch formation never advances another RNG."""

    def __init__(self, prompt, vocab, options=None, *, graph=None, limit=1 << 24):
        self.options = Sampling() if options is None else options
        self.processor = Processor(prompt, vocab, self.options, graph=graph, limit=limit)
        self.stop = StreamStop(Patterns(self.options.stop, vocab))
        self.rng = np.random.Generator(np.random.PCG64(self.options.seed))
        self.choices = []
        self.emitted = 0
        self.finish = None
        self.match = None
        self._identity = object()

    @property
    def done(self):
        return self.finish is not None

    @property
    def generated(self):
        return len(self.choices)

    @property
    def remaining(self):
        return self.options.max_tokens - self.generated

    @property
    def visible(self):
        return tuple(item.token for item in self.choices[:self.emitted])

    @property
    def ids(self):
        return tuple(item.token for item in self.choices)

    def bookmark(self):
        return Bookmark(self._identity, self.generated, deepcopy(self.rng.bit_generator.state),
                        self.stop.clone(), self.emitted, self.finish, self.match,
                        self.choices[-1] if self.choices else None)

    def restore(self, marker):
        state(isinstance(marker, Bookmark) and marker.owner is self._identity, "foreign sampler bookmark")
        state(0 <= marker.count <= self.generated and
              (marker.count == 0 or self.choices[marker.count - 1] is marker.tail),
              "sampler history diverged")
        self.processor.truncate(marker.count)
        del self.choices[marker.count:]
        self.rng.bit_generator.state = deepcopy(marker.rng_state)
        self.stop = marker.stop.clone()
        self.emitted = marker.emitted
        self.finish = marker.finish
        self.match = marker.match
        self.audit()

    def clone(self, *, seed=None):
        return self._copy(seed, branch=False)

    def _copy(self, seed, *, branch):
        other = object.__new__(Sampler)
        other.options = self.options
        other.processor = self.processor._branch() if branch else self.processor.clone()
        other.stop = self.stop.clone() if branch else deepcopy(self.stop)
        other.rng = deepcopy(self.rng) if seed is None else np.random.Generator(
            np.random.PCG64(integer(seed, "seed", 0, (1 << 64) - 1)))
        other.choices = self.choices.copy()
        other.emitted = self.emitted
        other.finish = self.finish
        other.match = self.match
        other._identity = object()
        return other

    def audit(self):
        state(self.generated == self.processor.generated, "processor history mismatch")
        withheld = len(self.match) if self.match else len(self.stop.buffer)
        state(self.emitted + withheld == self.generated, "stream token ledger mismatch")
        state(self.done == self.stop.closed, "stop processor status mismatch")

    def distribution(self, logits):
        state(not self.done, "request has terminated")
        return self.processor.distribution(logits)

    def select(self, token, distribution):
        """Commit a sampled or externally verified token under the target law."""
        state(not self.done, "request has terminated")
        check(isinstance(distribution, Distribution) and distribution.vocab == self.processor.vocab,
              "invalid sampling distribution")
        token = integer(token, "selection", 0, distribution.vocab - 1)
        check(distribution.probability(token) > 0, "zero probability selection")
        choice = Choice(token, distribution.logprob(token), distribution.top(self.options.top_logprobs))
        return self._commit(choice)

    def _commit(self, choice):
        """Advance a verified sampled token or a finite, ranked search edge."""
        state(not self.done, "request has terminated")
        token = choice.token
        self.processor.push(token)
        self.choices.append(choice)
        previous = self.emitted
        if token in self.options.eos:
            self.stop.finish()
            self.emitted = self.generated - 1
            self.match = (token,)
            self.finish = "stop"
        else:
            # Only seek a stop wholly inside the suffix beyond min_tokens.
            if self.generated <= self.options.min_tokens:
                self.emitted += 1
            else:
                out = self.stop.push(token)
                self.emitted += len(out)
                if self.stop.match:
                    self.finish = "stop"
                    self.match = self.stop.match
            if not self.done and self.remaining == 0:
                self.stop.finish()
                self.emitted = self.generated
                self.finish = "length"
        self.audit()
        return Step(choice, tuple(self.choices[previous:self.emitted]), self.finish,
                    self.match, self.generated)

    def next(self, logits):
        law = self.distribution(logits)
        return self.select(law.draw(self.rng), law)
