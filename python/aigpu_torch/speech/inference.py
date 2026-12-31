# SPDX-License-Identifier: Apache-2.0
"""Incremental greedy and time-synchronous prefix search for trained recurrent transducers."""

from __future__ import annotations

from dataclasses import dataclass
import heapq
import math

import torch

from ..audio.features import FeatureBatch
from ..kernels.execution import check, integer
from .models import TransducerHead
from .text import Vocabulary, Word


@dataclass(frozen=True, slots=True)
class Emission:
    """A nonblank symbol. Several emissions can occupy the same acoustic frame."""

    token: int
    frame: int
    log_probability: float


@dataclass(frozen=True, slots=True, order=True)
class _Score:
    """A rounded log mass and its residual for comparisons and probability ratios."""

    high: float = 0.
    low: float = 0.

    def add(self, value):
        total = math.fsum((self.high, self.low, value))
        return _Score(total, math.fsum((self.high, -total, self.low, value)))

    def difference(self, other):
        return math.fsum((self.high, -other.high, self.low, -other.low))

    def descending(self):
        return -self.high, -self.low


@dataclass(frozen=True, slots=True)
class Prediction:
    """Retained transcript log mass and the best individual alignment."""

    _mass: _Score
    _path: _Score
    emissions: tuple[Emission, ...]

    @property
    def score(self):
        return self._mass.high

    @property
    def viterbi(self):
        return self._path.high

    @property
    def tokens(self):
        return tuple(item.token for item in self.emissions)

    @property
    def frames(self):
        return tuple(item.frame for item in self.emissions)

    @property
    def alignment_probability(self):
        """Fraction of retained mass from the highest-scoring alignment."""
        return math.exp(min(0., self._path.difference(self._mass)))

    def words(self, vocabulary):
        """Group emissions, permitting word boundaries within a shared frame."""
        check(isinstance(vocabulary, Vocabulary), "expected a vocabulary")
        result = []
        for word, first, stop in vocabulary._words(self.tokens):
            events = self.emissions[first:stop]
            confidence = math.exp(math.fsum(e.log_probability for e in events) / len(events))
            result.append(Word(word, first, stop, events[0].frame, events[-1].frame + 1, confidence))
        return tuple(result)

    def text(self, vocabulary):
        return " ".join(item.text for item in self.words(vocabulary))

    def intervals(self, vocabulary, clock, *, length=None):
        return tuple((word.text, *word.interval(clock, length=length)) for word in self.words(vocabulary))


@dataclass(frozen=True, slots=True, eq=False)
class _Prefix:
    result: Prediction
    vector: torch.Tensor
    state: object

    def blank(self, log_p):
        p = self.result
        return _Prefix(Prediction(p._mass.add(log_p), p._path.add(log_p), p.emissions), self.vector, self.state)

    def emit(self, token, frame, log_p, vector, state):
        p = self.result
        record = Emission(token, frame, log_p)
        return _Prefix(Prediction(p._mass.add(log_p), p._path.add(log_p), p.emissions + (record,)), vector, state)


def _merge(items, proposal):
    key = proposal.result.tokens
    prior = items.get(key)
    if prior is None:
        items[key] = proposal
        return
    a, b = prior.result, proposal.result
    winner = prior
    if b._path > a._path or (a._path == b._path and b.frames < a.frames):
        winner = proposal
    correction = math.log1p(math.exp(-abs(a._mass.difference(b._mass))))
    score = max(a._mass, b._mass).add(correction)
    merged = Prediction(score, winner.result._path, winner.result.emissions)
    items[key] = _Prefix(merged, winner.vector, winner.state)


def _pack(states):
    # States have [layers, batch, width] shape. LSTM and projected
    # LSTM use separate hidden and cell states with different widths.
    if isinstance(states[0], tuple):
        return tuple(_pack([s[i] for s in states]) for i in range(len(states[0])))
    return torch.cat(states, dim=1)


def _row(state, index):
    if isinstance(state, tuple):
        return tuple(_row(v, index) for v in state)
    return state[:, index:index + 1].clone()


def _signature(head):
    check(isinstance(head, TransducerHead), "expected a transducer head")
    check(not any(m.training for m in head.modules()), "call eval() on the transducer before recognition")
    live = []
    for value in head.parameters():
        check(not value.is_inference(), "construct model parameters outside inference mode for version checks")
        live.append((id(value), value._version, value.device, value.dtype, tuple(value.shape)))
    return (head.session, head.joiner.activation, head.joiner.spec, head.predictor.start, tuple(live))


@dataclass(frozen=True, slots=True)
class Search:
    """Bounded transducer search. A zero beam selects greedy decoding."""

    beam: int = 0
    paths: int = 1
    symbols_per_frame: int = 4
    max_symbols: int = 2048
    max_scores: int = 1 << 24
    max_prefix_slots: int = 1 << 22

    def __post_init__(self):
        integer(self.beam, "beam width", low=0, high=256)
        integer(self.paths, "requested ranks", high=max(1, self.beam))
        integer(self.symbols_per_frame, "per-frame emission bound", high=64)
        integer(self.max_symbols, "maximum symbols")
        integer(self.max_scores, "logit evaluation budget", high=(1 << 63) - 1)
        integer(self.max_prefix_slots, "prefix storage limit", high=(1 << 63) - 1)

    def start(self, head, batch):
        return Stream(self, head, batch)

    def __call__(self, head, features):
        check(isinstance(features, FeatureBatch), "expected encoder features")
        stream = self.start(head, features.batch)
        return stream.push(features)


