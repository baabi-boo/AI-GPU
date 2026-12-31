# SPDX-License-Identifier: Apache-2.0
"""Time partitioning for native recurrence with explicit differentiable boundaries."""

from __future__ import annotations

from dataclasses import dataclass, replace

import torch

from ..kernels.execution import check, integer
from ..kernels.session import Footprint, ResourceError
from ..nn.base import boolean
from .native import Recurrence, Result


@dataclass(frozen=True, slots=True)
class Window:
    direction: int
    reverse: bool
    first: int
    stop: int
    new_stream: bool

    @property
    def tokens(self):
        return self.stop - self.first

    def select(self, values, carry):
        interval = slice(self.first, self.stop)
        part = slice(self.direction, self.direction + 1)
        result = {}
        for key, value in values.items():
            if key in ("input", "enabled"):
                result[key] = value[:, interval]
            elif key == "reset":
                result[key] = value[part, :, interval]
            elif key != "initial":
                result[key] = value[part]
        if carry is not None:
            result["initial"] = carry
        elif "initial" in values:
            result["initial"] = values["initial"][part]
        return result


@dataclass(frozen=True, slots=True)
class ChunkPlan:
    """Per-request maximum resource use for a full scan or directed pieces."""

    spec: Recurrence
    tokens: int
    size: int
    split: bool
    forward: Footprint
    backward: Footprint | None

    @property
    def calls(self):
        if not self.split:
            return 1
        return self.spec.directions * ((self.tokens + self.size - 1) // self.size)

    @property
    def peak_staging(self):
        return max(self.forward.staging, self.backward.staging if self.backward else 0)

    @property
    def peak_device(self):
        return max(self.forward.device, self.backward.device if self.backward else 0)

    def windows(self):
        """Yield the ordered traversal of a split plan, preserving chronological addresses."""
        check(self.split, "an unsplit scan has no separate direction windows")
        for d in range(self.spec.directions):
            reverse = d == 1 or self.spec.direction == "reverse"
            for step in range(0, self.tokens, self.size):
                end = min(self.tokens, step + self.size)
                if reverse:
                    interval = self.tokens - end, self.tokens - step
                else:
                    interval = step, end
                yield Window(d, reverse, *interval, step == 0)


def _measure(session, scan, size, gradients, split):
    # Even the smallest carried chunk must accept an initial state,
    # and the last chunk may need to propagate the caller's final seed.
    policy = scan.spec
    if split:
        policy = replace(policy, direction="forward", final=True)
        supplied = scan.supplied | {"initial"}
        if gradients and "initial" not in gradients:
            gradients = (*gradients, "initial")
    else:
        supplied = scan.supplied
    part = replace(scan, spec=policy, time=size, supplied=supplied)
    forward = part.estimate(session)
    backward = part.estimate(session, gradients) if gradients else None
    return ChunkPlan(scan.spec, scan.time, size, split, forward, backward)


def _fit(session, scan, maximum, gradients):
    if maximum == scan.time:
        try:
            return _measure(session, scan, maximum, gradients, False)
        except ResourceError:
            pass
    low, high = 1, maximum
    best = None
    while low <= high:
        size = high if high == maximum else (low + high) // 2
        try:
            best = _measure(session, scan, size, gradients, True)
        except ResourceError:
            high = size - 1
        else:
            low = size + 1
    return best


def _run(session, plan, values):
    if not plan.split:
        return plan.spec(session, **values)
    # A separate cast of every tile would also round every shared
    # parameter derivative and each intermediate hidden state.
    inputs = {k: v.float() if v.is_floating_point() else v for k, v in values.items()}
    dtype = values["input"].dtype
    carriers = []
    blocks = []
    directional = []
    carry = None
    for window in plan.windows():
        if window.new_stream:
            carry = None
            blocks = []
        args = window.select(inputs, carry)
        desc = replace(plan.spec, direction="reverse" if window.reverse else "forward", final=True)
        result = desc(session, **args)
        carry = result.final
        blocks.append(result.output)
        complete = window.first == 0 if window.reverse else window.stop == plan.tokens
        if complete:
            if window.reverse:
                blocks.reverse()
            directional.append(torch.cat(blocks, dim=1))
            carriers.append(carry)
    output = torch.cat(directional, dim=2).to(dtype)
    final = torch.cat(carriers, dim=0).to(dtype) if plan.spec.final else None
    return Result(output, final)


@dataclass(frozen=True, slots=True)
class Chunks:
    """Admit each complete request before starting time subdivision.

    Split scans consume FP32 terminal states in traversal order.
    Backpropagation crosses every boundary without detaching the state.
    """

    max_tokens: int | None = None
    allow_recompute: bool = True
    max_calls: int = 4096

    def __post_init__(self):
        if self.max_tokens is not None:
            integer(self.max_tokens, "maximum tokens")
        integer(self.max_calls, "maximum calls")
        boolean(self.allow_recompute, "allow_recompute")

    def _plan(self, session, spec, args, gradients):
        check(isinstance(spec, Recurrence), "expected a Recurrence")
        job, values = spec._bind(**args)
        job.validate(values)
        if gradients is None:
            gradients = tuple(k for k, v in values.items() if torch.is_grad_enabled() and v.requires_grad)
        else:
            gradients = tuple(gradients)
            check(all(name in job.supplied for name in gradients), "missing derivative operand")
        maximum = min(job.time, self.max_tokens or job.time)
        best = _fit(session, job, maximum, gradients)
        if (gradients and not spec.recompute and self.allow_recompute
                and (best is None or best.calls > 1)):
            other = replace(job, spec=replace(spec, recompute=True))
            trial = _fit(session, other, maximum, gradients)
            if trial is not None and (best is None or trial.calls < best.calls):
                best = trial
        if best is None or best.calls > self.max_calls:
            raise ResourceError("recurrent scan exceeds the memory or launch budget")
        return best, values

    def estimate(self, session, spec, input, wi, wh, *, gradients=None, **controls):
        args = dict(input=input, wi=wi, wh=wh, **controls)
        return self._plan(session, spec, args, gradients)[0]

    def __call__(self, session, spec, input, wi, wh, **controls):
        args = dict(input=input, wi=wi, wh=wh, **controls)
        plan, values = self._plan(session, spec, args, None)
        return _run(session, plan, values)
