# SPDX-License-Identifier: Apache-2.0
"""Update, accumulation and loss-scale counters with skip semantics."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
import math

from ..ir import InvalidIR
from ..ir.types import integer
from .config import MAX_STEPS, Recipe, _power, _record


class Action(str, Enum):
    APPLIED = "applied"
    ACCUMULATED = "accumulated"
    SKIPPED = "skipped"


@dataclass(frozen=True, slots=True)
class Clock:
    """Attempts count consumed microbatches. Steps count accepted optimizer updates."""

    attempts: int
    steps: int
    skipped: int
    pending: int
    growth: int
    scale: float

    def __post_init__(self):
        for key in ("attempts", "steps", "skipped", "pending", "growth"):
            integer(getattr(self, key), key, 0, MAX_STEPS)
        object.__setattr__(self, "scale", _power(self.scale, "current loss scale"))

    @classmethod
    def initial(cls, recipe):
        return cls(0, 0, 0, 0, 0, recipe.scaling.initial)

    @classmethod
    def parse(cls, data, recipe):
        result = cls(**_record(cls, data))
        result.check(recipe)
        return result

    def describe(self):
        return asdict(self)

    def check(self, recipe: Recipe):
        scaling = recipe.scaling
        if self.pending >= recipe.accumulation:
            raise InvalidIR("too many accumulated microbatches")
        if self.growth >= scaling.interval or self.growth > self.steps:
            raise InvalidIR("inconsistent loss scale growth counter")
        if not scaling.minimum <= self.scale <= scaling.maximum:
            raise InvalidIR("loss scale outside recipe bounds")
        if not scaling.dynamic and self.growth:
            raise InvalidIR("fixed scaling has no growth counter")
        consumed = self.steps*recipe.accumulation+self.pending
        if not self.skipped <= self.attempts-consumed <= self.skipped*recipe.accumulation:
            raise InvalidIR("attempt count disagrees with accepted and skipped updates")
        if scaling.dynamic:
            self._history(scaling)

    def _history(self, scaling):
        """Bound growth events and final scale without replaying persisted step counts.

        A failure discards at most interval-1 credits. The last segment
        retains exactly growth credits. For a fixed number of increases
        the smallest reachable scale puts all increases first and the
        largest puts them after all drops, since both ends saturate.
        """
        interval = scaling.interval
        available = self.steps-self.growth
        least = max(0, (available-self.skipped*(interval-1)+interval-1)//interval)
        most = available//interval
        lo, hi = math.frexp(scaling.minimum)[1], math.frexp(scaling.maximum)[1]
        start = math.frexp(scaling.initial)[1]
        final = math.frexp(self.scale)[1]
        smallest = max(lo, min(hi, start+least)-self.skipped)
        largest = min(hi, max(lo, start-self.skipped)+most)
        if least > most or not smallest <= final <= largest:
            raise InvalidIR("loss scale history disagrees with completed and skipped updates")

    def boundary(self, recipe: Recipe):
        return self.pending+1 == recipe.accumulation

    def advance(self, recipe: Recipe, finite: bool):
        self.check(recipe)
        if type(finite) is not bool:
            raise InvalidIR("expected a scalar update acceptance flag")
        scaling = recipe.scaling
        scale = self.scale
        step, skipped, growth = self.steps, self.skipped, self.growth
        pending = self.pending+1
        if not finite:
            action = Action.SKIPPED
            skipped += 1
            pending = growth = 0
            scale = max(scaling.minimum, scale*.5)
        elif self.boundary(recipe):
            action = Action.APPLIED
            step += 1
            pending = 0
            if scaling.dynamic:
                growth += 1
                if growth == scaling.interval:
                    growth = 0
                    scale = min(scaling.maximum, scale*2.)
        else:
            action = Action.ACCUMULATED
        updated = Clock(self.attempts+1, step, skipped, pending, growth, scale)
        updated.check(recipe)
        return updated, action
