# SPDX-License-Identifier: Apache-2.0
"""Budgeted token subdivision for feed-forward layers and their gradients."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

import torch

from ..kernels.execution import check, integer
from ..kernels.session import Footprint, ResourceError
from .native import FeedForward


_ROWS = frozenset(("input", "residual", "enabled", "hidden_keep", "output_keep"))


@dataclass(frozen=True, slots=True)
class Tile:
    rows: int
    forward: Footprint
    backward: Footprint | None

    @property
    def staging(self):
        return max(self.forward.staging, self.backward.staging if self.backward else 0)

    @property
    def device(self):
        return max(self.forward.device, self.backward.device if self.backward else 0)


@dataclass(frozen=True, slots=True)
class Plan:
    tokens: int
    full: Tile
    tail: Tile | None
    checkpoint: bool

    @property
    def calls(self):
        return (self.tokens + self.full.rows - 1) // self.full.rows

    @property
    def forward_input_bytes(self):
        """Bytes of input and mask copies staged across a complete forward."""
        last = self.tail.forward.inputs if self.tail else 0
        return self.full.forward.inputs * (self.tokens // self.full.rows) + last

    @property
    def peak_staging(self):
        return max(self.full.staging, self.tail.staging if self.tail else 0)

    @property
    def peak_device(self):
        return max(self.full.device, self.tail.device if self.tail else 0)

    def slices(self):
        n = self.full.rows
        for start in range(0, self.tokens, n):
            yield slice(start, min(start + n, self.tokens))


def _measure(session, job, rows, gradients):
    subjob = replace(job, shape=(rows, job.shape[-1]))
    forward = subjob.estimate(session)
    backward = subjob.estimate(session, gradients) if gradients else None
    return Tile(rows, forward, backward)


def _fit(session, job, maximum, gradients):
    # For a fixed FFN descriptor the workspace is the sum of per-row
    # matrices and shared weights. Reducing rows cannot increase it.
    low = 0
    high = maximum
    best = None
    while low < high:
        rows = high if best is None and high == maximum else (low + high + 1) // 2
        try:
            tile = _measure(session, job, rows, gradients)
        except ResourceError:
            high = rows - 1
        else:
            low = rows
            best = tile
    if best is None:
        return None
    tokens = math.prod(job.shape[:-1])
    remainder = tokens % best.rows
    tail = _measure(session, job, remainder, gradients) if remainder else None
    return Plan(tokens, best, tail, job.operator.checkpoint)


def _flatten(values, job):
    tokens = math.prod(job.shape[:-1])
    views = {}
    for key, tensor in values.items():
        if key in _ROWS:
            views[key] = tensor.reshape(tokens) if key == "enabled" else tensor.reshape(tokens, -1)
        elif torch.is_grad_enabled() and tensor.requires_grad:
            # Narrow once after summing shared derivatives. Independent
            # FP16 tile gradients can overflow before cancellation.
            views[key] = tensor.float()
        else:
            views[key] = tensor
    return views


@dataclass(frozen=True, slots=True)
class Partition:
    """Maximize admitted rows. Prefer retaining hidden slopes on equal launch counts."""

    max_tokens: int | None = None
    allow_recompute: bool = True

    def __post_init__(self):
        if self.max_tokens is not None:
            integer(self.max_tokens, "maximum tile tokens")
        check(type(self.allow_recompute) is bool, "allow_recompute must be boolean")

    def _plan(self, session, spec, input, gate, down, up, gradients, options):
        check(isinstance(spec, FeedForward), "expected a FeedForward operator")
        job, values = spec._bind(input, gate, down, up, **options)
        job.validate(values)
        if gradients is None:
            gradients = tuple(k for k, v in values.items() if v.requires_grad and torch.is_grad_enabled())
        else:
            gradients = tuple(gradients)
        tokens = math.prod(job.shape[:-1])
        maximum = min(tokens, self.max_tokens or tokens)
        best = _fit(session, job, maximum, gradients)
        if gradients and self.allow_recompute and not spec.checkpoint and (
                best is None or best.full.rows < maximum):
            alternate = replace(job, operator=replace(spec, checkpoint=True))
            attempt = _fit(session, alternate, maximum, gradients)
            if attempt is not None and (best is None or attempt.calls < best.calls):
                best = attempt
                job = alternate
        if best is None:
            raise ResourceError("a single feed-forward row exceeds the session budget")
        return best, job, values

    def estimate(self, session, spec, input, gate, down, up=None, *, gradients=None, **options):
        plan, _, _ = self._plan(session, spec, input, gate, down, up, gradients, options)
        return plan

    def __call__(self, session, spec, input, gate, down, up=None, **options):
        plan, job, values = self._plan(session, spec, input, gate, down, up, None, options)
        if plan.calls == 1:
            return job.apply(session, values).output
        views = _flatten(values, job)
        pieces = []
        for span in plan.slices():
            sliced = {key: value[span] if key in _ROWS else value for key, value in views.items()}
            part = replace(job, shape=(span.stop - span.start, job.shape[-1]))
            pieces.append(part.apply(session, sliced).output)
        return torch.cat(pieces).reshape(*job.shape[:-1], job.output)
