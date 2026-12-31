# SPDX-License-Identifier: Apache-2.0
"""Sequence likelihoods over dense or document-packed model activations."""

from __future__ import annotations

from dataclasses import dataclass, replace

import torch

from ..kernels.execution import MAX_U32, check, dims, integer
from ..nn.base import boolean
from ..qkv.documents import Documents
from .head import Head


def _prefix_sum(tokens, docs):
    # Per-document sums avoid cancellation between a long prompt and
    # a short response that can occur with a batch-wide cumulative sum.
    parts = docs.split(tokens)
    check(parts, "sequence scores need at least one document")
    return torch.stack([part.sum() for part in parts])


@dataclass(frozen=True, slots=True, eq=False)
class Scores:
    """Differentiable log-probabilities in original document order."""

    tokens: torch.Tensor
    total: torch.Tensor
    count: torch.Tensor

    @property
    def mean(self):
        """Return zero for empty documents. Use count to distinguish them."""
        return self.total / self.count.clamp_min(1).float()

    @property
    def documents(self):
        return self.total.numel()

    def detached(self):
        return Scores(self.tokens.detach(), self.total.detach(), self.count.detach())


def continuation_labels(tokens, documents, prompt_lengths, *, ignore_index=-100):
    """Build next-token labels that count only continuation tokens.

    A prompt of length P admits the target at P, predicted by the
    activation at P−1. With no prompt the first document token is still
    unscorable without a preceding token. Insert a BOS token explicitly
    if the full document should be scored.
    """
    check(isinstance(documents, Documents), "expected packed document lengths")
    check(type(prompt_lengths) in (list, tuple) and len(prompt_lengths) == documents.count,
          "provide one prompt length per document")
    labels = documents.labels(tokens, ignore=ignore_index)
    for length, (batch, start, _, segment) in zip(prompt_lengths, documents.spans(), strict=True):
        integer(length, "prompt length", 0, segment.length)
        if length > 1:
            labels[batch, start:start + length - 1] = ignore_index
    return labels


def score(head, input, labels, *, documents=None, mask=None, require_tokens=False):
    """Score aligned labels using the head's scale, cap and ignore index.

    The loss here excludes smoothing, z penalty, class and sample
    weights, even if those are enabled for the training objective.
    Without a document layout, each batch row is one sequence. Supply a
    boolean mask to select a response span or other subset of targets.
    """
    check(isinstance(head, Head), "expected a vocabulary Head")
    boolean(require_tokens, "require_tokens")
    batches, time, width = dims(input, "sequence states", minimum=3, maximum=3)
    check(width == head.width, "head width differs from hidden states")
    check(dims(labels, "sequence labels") == (batches, time) and labels.device == input.device
          and labels.dtype in (torch.long, torch.int32), "labels must be aligned integer IDs")
    if documents is not None:
        check(isinstance(documents, Documents) and documents.shape == (batches, time),
              "document shape differs from input")
        enabled = documents.enabled(device=input.device)
    else:
        enabled = torch.ones_like(labels, dtype=torch.bool)
    if mask is not None:
        check(dims(mask, "selection") == (batches, time)
              and mask.device == labels.device and mask.dtype == torch.bool, "invalid score mask")
        enabled = enabled & mask
    spec = head.objective
    criterion = spec.criterion
    # Widen first. A signed operator comparing an int32 label to an
    # arbitrary int64 sentinel can otherwise wrap the sentinel.
    target = labels.long()
    if criterion.ignore_index is not None:
        enabled = enabled & target.ne(criterion.ignore_index)
    if documents is None:
        count = enabled.sum(1)
    else:
        count = _prefix_sum(enabled, documents)
    if require_tokens:
        check(bool(count.gt(0).all()), "one or more documents have no scored tokens")
    # Pick a sentinel outside the legal label interval. Check active
    # labels explicitly so an invalid user label cannot match it.
    observed = target.masked_fill(~enabled, 0)
    check(int(observed.min()) >= 0 and int(observed.max()) < head.vocabulary,
          "selected label lies outside the vocabulary")
    target = observed.masked_fill(~enabled, MAX_U32)
    clean = replace(criterion, reduction="none", ignore_index=MAX_U32, smoothing=0., z_loss=0.)
    objective = replace(spec, criterion=clean)
    if head.partition is None:
        loss = objective(head.session, input, head.weight, target, head.bias)
    else:
        loss = head.partition(head.session, objective, input, head.weight, target, head.bias)
    tokens = -loss
    total = tokens.sum(1) if documents is None else _prefix_sum(tokens, documents)
    if not bool(total.isfinite().all()):
        raise FloatingPointError("sequence log probability exceeds FP32 range")
    return Scores(tokens, total, count)
