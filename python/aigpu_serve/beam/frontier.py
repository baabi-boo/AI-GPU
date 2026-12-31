# SPDX-License-Identifier: Apache-2.0
"""Deterministic expansion and pruning of one depth of the beam tree."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from ..distribution import ordered_top
from ..errors import check, state
from ..sampling import Choice, Sampler
from .policy import Hypothesis


@dataclass(slots=True)
class Path:
    name: str
    sampler: Sampler
    logprob: float = 0.
    parents: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class Edge:
    parent: int
    choice: Choice
    total: float
    match: tuple[int, ...]
    finish: str | None

    @property
    def order(self):
        return -self.total, self.parent, self.choice.token


def _terminal_tokens(sampler):
    ids = set(sampler.options.eos)
    if sampler.generated >= sampler.options.min_tokens:
        ids.update(sampler.stop.patterns.blocked(sampler.stop.state))
    return ids


def _shortlist(sampler, law, width):
    """At most width terminal contenders and width continuing edges per parent.

    An EOS or stop can occupy an arbitrary fraction of the top ranks.
    Take a separate top-k of continuations so a crowded stop set cannot
    artificially collapse the next frontier.
    """
    if width == 1 and law.greedy is not None:
        # Normalization can round a small but real logit margin to a tie.
        # Preserve the winner selected on the pre-normalization scores.
        return (law.greedy,)
    scores = law.logprobs
    best = ordered_top(scores, width)
    if sampler.remaining == 1 or width == 1:
        return best
    terminal = _terminal_tokens(sampler)
    if not terminal or terminal.isdisjoint(best):
        return best
    rest = scores.copy()
    rest[np.fromiter(terminal, dtype=np.int64)] = -np.inf
    live = ordered_top(rest, width)
    return np.union1d(best, live[np.isfinite(rest[live])])


def _termination(sampler, token):
    if token in sampler.options.eos:
        return "stop", (token,)
    if sampler.generated >= sampler.options.min_tokens:
        patterns = sampler.stop.patterns
        match = patterns.matched(patterns.step(sampler.stop.state, token))
        if match is not None:
            return "stop", match
    if sampler.remaining == 1:
        return "length", ()
    return None, ()


def _edges(path, parent, logits, width):
    sampler = path.sampler
    scores = sampler.processor.process(logits)
    if not np.any(np.isfinite(scores)):
        return []
    # Zero temperature still exposes the *untempered* log probabilities.
    # Score in log space even when exp(logprob) underflows to zero.
    law = sampler.options.filters.apply(scores)
    top = law.top(sampler.options.top_logprobs)
    result = []
    for index in _shortlist(sampler, law, width):
        token = int(index)
        value = law.logprob(token)
        total = path.logprob + value
        if not math.isfinite(total):
            continue
        finish, match = _termination(sampler, token)
        result.append(Edge(parent, Choice(token, value, top), total, match, finish))
    return result


class Frontier:
    """Hold only a bounded shortlist while processing score microbatches."""

    def __init__(self, options):
        self.options = options
        self.edges = []
        self.dead = 0
        self.seen = 0

    def observe(self, path, index, logits):
        state(index == self.seen, "beam logits out of order")
        self.seen += 1
        edges = _edges(path, index, logits, self.options.width)
        if not edges:
            self.dead += 1
        self.edges.extend(edges)

    def select(self, paths, previous):
        state(self.seen == len(paths), "incomplete beam expansion")
        width = self.options.width
        finished = list(previous)
        continuing = []
        new = 0
        for rank, edge in enumerate(sorted(self.edges, key=lambda item: item.order)):
            if edge.finish:
                if rank < width:
                    old = paths[edge.parent]
                    choices = (*old.sampler.choices, edge.choice)
                    completed = Hypothesis(
                        choices, edge.finish, edge.match, edge.total,
                        self.options.score(edge.total, len(choices)), (*old.parents, edge.parent))
                    finished.append(completed)
                    new += 1
            elif len(continuing) < width:
                continuing.append(edge)
            if len(continuing) >= width:
                break
        check(continuing or finished, "no beam can reach a completion")
        # Prefer score, then the lexicographically smaller complete ID
        # sequence. The unsorted active frontier retains parent-rank ties.
        finished.sort(key=lambda item: (-item.score, item.ids))
        return continuing, finished[:width], new


def extend(paths, edges, names):
    """Clone a parent only when multiple children survive, then reuse it."""
    remaining = [0] * len(paths)
    for edge in edges:
        remaining[edge.parent] += 1
    active = []
    for edge, name in zip(edges, names, strict=True):
        parent = paths[edge.parent]
        remaining[edge.parent] -= 1
        sampler = parent.sampler
        if remaining[edge.parent]:
            sampler = sampler._copy(None, branch=True)
        step = sampler._commit(edge.choice)
        state(not step.finish, "continuation ended during selection")
        active.append(Path(name, sampler, edge.total, (*parent.parents, edge.parent)))
    return active


def shared_prefix(active, finished, published):
    """Return new visible tokens common to every still-possible winner."""
    histories = [path.sampler.visible for path in active]
    histories.extend(beam.tokens for beam in finished)
    state(histories, "empty beam frontier")
    shortest = min(map(len, histories))
    first = histories[0]
    state(shortest >= published, "committed beam prefix regressed")
    stop = published
    while stop < shortest and all(row[stop] == first[stop] for row in histories[1:]):
        stop += 1
    return first[published:stop]
