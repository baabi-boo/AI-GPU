# SPDX-License-Identifier: Apache-2.0
"""Token-weighted validation statistics across variable-sized batches."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
import sys

from ..kernels.execution import check, integer, select
from ..kernels.objectives import LossSummary, _REDUCTIONS
from ..precision.recipe import exact


def _nonnegative(value, label):
    check(type(value) is float and math.isfinite(value) and value >= 0., f"invalid {label}")
    return value


def _objective(numerator, denominator):
    return numerator / denominator if denominator else 0.


@dataclass(frozen=True, slots=True)
class Summary:
    """The training objective and the ordinary unsmoothed hard-label likelihood.

    Class weights, per-token weights, smoothing and regularization affect
    the training objective. Perplexity uses each active hard label once.
    Ignored labels are excluded from both metrics.
    """

    loss: LossSummary
    hard_nll: float
    reduction: str

    def __post_init__(self):
        select(self.reduction, _REDUCTIONS, "reduction")
        check(isinstance(self.loss, LossSummary), "missing loss summary")
        loss = self.loss
        limit = (1 << 64) - 1
        integer(loss.active, "active rows", 0, limit)
        integer(loss.ignored, "ignored rows", 0, limit - loss.active)
        integer(loss.correct, "correct predictions", 0, loss.active)
        _nonnegative(self.hard_nll, "negative log likelihood")
        for key in ("entropy", "regularization", "sample_weights", "denominator", "objective"):
            _nonnegative(getattr(loss, key), key)
        if not loss.active:
            check(not any((loss.entropy, loss.regularization, loss.sample_weights, self.hard_nll)),
                  "empty objective contains active contributions")
        if self.reduction in ("sum", "none"):
            check(loss.denominator == 1., "summed loss needs a unit denominator")
        elif self.reduction == "mean":
            check(loss.denominator == float(loss.active), "invalid active denominator")
        elif self.reduction == "sample_mean":
            check(loss.denominator == loss.sample_weights, "invalid sample denominator")
        elif not loss.active:
            check(loss.denominator == 0., "empty label mean must have zero denominator")
        expected = _objective(loss.entropy + loss.regularization, loss.denominator)
        check(math.isclose(expected, loss.objective, rel_tol=1.e-12), "inconsistent loss objective")

    @property
    def accuracy(self):
        return self.loss.accuracy

    @property
    def mean_nll(self):
        return self.hard_nll / self.loss.active if self.loss.active else None

    @property
    def bits_per_token(self):
        nats = self.mean_nll
        return None if nats is None else nats / math.log(2.)

    @property
    def perplexity(self):
        nats = self.mean_nll
        if nats is None or nats > math.log(sys.float_info.max):
            return None
        return math.exp(nats)

    def as_record(self):
        return dict(**asdict(self), accuracy=self.accuracy, mean_nll=self.mean_nll,
                    bits_per_token=self.bits_per_token, perplexity=self.perplexity)

    @classmethod
    def merge(cls, summaries):
        """Combine unreduced totals before dividing. Preserve zero-denominator contributions."""
        items = tuple(summaries)
        check(items and all(type(item) is cls for item in items), "expected token summaries")
        reduction = items[0].reduction
        check(all(item.reduction == reduction for item in items), "loss reductions differ")

        def count(name):
            return sum(getattr(item.loss, name) for item in items)

        def total(name):
            return math.fsum(getattr(item.loss, name) for item in items)

        entropy = total("entropy")
        regularization = total("regularization")
        denominator = total("denominator") if reduction not in ("none", "sum") else 1.
        if reduction == "mean":
            denominator = float(count("active"))
        objective = _objective(entropy + regularization, denominator)
        loss = LossSummary(count("active"), count("ignored"), count("correct"),
                           entropy, regularization, total("sample_weights"), denominator, objective)
        return cls(loss, math.fsum(item.hard_nll for item in items), reduction)


class Meter:
    """Bounded validation state for one fixed model and objective configuration."""

    def __init__(self):
        self.reset()

    def reset(self):
        self._summary = None
        self._batches = 0

    @property
    def batches(self):
        return self._batches

    @property
    def summary(self):
        return self._summary

    def update(self, summary):
        check(type(summary) is Summary, "expected an LM summary")
        result = summary if self._summary is None else Summary.merge((self._summary, summary))
        integer(self._batches + 1, "batch count", 1, (1 << 64) - 1)
        self._summary = result
        self._batches += 1
        return result

    def state_dict(self):
        return dict(version=1, batches=self.batches,
                    summary=asdict(self.summary) if self.summary is not None else None)

    def load_state_dict(self, data):
        exact(data, ("version", "batches", "summary"), "validation meter")
        integer(data["version"], "meter version", 1, 1)
        batches = integer(data["batches"], "batch count", 0, (1 << 64) - 1)
        record = data["summary"]
        if not batches:
            check(record is None, "empty meter must have no summary")
            self.reset()
            return
        exact(record, ("loss", "hard_nll", "reduction"), "token statistics")
        exact(record["loss"], tuple(LossSummary.__dataclass_fields__), "loss statistics")
        candidate = Summary(LossSummary(**record["loss"]), record["hard_nll"], record["reduction"])
        self._batches = batches
        self._summary = candidate
