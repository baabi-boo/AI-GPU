# SPDX-License-Identifier: Apache-2.0
"""Intersect a byte automaton with all exact token spellings."""

from __future__ import annotations

from bisect import bisect_left
from collections import deque
from dataclasses import dataclass

from ..errors import InvalidModel, ResourceLimit, check
from ..tokenizer import Tokenizer
from .automaton import CompileLimits


def _next_prefix(prefix):
    for i in range(len(prefix) - 1, -1, -1):
        if prefix[i] < 255:
            return prefix[:i] + bytes([prefix[i] + 1])
    return None


def _common(left, right):
    for i, (a, b) in enumerate(zip(left, right)):
        if a != b:
            return i
    return min(len(left), len(right))


class Vocabulary:
    """Sorted byte strings form a compact prefix tree shared by request compilers.

    An output token participates only if the tokenizer declares its
    exact bytes independent of the surrounding tokens. Several IDs can
    have the same spelling. Control tokens never spell output text.
    """

    def __init__(self, codec, *, limits=CompileLimits()):
        check(isinstance(codec, Tokenizer), "expected a tokenizer")
        check(isinstance(limits, CompileLimits), "expected grammar compilation limits")
        check(codec.vocab <= limits.vocab, "grammar vocabulary limit", ResourceLimit)
        entries = []
        total = 0
        for token in range(codec.vocab):
            if token in codec.control or not codec.contains(token):
                continue
            spelling = codec.token_bytes(token)
            if spelling is None or spelling == b"":
                continue
            check(isinstance(spelling, bytes), "tokenizer returned invalid bytes", InvalidModel)
            total += len(spelling)
            check(total <= limits.vocab_bytes, "grammar vocabulary byte limit", ResourceLimit)
            entries.append((spelling, token))
        check(entries, "guided decoding needs context-independent byte tokens")
        entries.sort()
        self.codec = codec
        self.vocab = codec.vocab
        self.total_bytes = total
        self.words, self.ids = zip(*entries)
        self.shared = tuple([0] + [_common(left, right) for left, right in zip(self.words, self.words[1:])])

    def _skip(self, index, word, position, label):
        prefix = word[:position]
        following = _next_prefix(prefix) if label is None else prefix + bytes([label])
        if following is None:
            return len(self.words)
        return bisect_left(self.words, following, index + 1)

    def transitions(self, machine, source, blocked, allowed):
        """Walk matching prefixes while suppressing entire impossible subtrees."""
        index = 0
        path = [source]
        consecutive = False
        while index < len(self.words):
            word = self.words[index]
            common = self.shared[index] if consecutive else 0
            del path[common + 1:]
            machine.budget.consume()
            for position in range(common, len(word)):
                machine.budget.consume()
                label = machine.first_byte(path[-1], word[position])
                if label != word[position]:
                    index = self._skip(index, word, position, label)
                    consecutive = False
                    break
                destination = machine.step(path[-1], label)
                path.append(destination)
            else:
                token = self.ids[index]
                if token not in blocked and (allowed is None or token in allowed):
                    yield token, path[-1]
                index += 1
                consecutive = True


@dataclass(frozen=True, slots=True)
class Product:
    rows: tuple[dict[int, int], ...]
    final: frozenset[int]
    distance: tuple[int, ...]


def _viable(rows, final, maximum, budget):
    """Remove dead ends in vocabularies missing some required byte strings."""
    reverse = [set() for _ in rows]
    for previous, edges in enumerate(rows):
        budget.consume(1 + len(edges))
        for target in edges.values():
            reverse[target].add(previous)
    distance = {node: 0 for node in final}
    pending = deque(final)
    while pending:
        current = pending.popleft()
        if distance[current] >= maximum:
            continue
        for prev in reverse[current]:
            if prev not in distance:
                distance[prev] = distance[current] + 1
                pending.append(prev)
    check(0 in distance, "no tokenization reaches a complete output within max_tokens")
    # Renumber in forward order and omit branches that can never finish
    # even on their earliest reachable visit.
    mapping = {0: 0}
    queue = deque([(0, 0)])
    accepting = set()
    live = []
    costs = []
    while queue:
        index, depth = queue.popleft()
        if index in final:
            accepting.add(mapping[index])
        successors = {}
        for token, child in rows[index].items():
            if child not in distance or distance[child] + depth + 1 > maximum:
                continue
            if child not in mapping:
                mapping[child] = len(mapping)
                queue.append((child, depth + 1))
            successors[token] = mapping[child]
        live.append(successors)
        costs.append(distance[index])
    return Product(tuple(live), frozenset(accepting), tuple(costs))


def intersect(machine, vocab, sampling):
    budget = machine.budget
    limits = budget.limits
    check(vocab.vocab <= limits.vocab and vocab.total_bytes <= limits.vocab_bytes,
          "grammar vocabulary capacity exceeded", ResourceLimit)
    blocked = frozenset(sampling.blocked).union(sampling.eos)
    allowed = None if sampling.allowed is None else frozenset(sampling.allowed)
    rows = []
    final = set()
    index = {machine.start: 0}
    pending = deque([(machine.start, 0)])
    count = 0
    while pending:
        node, depth = pending.popleft()
        if machine.accepting(node):
            final.add(index[node])
        row = {}
        rows.append(row)
        if depth == sampling.max_tokens:
            continue
        for token, target in vocab.transitions(machine, node, blocked, allowed):
            count += 1
            check(count <= limits.token_arcs, "grammar token edge limit", ResourceLimit)
            if target not in index:
                check(len(index) < limits.token_states, "grammar token state limit", ResourceLimit)
                index[target] = len(index)
                pending.append((target, depth + 1))
            row[token] = index[target]
    return _viable(rows, final, sampling.max_tokens, budget)
