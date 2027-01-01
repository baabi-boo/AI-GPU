# SPDX-License-Identifier: Apache-2.0
"""Per-sequence decoding constraints and incremental token history."""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field

from .errors import InvalidRequest, check, integer, state, tokens


@dataclass(slots=True)
class State:
    edges: dict[int, int] = field(default_factory=dict)
    fail: int = 0
    outputs: list = field(default_factory=list)
    depth: int = 0


class Patterns:
    """Aho-Corasick matcher for bounded stop and forbidden token sequences."""

    def __init__(self, sequences, vocab, *, limit=8192, max_width=512):
        self.vocab = integer(vocab, "vocabulary", 1, 1 << 31)
        self._states = [State()]
        self._patterns = []
        check(isinstance(sequences, (list, tuple)), "expected a sequence of token patterns")
        total = 0
        seen = set()
        endings = set()
        for seq in sequences:
            item = tokens(seq, self.vocab, limit=max_width, name="token pattern")
            total += len(item)
            check(total <= limit, "too many pattern tokens")
            if item in seen:
                continue
            seen.add(item)
            endings.add(item[-1])
            self._patterns.append(item)
            node = 0
            for token in item:
                parent = self._states[node]
                if token not in parent.edges:
                    parent.edges[token] = len(self._states)
                    self._states.append(State(depth=parent.depth + 1))
                node = parent.edges[token]
            self._states[node].outputs.append(item)
        self._endings = tuple(sorted(endings))
        self._blocked = {}
        self._compile()

    def __bool__(self):
        return bool(self._patterns)

    def __len__(self):
        return len(self._patterns)

    def _compile(self):
        queue = deque(self._states[0].edges.values())
        while queue:
            parent_id = queue.popleft()
            parent = self._states[parent_id]
            for token, node_id in parent.edges.items():
                node = self._states[node_id]
                queue.append(node_id)
                node.fail = self.step(parent.fail, token)
                node.outputs.extend(self._states[node.fail].outputs)

    def step(self, current, token):
        while current and token not in self._states[current].edges:
            current = self._states[current].fail
        return self._states[current].edges.get(token, 0)

    def start(self, history=()):
        node = 0
        for token in history:
            node = self.step(node, integer(token, "history token", 0, self.vocab - 1))
        return node

    def matched(self, current):
        """Longest pattern ending here, if any."""
        matches = self._states[current].outputs
        return matches[0] if matches else None

    def partial(self, current):
        """Number of trailing tokens still needed to decide a streaming match."""
        return self._states[current].depth

    def blocked(self, current):
        """Next tokens that would complete any pattern in the current state."""
        if current not in self._blocked:
            candidates = []
            for token in self._endings:
                if self.matched(self.step(current, token)):
                    candidates.append(token)
            if len(self._blocked) >= 64:
                self._blocked.pop(next(iter(self._blocked)))
            self._blocked[current] = tuple(candidates)
        return self._blocked[current]


class StreamStop:
    """Withhold only an undecided stop prefix from a token stream."""

    def __init__(self, patterns):
        check(isinstance(patterns, Patterns), "expected stop patterns")
        self.patterns = patterns
        self.state = 0
        self.buffer = deque()
        self.match = None
        self.closed = False

    def _emit(self, count):
        return tuple(self.buffer.popleft() for _ in range(count))

    def push(self, token, *, allow_stop=True):
        state(not self.closed, "stop processor closed")
        token = integer(token, "token", 0, self.patterns.vocab - 1)
        self.buffer.append(token)
        self.state = self.patterns.step(self.state, token)
        found = self.patterns.matched(self.state)
        if found and allow_stop:
            self.closed = True
            self.match = found
            output = self._emit(len(self.buffer) - len(found))
            self.buffer.clear()
            return output
        return self._emit(len(self.buffer) - self.patterns.partial(self.state))

    def finish(self):
        self.closed = True
        return self._emit(len(self.buffer))

    def clone(self):
        other = StreamStop(self.patterns)
        other.buffer = self.buffer.copy()
        other.state = self.state
        other.closed = self.closed
        other.match = self.match
        return other


class Ngrams:
    """Maintain suffix-to-continuation counts with reversible updates."""

    def __init__(self, order):
        self.order = integer(order, "ngram order", 0, 128)
        self.transitions = defaultdict(Counter)

    def _prefix(self, history):
        if self.order == 1:
            return ()
        return tuple(history[1 - self.order:])

    def ready(self, history):
        return self.order and len(history) + 1 >= self.order

    def push(self, history, token):
        if self.ready(history):
            self.transitions[self._prefix(history)][token] += 1

    def undo(self, history, token):
        if not self.ready(history):
            return
        prefix = self._prefix(history)
        row = self.transitions[prefix]
        state(row[token] > 0, "missing ngram transition")
        row[token] -= 1
        if row[token] == 0:
            del row[token]
        if not row:
            del self.transitions[prefix]

    def blocked(self, history):
        if not self.ready(history):
            return ()
        return tuple(self.transitions.get(self._prefix(history), ()))


