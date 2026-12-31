# SPDX-License-Identifier: Apache-2.0
"""Capacity planning, scoring and completion records for beam decoding."""

from __future__ import annotations

from dataclasses import dataclass

from ..cache import check_capacity
from ..errors import ResourceLimit, boolean, check, integer, number
from ..requests import Request
from ..sampling import Choice


@dataclass(frozen=True, slots=True)
class BeamOptions:
    width: int = 4
    results: int = 1
    length_penalty: float = 1.0
    stopping: str = "bound"
    prefill_chunk: int = 128
    decode_batch: int = 32
    kv_bytes: int = 1 << 30
    score_bytes: int = 1 << 28
    history_items: int = 1 << 22
    audit: bool = False

    def __post_init__(self):
        width = integer(self.width, "beam width", 1, 128)
        object.__setattr__(self, "width", width)
        object.__setattr__(self, "results", integer(self.results, "beam results", 1, width))
        object.__setattr__(self, "length_penalty", number(self.length_penalty, "length penalty", -8., 8.))
        check(self.stopping in ("bound", "enough", "never"), "invalid beam stopping policy")
        for name, high in (("prefill_chunk", 1 << 20), ("decode_batch", 128),
                           ("kv_bytes", 1 << 46), ("score_bytes", 1 << 40), ("history_items", 1 << 32)):
            object.__setattr__(self, name, integer(getattr(self, name), name, 1, high))
        boolean(self.audit, "beam audit")

    def score(self, logprob, count):
        return logprob / (count ** self.length_penalty)

    def ceiling(self, logprob, count, maximum):
        # Log probabilities of future steps cannot be positive. Negative
        # length exponents favor shorter completions, positive ones longer.
        best_length = maximum if self.length_penalty > 0 else count + 1
        return self.score(logprob, best_length)

    def can_stop(self, finished, active):
        if not active:
            return True
        if self.stopping == "never" or len(finished) < self.results:
            return False
        if self.stopping == "enough":
            return len(finished) >= self.width
        cutoff = finished[self.results - 1].score
        for path in active:
            sampler = path.sampler
            if self.ceiling(path.logprob, sampler.generated, sampler.options.max_tokens) >= cutoff:
                return False
        return True


@dataclass(frozen=True, slots=True)
class Reservation:
    pages: int
    shared_prompt_pages: int
    branch_pages: int
    copy_pages: int
    kv_bytes: int
    score_bytes: int
    history_items: int
    prefill_chunk: int
    decode_batch: int


def reserve(model, request, options):
    """Reserve space for an entire search, including in-flight tail copies."""
    check(isinstance(request, Request), "beam search needs a request")
    check(isinstance(options, BeamOptions), "expected beam options")
    request.validate(model.vocab, model.context)
    geometry = model.geometry
    prompt = len(request.prompt)
    limit = request.sampling.max_tokens
    parents = options.width if limit > 1 else 1
    shared = prompt // geometry.page_size
    branch = geometry.pages_for(request.context) - shared
    # Each tail copied in an Append must remain live until commit. One
    # old copy can have at least two owners. Budget for all such groups.
    copies = parents // 2 if geometry.page_size > 1 and branch else 0
    pages = shared + parents * branch + copies
    check_capacity(model, pages)
    kv_bytes = geometry.page_bytes * pages
    check(kv_bytes <= options.kv_bytes, f"beam KV cache requires {kv_bytes} bytes", ResourceLimit)
    model_limit = integer(getattr(getattr(model, "options", None), "max_batch_tokens", 1 << 24),
                          "model token limit", 1)
    chunk = min(options.prefill_chunk, model_limit, prompt)
    batch = min(options.decode_batch, model_limit, parents)
    # One logits batch plus row scratch for filtering, sorting, scores
    # and probabilities. Hidden activations follow decoder limits.
    score_bytes = 8 * model.vocab * (batch + 16)
    check(score_bytes <= options.score_bytes, f"beam scoring requires {score_bytes} bytes", ResourceLimit)
    # Bound retained token records, n-gram prefix keys, alternatives
    # and the candidate lists separately from numerical array storage.
    penalty_entries = 1 + request.sampling.no_repeat_ngram
    choices = limit * (1 + request.sampling.top_logprobs)
    history = (2 * parents * (prompt + limit) * penalty_entries
               + 3 * options.width * choices + 2 * parents * options.width)
    check(history <= options.history_items, f"beam history requires {history} items", ResourceLimit)
    return Reservation(pages, shared, branch, copies, kv_bytes, score_bytes, history, chunk, batch)


@dataclass(frozen=True, slots=True)
class Hypothesis:
    choices: tuple[Choice, ...]
    finish: str
    stop_tokens: tuple[int, ...]
    logprob: float
    score: float
    parents: tuple[int, ...]

    @property
    def visible(self):
        return self.choices[:len(self.choices) - len(self.stop_tokens)]

    @property
    def tokens(self):
        return tuple(choice.token for choice in self.visible)

    @property
    def ids(self):
        return tuple(choice.token for choice in self.choices)


@dataclass(frozen=True, slots=True)
class BeamUsage:
    prompt_tokens: int
    forwarded_tokens: int
    scored_rows: int
    calls: int
    rounds: int
    candidates: int
    dead_ends: int
    completions: int
    forks: int
    copied_pages: int
    peak_pages: int
    peak_width: int


@dataclass(frozen=True, slots=True)
class BeamResult:
    name: str
    items: tuple[Hypothesis, ...]
    usage: BeamUsage
    reservation: Reservation
    early: bool

    @property
    def best(self):
        return self.items[0]


@dataclass(frozen=True, slots=True)
class Progress:
    round: int
    active: int
    finalized: int
    tokens: tuple[int, ...]
    result: BeamResult | None
