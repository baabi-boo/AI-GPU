# SPDX-License-Identifier: Apache-2.0
"""Plan sample-rate crops within native staging and device limits."""

from __future__ import annotations

from dataclasses import dataclass, replace

import torch

from ..kernels.execution import check, dims, integer
from ..kernels.session import Footprint, ResourceError, Session
from ..nn.base import boolean
from .resample import OutputRange, Resample


@dataclass(frozen=True, slots=True)
class Cost:
    forward: Footprint
    backward: Footprint | None

    @property
    def staging(self):
        return max(self.forward.staging, self.backward.staging if self.backward else 0)

    @property
    def device(self):
        return max(self.forward.device, self.backward.device if self.backward else 0)

    @property
    def transfers(self):
        result = self.forward.inputs + self.forward.outputs
        if self.backward is not None:
            result += self.backward.inputs + self.backward.outputs
        return result


@dataclass(frozen=True, slots=True)
class Plan:
    """Full-width and terminal crop costs for one input signature."""

    spec: Resample
    samples: int
    maximum: int
    full: Cost
    last: Cost | None

    @property
    def outputs(self):
        return self.spec.output_size(self.samples)

    @property
    def crops(self):
        return (self.outputs + self.maximum - 1) // self.maximum

    @property
    def calls(self):
        return self.crops * (1 + int(self.full.backward is not None))

    @property
    def transfers(self):
        return ((self.crops - int(self.last is not None)) * self.full.transfers
                + (self.last.transfers if self.last else 0))

    def portions(self):
        return self.spec.portions(self.samples, self.maximum)


def _cost(session, spec, x, lengths, controls, gradients, portion):
    forward = spec.estimate(session, x, lengths, portion=portion, gradients=(), **controls)
    backward = None
    if gradients:
        backward = spec.estimate(session, x, lengths, portion=portion, gradients=gradients, **controls)
    return Cost(forward, backward)


def _admissible(job, session, gradients):
    """Bound probes before converting the unbounded products to native sizes.

    The one-sample job fixes all extents except the output, upstream
    and phase count. Backward contains the forward result and covers
    its storage as well. The native plan remains authoritative.
    """
    read, write = job.volumes(gradients)
    params = sum(key in gradients for key in ("rolloff", "beta", "delays"))
    delays = "delays" in job.supplied
    tables = job.batch if delays else 1
    taps = 2 * (job.spec.radius + int(delays))
    table_bytes = 8 * tables * taps * (1 + params) if job.spec.table else 0
    channels = job.batch * job.channels
    sums = job.samples if "input" in gradients else 0
    # Both transpose and parameter accumulators store a compensated
    # pair of doubles. The scalar overrides travel by value.
    fixed = 16 * channels * (sums + params)
    scalars = 4 * len(job.supplied.intersection(("rolloff", "beta")))
    host = session.backend == "host"
    limits = session.budget

    def fits(count):
        extra = (count - 1) * channels * 4
        inputs = read + (extra if gradients else 0)
        outputs = write + extra
        work = fixed + min(job.spec.up, count) * table_bytes
        staging = inputs + 2 * outputs + (work if host else 0)
        device = 0 if host else inputs - scalars + outputs + work
        return staging <= limits.staging_bytes and device <= limits.device_bytes

    return fits


def _fit(session, spec, x, lengths, controls, gradients, maximum):
    job, values = spec._bind(x, lengths, portion=OutputRange(0, 1), **controls)
    job.validate(values)
    fits = _admissible(job, session, gradients)
    total = spec.output_size(x.shape[2])
    low, high = 1, min(maximum, total)
    largest = None
    cost = None
    # Output extent, polyphase storage and upstream copies are
    # monotone in crop size. A late first index changes only phase.
    while low <= high:
        n = high if largest is None and high == min(maximum, total) else (low + high) // 2
        if not fits(n):
            high = n - 1
            continue
        try:
            estimate = _cost(session, spec, x, lengths, controls, gradients, OutputRange(0, n))
        except ResourceError:
            high = n - 1
            continue
        largest, cost = n, estimate
        low = n + 1
    if not largest:
        return None
    suffix = total % largest
    last = None
    if suffix:
        last = _cost(session, spec, x, lengths, controls, gradients, OutputRange(total - suffix, suffix))
    return Plan(spec, x.shape[2], largest, cost, last)


@dataclass(frozen=True, slots=True)
class Conversion:
    """Choose large output crops, optionally falling back to on-demand weights."""

    spec: Resample
    maximum: int = 1 << 24
    max_crops: int = 65536
    allow_direct: bool = True

    def __post_init__(self):
        check(isinstance(self.spec, Resample), "expected a sample-rate specification")
        integer(self.maximum, "maximum output width")
        integer(self.max_crops, "maximum crop count")
        boolean(self.allow_direct, "allow_direct")

    def plan(self, session, input, lengths=None, *, delays=None, rolloff=None, beta=None):
        """Preflight both directions without running a kernel or materializing a crop."""
        check(isinstance(session, Session) and not session.closed, "expected an open kernel session")
        dims(input, "signal", minimum=3, maximum=3)
        controls = dict(delays=delays, rolloff=rolloff, beta=beta)
        grads = ()
        if torch.is_grad_enabled():
            supplied = dict(input=input, **controls)
            grads = tuple(k for k, v in supplied.items() if isinstance(v, torch.Tensor) and v.requires_grad)
        choice = _fit(session, self.spec, input, lengths, controls, grads, self.maximum)
        if self.spec.table and self.allow_direct and (choice is None or choice.crops > 1):
            direct = _fit(session, replace(self.spec, table=False), input, lengths, controls, grads, self.maximum)
            if direct and (choice is None or direct.crops < choice.crops):
                choice = direct
        if choice is None:
            raise ResourceError("a single output sample and the full input exceed the session limits")
        if choice.crops > self.max_crops:
            raise ResourceError(f"request needs {choice.crops} crops, limit {self.max_crops}")
        return choice

    def blocks(self, session, input, lengths=None, *, delays=None, rolloff=None, beta=None):
        controls = dict(delays=delays, rolloff=rolloff, beta=beta)
        plan = self.plan(session, input, lengths, **controls)
        yield from plan.spec.blocks(session, input, plan.maximum, lengths, **controls)

    def __call__(self, session, input, lengths=None, *, delays=None, rolloff=None, beta=None):
        blocks = self.blocks(session, input, lengths, delays=delays, rolloff=rolloff, beta=beta)
        values = [y for _, y in blocks]
        return values[0] if len(values) == 1 else torch.cat(values, dim=2)
