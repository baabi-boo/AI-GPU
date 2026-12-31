# SPDX-License-Identifier: Apache-2.0
"""Split recurrent work while preserving state dependencies and document isolation."""

from __future__ import annotations

from dataclasses import dataclass, replace

import torch

from ..kernels.execution import BinaryPort, check, integer
from ..kernels.session import Footprint, ResourceError
from ..nn.base import boolean
from ..qkv import Documents
from .causal import Causal
from .delta import Delta
from .scan import Scan
from .shared import Result


@dataclass(frozen=True, slots=True, eq=False)
class Boundaries:
    """Mask inactive tokens and restart each document independently."""

    enabled: torch.Tensor
    reset: torch.Tensor

    def validate(self, shape, device):
        control = BinaryPort(shape)
        control.check(self.enabled, "enabled", device)
        control.check(self.reset, "reset", device)

    def span(self, start, stop):
        check(isinstance(self.enabled, torch.Tensor) and self.enabled.ndim == 2,
              "enabled must be a two-dimensional tensor")
        self.validate(tuple(self.enabled.shape), self.enabled.device)
        integer(start, "first step", 0)
        integer(stop, "last step", start + 1, self.enabled.size(1))
        return Boundaries(self.enabled[:, start:stop], self.reset[:, start:stop])

    @classmethod
    def packed(cls, documents, *, device=None, carry_first=False):
        check(isinstance(documents, Documents), "expected a document partition")
        boolean(carry_first, "carry first document")
        enabled = documents.enabled(device=device)
        reset = torch.zeros(documents.shape, dtype=torch.bool, device="cpu")
        for row, start, _, _ in documents.spans():
            if start or not carry_first:
                reset[row, start] = True
        return cls(enabled, reset.to(enabled.device))

    def operands(self):
        return dict(enabled=self.enabled, reset=self.reset)


@dataclass(frozen=True, slots=True)
class Window:
    """One distinct invocation shape and its admitted memory requirement."""

    tokens: int
    initial: bool
    final: bool
    forward: Footprint
    backward: Footprint | None

    @property
    def peak_staging(self):
        return max(self.forward.staging, self.backward.staging if self.backward else 0)

    @property
    def peak_device(self):
        return max(self.forward.device, self.backward.device if self.backward else 0)


@dataclass(frozen=True, slots=True)
class Schedule:
    """At most three distinct jobs are required by a contiguous time schedule."""

    tokens: int
    width: int
    first: Window
    body: Window | None
    last: Window | None

    @property
    def calls(self):
        return (self.tokens + self.width - 1) // self.width

    @property
    def windows(self):
        return tuple(item for item in (self.first, self.body, self.last) if item is not None)

    @property
    def peak_device(self):
        return max(item.peak_device for item in self.windows)

    @property
    def peak_staging(self):
        return max(item.peak_staging for item in self.windows)

    def parts(self):
        for i, start in enumerate(range(0, self.tokens, self.width)):
            if i == 0:
                item = self.first
            elif i + 1 == self.calls:
                item = self.last
            else:
                item = self.body
            yield slice(start, start + item.tokens), item


def _part(job, count, initial, final):
    keys = job.supplied | {"initial"} if initial else job.supplied - {"initial"}
    return replace(job, tokens=count, supplied=keys, final=final)


def _measure(session, job, count, gradients, initial, final):
    piece = _part(job, count, initial, final)
    forward = piece.estimate(session)
    pullback = piece.estimate(session, gradients) if gradients else None
    return Window(count, initial, final, forward, pullback)


def _schedule(session, job, width, gradients, detach):
    batch = job.tokens
    steps = (batch + width - 1) // width
    carry = job.state_shape[-1] != 0
    first = _measure(session, job, width, gradients, "initial" in job.supplied,
                     carry if steps > 1 else job.final)
    if steps == 1:
        return Schedule(batch, width, first, None, None)
    # A carried value acquires history even if the initial input was
    # constant. Reserve a derivative for it on every subsequent window.
    following = tuple(key for key in gradients if key != "initial")
    if gradients and carry and not detach:
        following += ("initial",)
    body = None
    if steps > 2:
        body = _measure(session, job, width, following, carry, carry)
    last = _measure(session, job, batch - (steps - 1) * width, following, carry, job.final)
    return Schedule(batch, width, first, body, last)


def _split(values, job):
    dynamic = job.sequence_keys
    result = {}
    for key, tensor in values.items():
        if key not in dynamic and key != "initial" and tensor.requires_grad and torch.is_grad_enabled():
            result[key] = tensor.float()
        else:
            result[key] = tensor
    return result


@dataclass(frozen=True, slots=True)
class Stream:
    """Admit the forward and pullback for every distinct time-window shape.

    Detach cuts gradient propagation at each internal chunk boundary.
    The caller's explicit initial state remains differentiable in the
    first chunk. The returned terminal state belongs to the last chunk.
    """

    max_tokens: int | None = None
    detach: bool = False
    adaptive: bool = True

    def __post_init__(self):
        if self.max_tokens is not None:
            integer(self.max_tokens, "maximum stream width")
        boolean(self.detach, "detach state")
        boolean(self.adaptive, "adaptive window")

    def _plan(self, session, op, args, options, gradients):
        check(type(op) in (Scan, Causal, Delta), "only native sequence operators can use streaming")
        job, values = op._bind(*args, **options)
        job.validate(values)
        if gradients is None:
            gradients = tuple(k for k, value in values.items() if value.requires_grad and torch.is_grad_enabled())
        else:
            gradients = tuple(gradients)
        width = min(self.max_tokens or job.tokens, job.tokens)
        # Initial and final state traffic can make a very short two-part
        # launch cheaper than a three-part launch. Probe the requested
        # width first, then shrink geometrically instead of assuming
        # strict monotonicity through this discontinuity.
        while True:
            try:
                plan = _schedule(session, job, width, gradients, self.detach)
            except ResourceError:
                if not self.adaptive or width == 1:
                    raise
                width = (width + 1) // 2
            else:
                return job, values, plan

    def estimate(self, session, op, *args, gradients=None, **options):
        _, _, plan = self._plan(session, op, args, options, gradients)
        return plan

    def __call__(self, session, op, *args, **options):
        job, values, plan = self._plan(session, op, args, options, None)
        if plan.calls == 1:
            return job.run(session, values)
        sources = _split(values, job)
        keys = job.sequence_keys
        state = sources.pop("initial", None)
        outputs = []
        for span, window in plan.parts():
            inputs = {name: x[:, span] if name in keys else x for name, x in sources.items()}
            if window.initial:
                inputs["initial"] = state
            section = _part(job, window.tokens, window.initial, window.final)
            result = section.run(session, inputs)
            outputs.append(result.output)
            state = result.final
            if self.detach and span.stop < plan.tokens and state is not None:
                state = state.detach()
        return Result(torch.cat(outputs, dim=1), state)
