# SPDX-License-Identifier: Apache-2.0
"""Pairwise sequence objectives driven by B2 hard-label log likelihoods."""

from __future__ import annotations

from dataclasses import dataclass

import torch
import torch.nn.functional as F

from ..kernels.execution import FLOATS, check, dims, integer, scalar, select
from ..nn.base import boolean
from .scores import Scores


@dataclass(frozen=True, slots=True)
class Pairs:
    """Indices in document order. One completion can participate in several comparisons."""

    chosen: tuple[int, ...]
    rejected: tuple[int, ...]

    def __post_init__(self):
        for field in ("chosen", "rejected"):
            ids = getattr(self, field)
            check(type(ids) in (tuple, list) and ids, "expected a nonempty sequence of document indices")
            for value in ids:
                integer(value, "document index", 0)
            object.__setattr__(self, field, tuple(ids))
        check(len(self.chosen) == len(self.rejected), "comparison index counts differ")
        check(all(a != b for a, b in zip(self.chosen, self.rejected, strict=True)),
              "a document cannot be compared to itself")

    @classmethod
    def interleaved(cls, count):
        integer(count, "pair count", 1, 1 << 31)
        return cls(tuple(range(0, 2 * count, 2)), tuple(range(1, 2 * count, 2)))

    def _indices(self, size, device):
        check(max(self.chosen) < size and max(self.rejected) < size,
              "comparison index outside the document batch")
        return (torch.tensor(self.chosen, device=device, dtype=torch.long),
                torch.tensor(self.rejected, device=device, dtype=torch.long))

    def __len__(self):
        return len(self.chosen)


@dataclass(frozen=True, slots=True, eq=False)
class Comparison:
    loss: torch.Tensor
    chosen_reward: torch.Tensor
    rejected_reward: torch.Tensor
    margin: torch.Tensor
    wins: int

    @property
    def accuracy(self):
        return self.wins / self.margin.numel()


def _values(scores, chosen, rejected, average):
    check(isinstance(scores, Scores), "expected per-document Scores")
    check(dims(scores.total, "sequence totals", maximum=1) == dims(scores.count, "score count")
          and scores.total.dtype in FLOATS and scores.count.dtype == torch.long
          and scores.total.device == scores.count.device == chosen.device, "invalid sequence scores")
    selected = torch.cat((chosen, rejected))
    check(bool(scores.count.index_select(0, selected).gt(0).all()),
          "a compared completion has no active tokens")
    data = scores.mean if average else scores.total
    result = data.index_select(0, selected).float()
    check(bool(result.isfinite().all()), "nonfinite completion scores")
    return result.chunk(2)


@dataclass(frozen=True, slots=True)
class Preference:
    """Direct preference optimization, IPO squared error or a unit-margin hinge.

    Reference scores are fixed. By default sum log probabilities over
    continuations. Select averaging explicitly when using length-normalized
    scores. The reference-free mode compares to equal reference odds.
    """

    beta: float = .1
    kind: str = "sigmoid"
    smoothing: float = 0.
    average: bool = False
    reference_free: bool = False
    reduction: str = "mean"

    def __post_init__(self):
        select(self.kind, ("sigmoid", "hinge", "ipo"), "preference criterion")
        select(self.reduction, ("none", "sum", "mean"), "preference reduction")
        boolean(self.average, "average")
        boolean(self.reference_free, "reference_free")
        object.__setattr__(self, "beta", scalar(self.beta, "beta", low=2.**-149))
        object.__setattr__(self, "smoothing", scalar(self.smoothing, "smoothing", low=0., high=.5))
        check(not self.smoothing or self.kind == "sigmoid", "smoothing applies only to sigmoid loss")

    def compare(self, scores, pairs, reference=None, *, weights=None):
        check(isinstance(scores, Scores) and isinstance(pairs, Pairs), "expected Scores and Pairs")
        check((reference is None) == self.reference_free, "reference presence differs from objective")
        chosen, rejected = pairs._indices(scores.documents, scores.total.device)
        positive, negative = _values(scores, chosen, rejected, self.average)
        if reference is not None:
            check(isinstance(reference, Scores) and not reference.total.requires_grad
                  and not reference.tokens.requires_grad, "reference scores must be detached")
            check(reference.count.device == scores.count.device
                  and torch.equal(reference.count, scores.count), "reference completion counts differ")
            first, second = _values(reference, chosen, rejected, self.average)
            positive = positive - first
            negative = negative - second
        delta = positive - negative
        margin = self.beta * delta
        if self.kind == "sigmoid":
            losses = -(1. - self.smoothing) * F.logsigmoid(margin)
            if self.smoothing:
                losses = losses - self.smoothing * F.logsigmoid(-margin)
        elif self.kind == "ipo":
            losses = (delta - .5 / self.beta).square()
        else:
            losses = torch.relu(1. - margin)
        if weights is not None:
            check(dims(weights, "pair weights") == (len(pairs),) and weights.dtype in FLOATS
                  and weights.device == margin.device and not weights.requires_grad,
                  "pair weights must be a fixed floating vector")
            check(bool((weights.isfinite() & (weights >= 0.)).all()), "invalid pair weight")
            losses = losses * weights.float()
        if self.reduction == "sum":
            loss = losses.sum()
        elif self.reduction == "mean":
            if weights is None:
                loss = losses.mean()
            else:
                denominator = weights.float().sum()
                check(bool(denominator.isfinite().item()), "pair weight denominator overflow")
                loss = losses.sum() / denominator if denominator.item() else losses.sum() * 0.
        else:
            loss = losses
        first = positive.detach() * self.beta
        second = negative.detach() * self.beta
        if not all(bool(t.isfinite().all()) for t in (first, second, margin, loss)):
            raise FloatingPointError("nonfinite pairwise objective")
        return Comparison(loss, first, second, margin.detach(), int(margin.detach().gt(0).sum()))

    def __call__(self, scores, pairs, reference=None, *, weights=None):
        return self.compare(scores, pairs, reference, weights=weights).loss
