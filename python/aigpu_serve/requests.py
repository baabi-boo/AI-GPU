# SPDX-License-Identifier: Apache-2.0
"""Validated request, token stream and completion data structures."""

from __future__ import annotations

from dataclasses import dataclass, field

from .adapters.catalog import Selection
from .decoding import TokenGraph
from .errors import (Conflict, ServingError, check, identifier, integer, number, state, tokens)
from .metrics import Timing, Usage
from .sampling import Choice, Sampler, Sampling
from .speculative import DraftWindow


@dataclass(frozen=True, slots=True)
class Request:
    name: str
    prompt: tuple[int, ...]
    sampling: Sampling = field(default_factory=Sampling)
    namespace: str = "default"
    priority: int = 0
    timeout: float | None = None
    grammar: TokenGraph | None = None
    adapter: str | Selection | None = None

    def __post_init__(self):
        identifier(self.name, "request id")
        identifier(self.namespace, "cache namespace")
        object.__setattr__(self, "prompt", tokens(self.prompt, 1 << 31, limit=1 << 24))
        check(isinstance(self.sampling, Sampling), "invalid sampling parameters")
        object.__setattr__(self, "priority", integer(self.priority, "priority", -16, 16))
        if self.timeout is not None:
            value = number(self.timeout, "request timeout", 0.000001, 1 << 30)
            object.__setattr__(self, "timeout", value)
        check(self.grammar is None or isinstance(self.grammar, TokenGraph), "invalid token grammar")
        if self.adapter is not None:
            if isinstance(self.adapter, str):
                object.__setattr__(self, "adapter", Selection.one(self.adapter))
            check(isinstance(self.adapter, Selection), "invalid adapter selection")

    @property
    def context(self):
        """Maximum committed prompt plus generated input positions."""
        return len(self.prompt) + self.sampling.max_tokens - 1

    def validate(self, vocab, context):
        check(self.context <= context, f"request needs {self.context} input positions, limit is {context}")
        check(max(self.prompt) < vocab, "prompt token outside model vocabulary")
        if self.grammar is not None:
            check(self.grammar.vocab == vocab, "grammar vocabulary mismatch")
            self.grammar.validate_sampling(self.sampling)
        self.sampling.validate(vocab)


@dataclass(frozen=True, slots=True)
class Event:
    name: str
    sequence: int
    choices: tuple[Choice, ...]
    finish: str | None = None
    usage: Usage | None = None
    timing: Timing | None = None
    error: ServingError | None = None
    matched: tuple[int, ...] | None = None

    @property
    def done(self):
        return self.finish is not None

    @property
    def tokens(self):
        return tuple(item.token for item in self.choices)


@dataclass(frozen=True, slots=True)
class Result:
    name: str
    choices: tuple[Choice, ...]
    finish: str
    usage: Usage
    timing: Timing
    error: ServingError | None
    matched: tuple[int, ...] | None

    @property
    def tokens(self):
        return tuple(item.token for item in self.choices)

    def require_success(self):
        if self.error:
            raise self.error
        check(self.finish in ("stop", "length"), f"request ended with {self.finish}", Conflict)
        return self


class Collector:
    """Reassemble interleaved token streams with sequence and usage validation."""

    def __init__(self):
        self._choices = {}
        self._expected = {}
        self.results = {}

    def push(self, event):
        check(isinstance(event, Event), "expected a stream event")
        name = event.name
        state(name not in self.results, "message after terminal event")
        expected = self._expected.get(name, 0)
        state(event.sequence == expected, "out of sequence token stream")
        row = self._choices.setdefault(name, [])
        row.extend(event.choices)
        self._expected[name] = expected + 1
        if event.done:
            state(event.usage is not None and event.timing is not None, "incomplete terminal event")
            state(event.usage.visible_tokens == len(row), "published token mismatch")
            result = Result(name, tuple(row), event.finish, event.usage, event.timing,
                            event.error, event.matched)
            self.results[name] = result
            del self._expected[name]
            del self._choices[name]
            return result
        return None

    def extend(self, events):
        return tuple(result for event in events if (result := self.push(event)) is not None)

    def ordered(self, names):
        state(not self._expected, "streams still active")
        return tuple(self.results[name] for name in names)


@dataclass(slots=True)
class Live:
    request: Request
    submitted: float
    deadline: float | None
    admitted: float | None = None
    sampler: Sampler | None = None
    window: DraftWindow | None = None
    cached: int = 0
    processed: int = 0
    proposed: int = 0
    accepted: int = 0
    sent: int = 0
    published: int = 0
    first: float | None = None
    last: float | None = None

    @classmethod
    def queued(cls, request, now):
        deadline = now + request.timeout if request.timeout is not None else None
        return cls(request, now, deadline)

    @property
    def name(self):
        return self.request.name

    @property
    def generated(self):
        return self.sampler.generated if self.sampler is not None else 0

    def admit(self, now, vocab, context, ready, speculation):
        state(self.admitted is None, "request already active")
        self.sampler = Sampler(self.request.prompt, vocab, self.request.sampling,
                               graph=self.request.grammar, limit=context + 1)
        if speculation:
            self.window = DraftWindow(speculation, initial=speculation)
        self.admitted = now
        self.cached = ready

    def selected(self, now):
        if self.first is None:
            self.first = now
        self.last = now

    def event(self, choices, now, *, finish=None, error=None):
        self.published += len(choices)
        usage = timing = match = None
        if finish:
            usage = Usage(len(self.request.prompt), self.generated, self.published, self.cached,
                          self.processed, self.proposed, self.accepted)
            timing = Timing(self.submitted, self.admitted, self.first, self.last, now)
            if self.sampler:
                match = self.sampler.match
        event = Event(self.name, self.sent, tuple(choices), finish, usage, timing, error, match)
        self.sent += 1
        return event