class History:
    """Track prompt and generated tokens with O(ngram) rollback per token."""

    def __init__(self, prompt, vocab, *, forbidden=None, ngram=0, limit=1 << 20):
        self.vocab = integer(vocab, "vocabulary", 1, 1 << 31)
        self.limit = integer(limit, "history limit", 1)
        self.sequence = []
        self.all_counts = Counter()
        self.output_counts = Counter()
        self.ngrams = Ngrams(ngram)
        self.forbidden = Patterns((), self.vocab) if forbidden is None else forbidden
        check(isinstance(self.forbidden, Patterns) and self.forbidden.vocab == self.vocab,
              "forbidden pattern vocabulary mismatch")
        self._states = [0]
        for token in tokens(prompt, self.vocab, limit=self.limit, empty=True):
            self._append(token)
        self.prompt_length = len(self.sequence)

    def __len__(self):
        return len(self.sequence)

    @property
    def generated(self):
        return len(self.sequence) - self.prompt_length

    def _append(self, token):
        self.ngrams.push(self.sequence, token)
        self.sequence.append(token)
        self._states.append(self.forbidden.step(self._states[-1], token))
        self.all_counts[token] += 1

    def push(self, token):
        check(len(self) < self.limit, "history length exceeded")
        token = integer(token, "token", 0, self.vocab - 1)
        self._append(token)
        self.output_counts[token] += 1

    @staticmethod
    def _decrement(counts, token):
        counts[token] -= 1
        if counts[token] == 0:
            del counts[token]

    def pop(self):
        state(self.generated > 0, "cannot pop a prompt token")
        token = self.sequence.pop()
        self._states.pop()
        self.ngrams.undo(self.sequence, token)
        self._decrement(self.all_counts, token)
        self._decrement(self.output_counts, token)
        return token

    def truncate(self, count):
        n = integer(count, "decoded length", 0, self.generated)
        while self.generated > n:
            self.pop()

    def excluded(self):
        return set(self.ngrams.blocked(self.sequence)).union(self.forbidden.blocked(self._states[-1]))

    def clone(self):
        # A search fork already has validated tokens and matcher states.
        # Copy the mutable ledgers directly instead of rescanning a prompt.
        other = object.__new__(History)
        other.vocab = self.vocab
        other.limit = self.limit
        other.sequence = self.sequence.copy()
        other.all_counts = self.all_counts.copy()
        other.output_counts = self.output_counts.copy()
        other.ngrams = Ngrams(self.ngrams.order)
        for prefix, counts in self.ngrams.transitions.items():
            other.ngrams.transitions[prefix] = counts.copy()
        other.forbidden = self.forbidden
        other._states = self._states.copy()
        other.prompt_length = self.prompt_length
        return other


class TokenGraph:
    """Finite-state decoding automaton over vocabulary IDs.

    Each state maps allowed tokens to a successor. Accepting states allow
    EOS, and can also admit continuations. The graph can encode a forced
    prefix, a keyword vocabulary or the output of a grammar compiler.
    """

    def __init__(self, transitions, accepting, vocab, *, start=0):
        self.vocab = integer(vocab, "vocabulary", 1, 1 << 31)
        check(isinstance(transitions, (list, tuple)) and 0 < len(transitions) <= 65536,
              "expected state transition maps")
        self.start = integer(start, "initial state", 0, len(transitions) - 1)
        self.accepting = frozenset(tokens(accepting, len(transitions), limit=len(transitions),
                                          name="accepting states"))
        self.rows = []
        reverse = defaultdict(list)
        total = 0
        for src, edges in enumerate(transitions):
            check(isinstance(edges, dict), "expected state transitions")
            total += len(edges)
            check(total <= (1 << 20), "too many token graph edges")
            row = {}
            for symbol, dest in edges.items():
                symbol = integer(symbol, "symbol", 0, self.vocab - 1)
                dest = integer(dest, "target state", 0, len(transitions) - 1)
                row[symbol] = dest
                reverse[dest].append(src)
            self.rows.append(row)
        live = set(self.accepting)
        queue = list(live)
        while queue:
            for src in reverse[queue.pop()]:
                if src not in live:
                    live.add(src)
                    queue.append(src)
        check(len(live) == len(self.rows), "token graph has states with no path to acceptance")

    @classmethod
    def choices(cls, options, vocab):
        rows = [{}]
        accepting = set()
        check(isinstance(options, (list, tuple)) and 0 < len(options) <= 65536,
              "expected token sequence choices")
        for option in options:
            node = 0
            for token in tokens(option, vocab, limit=65536, name="choice"):
                if token not in rows[node]:
                    check(len(rows) < 65536, "too many choice prefixes")
                    rows[node][token] = len(rows)
                    rows.append({})
                node = rows[node][token]
            accepting.add(node)
        return cls(rows, sorted(accepting), vocab)

    def advance(self, node, token):
        node = integer(node, "state", 0, len(self.rows) - 1)
        token = integer(token, "token", 0, self.vocab - 1)
        if token not in self.rows[node]:
            raise InvalidRequest(f"token {token} disallowed at state {node}")
        return self.rows[node][token]

    def allowed(self, node, eos=()):
        node = integer(node, "state", 0, len(self.rows) - 1)
        candidates = set(self.rows[node])
        if node in self.accepting:
            candidates.update(eos)
        else:
            candidates.difference_update(eos)
        return tuple(sorted(candidates))

    def validate_sampling(self, options):
        """Specialized graphs can bind transition tables to decoding limits."""
        return self

    def allowed_at(self, node, options, generated):
        """Allowed continuations for a particular position within the request."""
        return self.allowed(node, options.eos)
