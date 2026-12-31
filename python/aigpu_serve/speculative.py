# SPDX-License-Identifier: Apache-2.0
"""Rejection sampling and prompt-lookup proposals for speculative decoding."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np

from .distribution import Distribution
from .errors import ResourceLimit, check, integer, state
from .sampling import Sampler, Step


@dataclass(frozen=True, slots=True)
class Offer:
    token: int
    draft: Distribution | None = None

    def validate(self, vocab):
        integer(self.token, "proposal", 0, vocab - 1)
        if self.draft is not None:
            check(isinstance(self.draft, Distribution) and self.draft.vocab == vocab,
                  "draft vocabulary mismatch")
            check(self.draft.probability(self.token) > 0, "impossible draft token")

    @property
    def probability(self):
        """A deterministic draft is a point mass, not a uniform model."""
        return 1.0 if self.draft is None else self.draft.probability(self.token)

    def residual(self, target):
        """After rejection sample max(0, p - q) normalized over the vocabulary."""
        if self.draft is not None:
            return target.residual(self.draft)
        weights = target.probabilities.copy()
        weights[self.token] = 0.0
        return Distribution.from_weights(weights)


@dataclass(frozen=True, slots=True)
class Verification:
    proposed: int
    accepted: int
    rejected: bool
    bonus: bool
    steps: tuple[Step, ...]

    @property
    def discard(self):
        """Speculatively materialized KV slots to drop from the target suffix."""
        return self.proposed - self.accepted

    @property
    def ids(self):
        return tuple(item.selected.token for item in self.steps)

    @property
    def emitted(self):
        return tuple(token for step in self.steps for token in step.emitted)

    @property
    def finish(self):
        return self.steps[-1].finish

    def audit(self):
        state(0 <= self.accepted <= self.proposed, "inconsistent speculation count")
        state(not (self.bonus and self.rejected), "bonus and rejection are mutually exclusive")
        state(len(self.steps) == self.accepted + int(self.rejected or self.bonus),
              "target and proposal lengths disagree")
        state(not self.bonus or self.accepted == self.proposed, "bonus after partial acceptance")
        state(not self.rejected or self.discard > 0, "rejection without a discarded proposal")


def _accept(law, offer, rng):
    if law.greedy is not None:
        return law.greedy == offer.token
    p = law.probability(offer.token)
    q = offer.probability
    if p >= q:
        return True
    return p > 0 and rng.random() < p / q


def verify(sampler, offers, target_logits):
    """Consume predictions for [last, draft0, ..., draftN] from one target pass.

    Each row predicts the token *after* its input. A rejected proposal is
    replaced once and terminates this pass. All accepted proposals earn
    one bonus token unless termination or the token limit intervenes.
    An error restores the complete request-local RNG and decoding state.
    """
    check(isinstance(sampler, Sampler), "expected target sampler")
    state(not sampler.done, "verification after termination")
    check(isinstance(offers, (tuple, list)) and len(offers) <= sampler.remaining,
          "speculation exceeds generation budget")
    vocab = sampler.processor.vocab
    check(isinstance(target_logits, np.ndarray) and target_logits.shape == (len(offers) + 1, vocab),
          "target must predict each proposal and a bonus")
    for offer in offers:
        check(isinstance(offer, Offer), "invalid draft offer")
        offer.validate(vocab)
    marker = sampler.bookmark()
    accepted = 0
    rejected = bonus = False
    steps = []
    try:
        for index, offer in enumerate(offers):
            law = sampler.distribution(target_logits[index])
            if _accept(law, offer, sampler.rng):
                steps.append(sampler.select(offer.token, law))
                accepted += 1
            else:
                replacement = law.greedy
                if replacement is None:
                    replacement = offer.residual(law).draw(sampler.rng)
                steps.append(sampler.select(replacement, law))
                rejected = True
            if sampler.done or rejected:
                break
        if not sampler.done and not rejected:
            steps.append(sampler.next(target_logits[-1]))
            bonus = True
        result = Verification(len(offers), accepted, rejected, bonus, tuple(steps))
        result.audit()
        return result
    except BaseException:
        sampler.restore(marker)
        raise


def _most_recent(history, width, *, lookback):
    """Find a previous suffix match with at least one known continuation."""
    n = len(history)
    if n <= width:
        return None
    first = max(0, n - width - lookback)
    needle = history[n - width:]
    # KMP handles long repeated sequences without rechecking every suffix.
    failure = [0] * width
    prefix = 0
    for i in range(1, width):
        while prefix and needle[prefix] != needle[i]:
            prefix = failure[prefix - 1]
        if needle[prefix] == needle[i]:
            prefix += 1
        failure[i] = prefix
    result = None
    matched = 0
    for i in range(first, n - 1):
        while matched and needle[matched] != history[i]:
            matched = failure[matched - 1]
        if needle[matched] == history[i]:
            matched += 1
        if matched == width:
            result = i + 1
            matched = failure[matched - 1]
    return result


@dataclass(frozen=True, slots=True)
class PromptLookup:
    """Deterministic draft using a repeated n-gram in the current request."""

    minimum: int = 2
    maximum: int = 6
    lookback: int = 4096

    def __post_init__(self):
        integer(self.minimum, "minimum ngram", 1, 128)
        integer(self.maximum, "maximum ngram", self.minimum, 128)
        integer(self.lookback, "lookback", 1, 1 << 20)

    def propose(self, sampler, count):
        state(not sampler.done, "cannot draft past termination")
        count = min(sampler.remaining, integer(count, "proposal count", 0, 1024))
        if count == 0:
            return ()
        history = sampler.processor.history.sequence
        for width in range(min(len(history) - 1, self.maximum), self.minimum - 1, -1):
            start = _most_recent(history, width, lookback=self.lookback)
            if start is not None:
                return tuple(Offer(item) for item in history[start:start + count])
        return ()


class ModelDraft:
    """Stateless draft provider with a separate reproducible random stream.

    The callable scores the complete token history. Implementations may
    retain a draft cache as long as they reconcile its prefix at each call.
    The target history and RNG remain untouched.
    """

    def __init__(self, forward: Callable, *, seed=1, byte_limit=1 << 26):
        check(callable(forward), "expected a draft scoring function")
        self.forward = forward
        self.seed = integer(seed, "draft seed", 0, (1 << 64) - 1)
        self.byte_limit = integer(byte_limit, "draft byte budget", 1)

    def propose(self, sampler, count):
        state(not sampler.done, "cannot draft past termination")
        n = min(sampler.remaining, integer(count, "proposal count", 0, 1024))
        check(n * sampler.processor.vocab * 16 <= self.byte_limit,
              "draft distributions exceed memory limit", ResourceLimit)
        if not n:
            return ()
        seed = np.random.SeedSequence([self.seed, sampler.options.seed, sampler.generated])
        draft = sampler.clone(seed=int(seed.generate_state(1, dtype=np.uint64)[0]))
        offers = []
        for _ in range(n):
            logits = self.forward(tuple(draft.processor.history.sequence))
            distribution = draft.distribution(logits)
            token = distribution.draw(draft.rng)
            offers.append(Offer(token, distribution))
            step = draft.select(token, distribution)
            if step.finish is not None:
                break
        return tuple(offers)


@dataclass(slots=True)
class SpeculationStats:
    passes: int = 0
    proposed: int = 0
    accepted: int = 0
    rejections: int = 0
    bonus: int = 0
    target_rows: int = 0
    completed: int = 0
    no_draft: int = 0

    def record(self, result):
        check(isinstance(result, Verification), "invalid verification record")
        result.audit()
        self.passes += 1
        self.proposed += result.proposed
        self.accepted += result.accepted
        self.rejections += int(result.rejected)
        self.bonus += int(result.bonus)
        self.target_rows += result.proposed + 1
        self.completed += len(result.steps)
        self.no_draft += int(result.proposed == 0)

    @property
    def acceptance_rate(self):
        return self.accepted / self.proposed if self.proposed else 0.0

    @property
    def tokens_per_pass(self):
        return self.completed / self.passes if self.passes else 0.0


class DraftWindow:
    """Bounded lookahead control using recent verified draft outcomes."""

    def __init__(self, maximum, *, initial=1, patience=2):
        self.maximum = integer(maximum, "maximum draft length", 1, 1024)
        self.current = integer(initial, "initial draft length", 1, self.maximum)
        self.patience = integer(patience, "draft patience", 1, 128)
        self.streak = 0

    def observe(self, result):
        if not result.proposed:
            return self.current
        if result.rejected:
            self.current = max(1, (self.current + result.accepted) // 2)
            self.streak = 0
        elif result.accepted == result.proposed and result.finish is None:
            self.streak += 1
            if self.streak >= self.patience:
                self.current = min(self.current + 1, self.maximum)
                self.streak = 0
        return self.current
