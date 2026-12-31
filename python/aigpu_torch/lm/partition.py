# SPDX-License-Identifier: Apache-2.0
"""Memory-aware subdivision of language-model heads along the token axis."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

import torch

from ..kernels.execution import Port, check, integer, require
from ..kernels.objectives import _labels
from ..kernels.session import ResourceError
from .native import Diagnostics, Evaluation, Memory, Objective
from .stats import Summary


@dataclass(frozen=True, slots=True)
class Plan:
    """One chunk width and one upper bound on tokens per native call."""

    tokens: int
    tile: int
    full: Memory
    tail: Memory | None

    @property
    def chunk(self):
        return self.full.chunk

    @property
    def calls(self):
        return (self.tokens + self.tile - 1) // self.tile

    @property
    def peak_staging(self):
        return max(self.full.peak_staging, self.tail.peak_staging if self.tail else 0)

    @property
    def peak_device(self):
        return max(self.full.peak_device, self.tail.peak_device if self.tail else 0)

    def slices(self):
        for first in range(0, self.tokens, self.tile):
            yield slice(first, min(first + self.tile, self.tokens))


def _resize(job, rows, spec):
    inputs = dict(job.inputs)
    inputs["input"] = Port((rows, inputs["weight"].shape[1]))
    inputs["labels"] = replace(inputs["labels"], shape=(rows,))
    if "sample_weights" in inputs:
        inputs["sample_weights"] = Port((rows,), differentiable=False)
    outputs = dict(loss=Port((rows,) if spec.reduction == "none" else ()))
    reports = {k: replace(port, shape=(rows, inputs["weight"].shape[0]) if k == "logits"
                           else (rows,)) for k, port in job.reports.items()}
    return replace(job, inputs=inputs, outputs=outputs, spec=spec, reports=reports)


def _measure(session, job, rows, spec, gradients):
    batch = _resize(job, rows, spec)
    classes = batch.inputs["weight"].shape[0]
    try:
        forward = batch.estimate(session)
        backward = batch.estimate(session, gradients) if gradients else None
    except ResourceError:
        return None
    width, blocks = spec.chunks(classes)
    return Memory(width, blocks, forward, backward, 4 * rows * classes)


def _fit(session, job, spec, gradients, limit):
    """Largest admitted token tile at a fixed vocabulary width.

    For a fixed chunk and derivative set, every allocation in the
    native layout is nondecreasing in the row count. A separate tail
    estimate checks the final irregular shape before the first launch.
    """
    tokens = job.inputs["labels"].elements
    largest = min(tokens, limit)
    full = _measure(session, job, largest, spec, gradients)
    if full is None:
        low, high = 0, largest
        while high - low > 1:
            mid = (low + high) // 2
            candidate = _measure(session, job, mid, spec, gradients)
            if candidate is None:
                high = mid
            else:
                full = candidate
                low = mid
        if full is None:
            return None
        largest = low
    remainder = tokens % largest
    tail = None
    if remainder:
        tail = _measure(session, job, remainder, spec, gradients)
        require(tail is not None, "a smaller language-model tile unexpectedly exceeded the budget")
    return Plan(tokens, largest, full, tail)


def _score(plan):
    return plan.calls, plan.full.blocks, plan.peak_device, plan.peak_staging


def _denominator(spec, values, total):
    reduction = spec.reduction
    if reduction in ("sum", "none"):
        return 1.
    if reduction == "mean":
        return float(total.active)
    if reduction == "sample_mean":
        return total.sample_weights
    if "class_weights" not in values:
        return total.sample_weights
    # Hard-label weights define the mean even when the training objective
    # also includes smoothing or a partition penalty. Compute it once.
    labels = values["labels"].detach().to(device="cpu", dtype=torch.long, copy=True)
    mapped = _labels(labels, values["weight"].shape[0], spec.criterion.ignore_index).long()
    active = mapped < values["weight"].shape[0]
    valid = mapped[active]
    classes = values["class_weights"].detach().to(device="cpu", dtype=torch.float64)
    weights = classes[valid]
    if "sample_weights" in values:
        samples = values["sample_weights"].detach().to(device="cpu", dtype=torch.float64)
        weights = weights * samples[active]
    return math.fsum(weights.tolist())


def _aggregate(results, values, objective):
    combined = Summary.merge(item.summary for item in results)
    totals = combined.loss
    denominator = _denominator(objective, values, totals)
    value = (totals.entropy + totals.regularization) / denominator if denominator else 0.
    summary = Summary(replace(totals, denominator=denominator, objective=value),
                      combined.hard_nll, objective.reduction)
    leading = tuple(values["labels"].shape)
    parts = [item.loss for item in results]
    if objective.reduction == "none":
        loss = torch.cat(parts).reshape(leading)
    else:
        # Accumulate the rounded scalar output of each call in double.
        # The sum remains differentiable, including a zero denominator.
        numerator = torch.stack(parts).to(device="cpu", dtype=torch.float64).sum()
        normalized = numerator / denominator if denominator else numerator * 0.
        loss = normalized.to(device=parts[0].device, dtype=torch.float32)
        if not bool(loss.isfinite().item()):
            raise FloatingPointError("partitioned objective exceeds FP32 range")

    def merge(name):
        items = [getattr(item.diagnostics, name) for item in results]
        if items[0] is None:
            return None
        return torch.cat(items).reshape((*leading, *items[0].shape[1:]))

    return Evaluation(loss, summary, Diagnostics(merge("logits"), merge("prediction"),
                                                 merge("log_partition")))


@dataclass(frozen=True, slots=True)
class Partition:
    """Choose a token tile under the session's staging and device limits.

    A specified objective chunk is fixed. For automatic chunking, try
    only the configured widths and the native default. Choose the fewest
    token calls, then fewest vocabulary blocks and least peak storage.
    The planner ranks memory estimates without measuring runtime.
    """

    max_tokens: int | None = None
    candidates: tuple[int, ...] = (128, 64, 32, 16, 8, 4, 2, 1)

    def __post_init__(self):
        if self.max_tokens is not None:
            integer(self.max_tokens, "maximum token tile")
        check(type(self.candidates) in (tuple, list) and len(self.candidates) <= 32,
              "expected up to 32 vocabulary chunk candidates")
        for width in self.candidates:
            integer(width, "chunk candidate")
        object.__setattr__(self, "candidates", tuple(dict.fromkeys(self.candidates)))

    def _plan(self, session, objective, input, weight, labels, bias, gradients, options):
        check(isinstance(objective, Objective), "expected a language model Objective")
        job, values = objective._job(input, weight, labels, bias, **options)
        job.validate(values)
        if gradients is None:
            gradients = (k for k, v in values.items() if torch.is_grad_enabled() and v.requires_grad)
        required = tuple(gradients)
        classes = weight.shape[0]
        chunk, _ = objective.chunks(classes)
        candidates = [chunk]
        if not objective.chunk:
            candidates.extend(n for n in self.candidates if n <= classes and n != chunk)
        upper = self.max_tokens or labels.numel()
        best = None
        for choice in candidates:
            spec = replace(objective, chunk=choice)
            plan = _fit(session, job, spec, required, upper)
            if plan is not None and (best is None or _score(plan) < _score(best)):
                best = plan
        if best is None:
            raise ResourceError("no tested chunk can admit one vocabulary row within the session budget")
        return best, values

    def estimate(self, session, objective, input, weight, labels, bias=None, *, gradients=None, **options):
        plan, _ = self._plan(session, objective, input, weight, labels, bias, gradients, options)
        return plan

    def classify(self, session, objective, input, weight, labels, bias=None, **options):
        """Run vocabulary and token tiles without a dense score matrix by default.

        Normalized reductions combine the sum numerators with a single
        denominator over all samples. Each native token partition must
        therefore have a representable FP32 sum. Optional diagnostics are
        concatenated on the host, outside the per-launch resource budget.
        """
        plan, values = self._plan(session, objective, input, weight, labels, bias, None, options)
        op = replace(objective, chunk=plan.chunk)
        if plan.calls == 1:
            return op.classify(session, input, weight, labels, bias, **options)
        if op.reduction != "none":
            op = op.with_reduction("sum")
        # Share a single widening edge across all token tiles. Otherwise
        # autograd narrows each partial separately, possibly overflowing
        # before contributions from other tiles can cancel.
        if weight.requires_grad and torch.is_grad_enabled():
            weight = weight.float()
        if bias is not None and bias.requires_grad and torch.is_grad_enabled():
            bias = bias.float()
        hidden = input.reshape(-1, weight.shape[1])
        target = labels.reshape(-1)
        samples = options.pop("sample_weights", None)
        if samples is not None:
            samples = samples.reshape(-1)
        pieces = []
        for span in plan.slices():
            gains = samples[span] if samples is not None else None
            pieces.append(op.classify(session, hidden[span], weight, target[span], bias,
                                      sample_weights=gains, **options))
        return _aggregate(pieces, values, objective)

    def __call__(self, session, objective, input, weight, labels, bias=None, **options):
        return self.classify(session, objective, input, weight, labels, bias, **options).loss
