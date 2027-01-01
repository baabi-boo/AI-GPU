# SPDX-License-Identifier: Apache-2.0
"""Compile exact token transitions with finite generation budgets."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType

from ..decoding import TokenGraph
from ..errors import ResourceLimit, check, integer
from ..sampling import Sampling
from .automaton import Budget, ByteMachine, CompileLimits
from .vocabulary import Vocabulary, intersect


@dataclass(frozen=True, slots=True)
class Statistics:
    nfa_states: int
    nfa_arcs: int
    byte_states: int
    byte_arcs: int
    subset_items: int
    token_states: int
    token_arcs: int
    minimum_length: int
    work: int


def _constraints(options):
    check(isinstance(options, Sampling), "expected sampling options")
    check(options.eos, "guided decoding requires an end token")
    check(not options.stop and not options.forbidden and not options.no_repeat_ngram,
          "token patterns and n-gram bans can invalidate a guided completion")
    check(set(options.eos).isdisjoint(options.blocked), "blocked end token")
    if options.allowed is not None:
        check(set(options.eos).intersection(options.allowed), "allow at least one end token")
    return (options.min_tokens, options.max_tokens, options.eos, options.allowed, options.blocked)


def _early_levels(product, options, budget):
    """Compute exact viability before end tokens become legal.

    At min_tokens, any state able to finish within the remaining budget
    suffices. Before that boundary, a node must have an edge into the
    next viable layer. This handles sparse lengths and periodic cycles.
    """
    minimum, maximum = options.min_tokens, options.max_tokens
    if not minimum:
        return ()
    limit = budget.limits.viability_items
    check(minimum <= limit, "grammar length table too large", ResourceLimit)
    suffix = frozenset(i for i, cost in enumerate(product.distance) if cost <= maximum - minimum)
    check(suffix, "no completion satisfies the minimum token length")
    layers = [suffix]
    total = len(suffix)
    targets = tuple(frozenset(row.values()) for row in product.rows)
    for _ in range(minimum - 1):
        budget.consume(len(targets))
        viable = set()
        for node, row in enumerate(targets):
            budget.consume(len(row))
            if not suffix.isdisjoint(row):
                viable.add(node)
        check(viable, "no completion satisfies the minimum token length")
        total += len(viable)
        check(total <= limit, "grammar length table too large", ResourceLimit)
        suffix = frozenset(viable)
        layers.append(suffix)
    check(total <= limit, "grammar length table too large", ResourceLimit)
    check(not suffix.isdisjoint(targets[0]), "no completion satisfies the minimum token length")
    return tuple(reversed(layers))


class Guide(TokenGraph):
    """A length-aware token graph shared by choices and isolated draft clones."""

    def __init__(self, product, options, vocab, machine):
        self._signature = _constraints(options)
        admitted = options.eos if options.allowed is None else set(options.eos).intersection(options.allowed)
        self._end_tokens = tuple(sorted(admitted))
        self._early = _early_levels(product, options, machine.budget)
        self._distance = product.distance
        super().__init__(product.rows, tuple(product.final), vocab)
        self.rows = tuple(MappingProxyType(row) for row in self.rows)
        self.stats = Statistics(len(machine.nfa.edges), machine.nfa.arcs, len(machine.rows),
                                machine.arcs, machine.items, len(self.rows), sum(map(len, self.rows)),
                                self._distance[0], machine.budget.used)

    def validate_sampling(self, options):
        check(_constraints(options) == self._signature, "sampling constraints differ from compiled guide")
        return self

    def allowed_at(self, node, options, generated):
        node = integer(node, "guide state", 0, len(self.rows) - 1)
        generated = integer(generated, "generated length", 0, options.max_tokens - 1)
        row = self.rows[node]
        if generated < len(self._early):
            eligible = self._early[generated]
            return tuple(token for token, target in row.items() if target in eligible)
        remaining = options.max_tokens - generated - 1
        ids = [token for token, target in row.items() if self._distance[target] <= remaining]
        if node in self.accepting:
            ids.extend(self._end_tokens)
        return tuple(ids)

    def __deepcopy__(self, memo):
        # Each draft owns its attributes. The underlying transition maps,
        # option tuples and minimum-length layers are transitively read-only.
        other = object.__new__(Guide)
        other.__dict__.update(vars(self))
        memo[id(self)] = other
        return other

    def accepts(self, ids):
        """Test an output sequence against the compiled language, excluding EOS."""
        node = self.start
        count = 0
        for token in ids:
            count += 1
            if count > self._signature[1]:
                return False
            token = integer(token, "token", 0, self.vocab - 1)
            node = self.rows[node].get(token)
            if node is None:
                return False
        return node in self.accepting and count >= self._signature[0]


def compile_guide(expression, codec, options, *, limits=CompileLimits()):
    """Intersect a text expression with the available vocabulary and token budget.

    Supply a Vocabulary to reuse the prefix index across compiles. A Guide
    can be reused across prompts, temperatures, logit biases and random
    seeds when the hard constraints remain identical.
    """
    _constraints(options)
    budget = Budget(limits)
    vocab = codec if isinstance(codec, Vocabulary) else Vocabulary(codec, limits=limits)
    options.validate(vocab.vocab)
    check(all(vocab.codec.contains(token) for token in options.eos), "unknown end token")
    machine = ByteMachine(expression, budget)
    product = intersect(machine, vocab, options)
    return Guide(product, options, vocab.vocab, machine)