class Stream:
    """Own the search frontier for fixed rows. Consume only accepted encoder frames."""

    @torch.no_grad()
    def __init__(self, policy, head, batch):
        check(isinstance(policy, Search), "expected transducer search settings")
        self._signature = _signature(head)
        self._policy = policy
        self._head = head
        self._batch = integer(batch, "batch size", high=head.predictor.network.max_tokens)
        width = max(1, policy.beam)
        check(width <= head.predictor.network.max_tokens, "beam exceeds prediction token budget")
        # Reserve old and candidate batch frontiers, the completed paths
        # and their merge keys at every depth, plus active/next prefixes
        # and temporary ranking keys during one row's expansion.
        rows = 2 * batch + 2 * (policy.symbols_per_frame + 1) + 6
        check(rows * width * policy.max_symbols <= policy.max_prefix_slots,
              "prefix storage exceeds configured budget")
        check(width * head.classes <= policy.max_scores, "one joint batch exceeds score budget")
        self._frames = (0,) * batch
        self._clock = None
        self._started = False
        start, state = head.predictor.begin(1)
        first = _Prefix(Prediction(_Score(), _Score(), ()), start, state)
        self._frontier = ((first,),) * batch

    @property
    def frames(self):
        return self._frames

    @property
    def clock(self):
        return self._clock

    def results(self):
        return tuple(tuple(p.result for p in row[:self._policy.paths]) for row in self._frontier)

    def best(self):
        return tuple(row[0].result for row in self._frontier)

    def _scores(self, projected, prefixes):
        predictor = torch.cat([p.vector for p in prefixes], dim=0)
        values = self._head.log_probs(projected.expand(len(prefixes), -1), predictor)
        host = values.cpu()
        check(bool(host.isfinite().all()), "nonfinite joint log probability")
        return host.tolist()

    def _advance(self, active, options, frame):
        symbols = torch.tensor([token for _, token, _, _ in options], dtype=torch.long,
                               device=active[0].vector.device)
        states = _pack([active[parent].state for _, _, parent, _ in options])
        rows, updated = self._head.predictor.step(symbols, states)
        return tuple(active[parent].emit(token, frame, log_p, rows[i:i + 1].clone(), _row(updated, i))
                     for i, (_, token, parent, log_p) in enumerate(options))

    def _greedy(self, projected, active, frame):
        p = active[0]
        blank = self._head.predictor.blank
        limit = min(self._policy.symbols_per_frame, self._policy.max_symbols - len(p.result.emissions))
        for depth in range(limit + 1):
            row = self._scores(projected, (p,))[0]
            token = max(range(len(row)), key=row.__getitem__) if depth < limit else blank
            if token == blank:
                return (p.blank(row[blank]),)
            p, = self._advance((p,), [(0., token, 0, row[token])], frame)
        raise RuntimeError("missing terminal blank")

    def _beam(self, projected, active, frame):
        completed = {}
        blank = self._head.predictor.blank
        limit = self._policy.symbols_per_frame
        for depth in range(limit + 1):
            scores = self._scores(projected, active)
            for p, row in zip(active, scores, strict=True):
                _merge(completed, p.blank(row[blank]))
            if depth == limit:
                break
            # Distinct token extensions at the same depth have unique
            # predecessor strings. Merge only on blank transitions,
            # where different numbers of emissions can meet again.
            extensions = ((p.result._mass.add(value).descending(), token, parent, value)
                          for parent, (p, row) in enumerate(zip(active, scores, strict=True))
                          if len(p.result.emissions) < self._policy.max_symbols
                          for token, value in enumerate(row) if token != blank)
            choices = heapq.nsmallest(self._policy.beam, extensions)
            if not choices:
                break
            active = self._advance(active, choices, frame)
        return tuple(heapq.nsmallest(self._policy.beam, completed.values(),
                                     key=lambda p: (p.result._mass.descending(), p.result.tokens)))

    @torch.no_grad()
    def push(self, features):
        """Append one ragged chunk. A rejected chunk leaves the frontier unchanged."""
        check(isinstance(features, FeatureBatch) and features.batch == self._batch
              and features.width == self._head.input_size, "incorrect encoder feature layout")
        check(self._signature == _signature(self._head), "transducer parameters changed during recognition")
        check(not self._started or self._clock == features.clock, "acoustic frame grid changed")
        sizes = features.lengths.cpu().tolist()
        check(all(0 <= n <= features.time for n in sizes), "invalid frame count")
        p = self._policy
        budget = sum(sizes) * (p.symbols_per_frame + 1) * max(1, p.beam) * self._head.classes
        check(budget <= p.max_scores, "chunk exceeds logit evaluation budget")
        frames = tuple(n + t for n, t in zip(sizes, self._frames, strict=True))
        for position in frames:
            integer(position, "cumulative frame count", low=0)
        if not any(sizes):
            return self.results()
        check(4 * features.data.numel() <= self._head.session.budget.staging_bytes,
              "padded acoustic input exceeds staging budget")
        projected = self._head.project(features)
        step = self._beam if p.beam else self._greedy
        frontier = list(self._frontier)
        for row, length in enumerate(sizes):
            for i in range(length):
                frontier[row] = step(projected[row, i:i + 1], frontier[row], self._frames[row] + i)
        check(self._signature == _signature(self._head), "transducer parameters changed during recognition")
        self._frontier = tuple(frontier)
        self._clock = features.clock
        self._started = True
        self._frames = frames
        return self.results()
