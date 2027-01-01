# SPDX-License-Identifier: Apache-2.0
"""Collect frequency-weighted demand at the deepest eligible prefix."""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass

from ..adapters.catalog import base_namespace
from ..errors import ResourceLimit, check, identifier, integer, state, tokens
from ..prefill import PrefixCatalog, Ticket
from ..requests import Request


@dataclass(frozen=True, slots=True)
class Observation:
    """One prompt, or a group with identical IDs, scope and expected RAM hit.

    'scope' is the derived namespace from a producer. For ordinary
    unadapted prompts from_ids() derives this from caller namespace text.
    """

    prompt: tuple[int, ...]
    scope: str
    frequency: int = 1
    cached_tokens: int = 0

    def __post_init__(self):
        identifier(self.scope, "observed prefix scope")
        ids = tokens(self.prompt, 1 << 31, limit=1 << 24)
        object.__setattr__(self, "prompt", ids)
        object.__setattr__(self, "frequency", integer(self.frequency, "frequency", 1, 1 << 32))
        object.__setattr__(self, "cached_tokens", integer(self.cached_tokens, "RAM hit", 0, len(ids) - 1))

    @classmethod
    def from_ids(cls, ids, *, namespace="default", frequency=1, cached_tokens=0):
        return cls(ids, base_namespace(namespace), frequency, cached_tokens)

    @classmethod
    def from_request(cls, job, *, scope=None, frequency=1, cached_tokens=0):
        check(isinstance(job, Request), "expected a serving request")
        check(job.adapter is None or scope is not None, "adapted observation requires an installed scope")
        if scope is None:
            scope = base_namespace(job.namespace)
        return cls(job.prompt, scope, frequency, cached_tokens)


@dataclass(frozen=True, slots=True)
class ProfileLimits:
    rows: int = 1 << 20
    input_tokens: int = 1 << 26
    candidates: int = 4096

    def __post_init__(self):
        for field, ceiling in (("rows", 1 << 24), ("input_tokens", 1 << 32), ("candidates", 1 << 15)):
            object.__setattr__(self, field, integer(getattr(self, field), field, 1, ceiling))


@dataclass(frozen=True, slots=True)
class Demand:
    """Prefix sums indexed by the RAM hit threshold.

    Each observation contributes to exactly one demand group. Even
    though the inventory can contain several prefixes for the same
    input, a selected record is read only if it improves the RAM hit by
    at least the required number of tokens.
    """

    thresholds: tuple[int, ...]
    counts: tuple[int, ...]
    cached: tuple[int, ...]

    @classmethod
    def collect(cls, histogram, minimum):
        thresholds, counts, cached = [], [0], [0]
        for hit, count in sorted(histogram.items()):
            thresholds.append(hit + minimum)
            counts.append(counts[-1] + count)
            cached.append(cached[-1] + count * hit)
        return cls(tuple(thresholds), tuple(counts), tuple(cached))

    def saving(self, length):
        index = bisect_right(self.thresholds, length)
        return length * self.counts[index] - self.cached[index]

    def served(self, length):
        return self.counts[bisect_right(self.thresholds, length)]


@dataclass(frozen=True, slots=True)
class Prefix:
    ticket: Ticket
    parent: int
    stop: int
    demand: Demand

    @property
    def length(self):
        return self.ticket.tokens

    @property
    def cost(self):
        return self.ticket.wire_bytes


def _layout(catalog):
    # Nonterminal radix branches have no storage cost or decision to
    # make. Flatten only the terminals in preorder, keeping subtrees
    # contiguous for range updates in the marginal-gain search.
    records = []
    parents = []
    stops = []
    pending = []
    for ticket, parent in catalog.lineage():
        while pending and records[pending[-1]] != parent:
            stops[pending.pop()] = len(records)
        state(parent is None or pending, "prefix parent missing from traversal")
        parents.append(pending[-1] if pending else -1)
        stops.append(-1)
        pending.append(len(records))
        records.append(ticket)
    while pending:
        stops[pending.pop()] = len(records)
    return records, parents, stops


@dataclass(frozen=True, slots=True, eq=False)
class Workload:
    """Aggregated calibration profile. Prompt IDs are discarded during collection."""

    inventory: str
    prefixes: tuple[Prefix, ...]
    minimum_saving: int
    rows: int
    requests: int
    input_tokens: int
    cached_tokens: int
    matching_requests: int

    @classmethod
    def collect(cls, catalog, observations, *, minimum_saving=1, limits=ProfileLimits()):
        check(isinstance(catalog, PrefixCatalog), "expected a prefix catalog")
        check(isinstance(limits, ProfileLimits), "expected profiling limits")
        check(catalog.shape.entries <= limits.candidates, "too many prefix candidates", ResourceLimit)
        minimum = integer(minimum_saving, "minimum extra prefix tokens", 1, 1 << 28)
        records, parents, stops = _layout(catalog)
        groups = [Counter() for _ in records]
        table = {record: index for index, record in enumerate(records)}
        rows = requests = input_tokens = cached = matched = consumed = 0
        for item in observations:
            check(isinstance(item, Observation), "expected a prefix observation")
            rows += 1
            consumed += len(item.prompt)
            check(rows <= limits.rows, "too many profiling rows", ResourceLimit)
            check(consumed <= limits.input_tokens, "aggregate profile too large", ResourceLimit)
            check(max(item.prompt) < catalog.vocab, "invalid token in profile")
            ticket = catalog.select(item.scope, item)
            if ticket is not None:
                groups[table[ticket]][item.cached_tokens] += item.frequency
                matched += item.frequency
            requests += item.frequency
            input_tokens += item.frequency * len(item.prompt)
            cached += item.frequency * item.cached_tokens
        check(rows > 0, "empty prefix profile")
        options = tuple(Prefix(t, parent, end, Demand.collect(group, minimum))
                        for t, parent, end, group in zip(records, parents, stops, groups, strict=True))
        return cls(catalog.digest, options, minimum, rows, requests, input_tokens, cached, matched)

    @property
    def available(self):
        """Maximum additional tokens reusable if every archive is retained."""
        return sum(p.demand.saving(p.length) for p in self.prefixes)

    @property
    def total_bytes(self):
        return sum(p.cost for p in self.prefixes)

    def usage(self, mask):
        """Re-evaluate a selection independently of either optimizer."""
        count = len(self.prefixes)
        check(type(mask) is int and mask >= 0 and mask.bit_length() <= count, "invalid prefix selection")
        chosen = []
        hits = [0] * count
        savings = [0] * count
        for index, option in enumerate(self.prefixes):
            if mask & (1 << index):
                owner = index
            elif option.parent >= 0:
                owner = chosen[option.parent]
            else:
                owner = -1
            chosen.append(owner)
            if owner >= 0:
                length = self.prefixes[owner].length
                hits[owner] += option.demand.served(length)
                savings[owner] += option.demand.saving(length)
        return tuple(Use(option.ticket, hits[i], savings[i])
                     for i, option in enumerate(self.prefixes) if mask & (1 << i))


@dataclass(frozen=True, slots=True)
class Use:
    ticket: Ticket
    requests: int
    saved_tokens: int

    @property
    def read_bytes(self):
        return self.ticket.wire_bytes * self.requests

    def summary(self):
        return {"sha256": self.ticket.digest, "prefix_tokens": self.ticket.tokens,
                "archive_bytes": self.ticket.wire_bytes, "requests": self.requests,
                "saved_tokens": self.saved_tokens, "read_bytes": self.read_bytes}
