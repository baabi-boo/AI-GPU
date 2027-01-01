# SPDX-License-Identifier: Apache-2.0
"""Endpoint-local reuse of token transition graphs, with bounded admission."""

from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from threading import Lock

from ..errors import ServingError, check, integer
from ..tokenizer import Tokenizer, text
from .automaton import CompileLimits
from .guide import _constraints, compile_guide
from .pattern import pattern
from .schema import compile_source, schema_source
from .vocabulary import Vocabulary


class GuideCache:
    """Compile once per hard constraint set.

    One writer bounds the peak memory used by construction. Cached
    requests and statistics have their own short metadata critical
    section. The caller receives independent graph attributes and
    read-only transition maps.
    """

    def __init__(self, codec, *, limits=CompileLimits(), entries=64, items=262144):
        check(isinstance(codec, Tokenizer), "expected a tokenizer")
        check(isinstance(limits, CompileLimits), "expected compile limits")
        self.codec = codec
        self.entries = integer(entries, "guide cache entries", 0, 4096)
        self.items = integer(items, "guide cache items", 0, 1 << 26)
        self.limits = limits
        self._vocabulary = None
        self._lock = Lock()
        self._writer = Lock()
        self._recent = OrderedDict()
        self._used = 0
        self._counts = dict(hits=0, misses=0, compiled=0, failures=0, evictions=0,
                            bypasses=0, compile_work=0)

    def _lookup(self, key):
        with self._lock:
            found = self._recent.get(key)
            if found is None:
                return None
            self._recent.move_to_end(key)
            self._counts["hits"] += 1
            return found[1]

    def _insert(self, key, guide, charge):
        with self._lock:
            self._counts["compiled"] += 1
            self._counts["compile_work"] += guide.stats.work
            if not self.entries or charge > self.items:
                self._counts["bypasses"] += 1
                return
            while len(self._recent) >= self.entries or self._used + charge > self.items:
                _, (old, _) = self._recent.popitem(last=False)
                self._used -= old
                self._counts["evictions"] += 1
            self._recent[key] = (charge, guide)
            self._used += charge

    def _compile(self, kind, source, options, build):
        key = kind, source, _constraints(options)
        # Bias values can vary across hits. Validate all token IDs,
        # including those outside the compiled graph's structural key.
        options.validate(self.codec.vocab)
        hit = self._lookup(key)
        if hit is not None:
            return deepcopy(hit)
        with self._writer:
            hit = self._lookup(key)
            if hit is not None:
                return deepcopy(hit)
            with self._lock:
                self._counts["misses"] += 1
            try:
                expression = build()
                if self._vocabulary is None:
                    vocabulary = Vocabulary(self.codec, limits=self.limits)
                    with self._lock:
                        self._vocabulary = vocabulary
                guide = compile_guide(expression, self._vocabulary, options, limits=self.limits)
            except ServingError:
                with self._lock:
                    self._counts["failures"] += 1
                raise
            # Count retained graph, length table and request-key items.
            # Operator workspace and vocabulary are capped independently.
            charge = (len(source) + len(options.eos) + len(options.allowed or ()) + len(options.blocked)
                      + guide.stats.token_states + guide.stats.token_arcs
                      + sum(map(len, guide._early)))
            self._insert(key, guide, charge)
            return deepcopy(guide)

    def regex(self, source, options):
        source = text(source, "guided_regex", maximum=8192, empty=True)
        return self._compile("regex", source, options, lambda: pattern(source))

    def json(self, value, options):
        source = schema_source(value)
        return self._compile("json", source, options, lambda: compile_source(source))

    def clear(self):
        """Discard retained graphs and the vocabulary, preserving live requests."""
        with self._writer, self._lock:
            self._recent.clear()
            self._used = 0
            self._vocabulary = None

    def snapshot(self):
        with self._lock:
            vocab = self._vocabulary
            return dict(entries=len(self._recent), items=self._used,
                        entry_limit=self.entries, item_limit=self.items,
                        vocabulary_bytes=0 if vocab is None else vocab.total_bytes,
                        counters=self._counts.copy())
