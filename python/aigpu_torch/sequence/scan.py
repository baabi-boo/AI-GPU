# SPDX-License-Identifier: Apache-2.0
"""Selective diagonal state-space recurrence over grouped variable or fixed projections."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
import math

from ..kernels.batch import Interface
from ..kernels.execution import F32, U32, active, check, dims, integer, scalar
from ..nn.base import boolean
from .shared import SequenceJob, counts, fields, same_steps, time_shape


_KEYS = ("input", "delta", "a", "b", "c", "skip", "bias", "gate", "initial")
_REQUIRED = frozenset(_KEYS[:5])
_TAPE = frozenset(("a", "delta", "bias"))


class _Shape(ct.Structure):
    _fields_ = [(key, U32) for key in (
        "batches", "tokens", "channels", "states", "heads", "groups",
        "optional", "gradients", "controls", "checkpoint",
    )] + [("minimum", F32), ("maximum", F32)]


class _Sizes(ct.Structure):
    _fields_ = counts(len(_KEYS))


class _Arrays(ct.Structure):
    _fields_ = fields(len(_KEYS))


def _coefficient(value, key, channels):
    shape = dims(value, key, minimum=2, maximum=4)
    if len(shape) == 2:
        check(shape[0] == channels, f"fixed {key} must contain one row per channel")
        return None, shape[-1]
    check(len(shape) == 4, f"dynamic {key} must have batch, token, group and state axes")
    return shape[2], shape[3]


@dataclass(frozen=True, slots=True)
class Scan:
    """Transform step sizes and dynamics, then run a selective scan.

    A checkpoint interval of zero stores all prior states needed for
    differentiation. Auto chooses the integer interval minimizing the
    count of boundary states plus the workspace for replaying one block.
    """

    log_a: bool = True
    softplus: bool = True
    exact_hold: bool = False
    head_skip: bool = False
    minimum: float = 0.
    maximum: float = 0.
    checkpoint: int | str = 0

    def __post_init__(self):
        for key in ("log_a", "softplus", "exact_hold", "head_skip"):
            boolean(getattr(self, key), key)
        for key in ("minimum", "maximum"):
            object.__setattr__(self, key, scalar(getattr(self, key), key, low=0.))
        check(not self.maximum or self.minimum <= self.maximum, "step bounds are reversed")
        if self.checkpoint != "auto":
            integer(self.checkpoint, "checkpoint interval", 0)
            check(self.checkpoint != 1, "a replay interval must contain at least two tokens")

    def interval(self, tokens):
        n = integer(tokens, "token count")
        if n < 3:
            return 0
        if self.checkpoint != "auto":
            return self.checkpoint if self.checkpoint < n else 0
        base = max(2, math.isqrt(n))
        candidates = (base, base + 1)
        best = min(candidates, key=lambda k: (n + k - 1) // k + k - 1)
        return best if (n + best - 1) // best + best - 1 < n else 0

    def _bind(self, input, delta, a, b, c, *, skip=None, bias=None, gate=None, initial=None,
              enabled=None, reset=None, final=False):
        boolean(final, "return final state")
        batches, tokens, channels = time_shape(input, "scan input")
        heads = time_shape(delta, "step input")[-1]
        check(channels % heads == 0, "heads must partition channels")
        check(not self.head_skip or skip is not None, "per-head skip requires coefficients")
        dynamics = dims(a, "dynamics", maximum=2)
        group_b, states = _coefficient(b, "b", channels)
        group_c, count_c = _coefficient(c, "c", channels)
        check(states == count_c, "input and output coefficient state widths differ")
        groups = group_b or group_c or 1
        check(heads % groups == 0 and (group_c is None or groups == group_c),
              "coefficient groups must match and partition the heads")
        values = active(dict(input=input, delta=delta, a=a, b=b, c=c, skip=skip, bias=bias,
                             gate=gate, initial=initial, enabled=enabled, reset=reset))
        job = _Job(self, batches, tokens, channels, heads, groups, states, len(dynamics) == 1,
                   group_b is None, group_c is None, frozenset(values), final)
        same_steps(input, values, job.sequence_keys)
        return job, values

    def estimate(self, session, input, delta, a, b, c, *, gradients=None, **options):
        job, values = self._bind(input, delta, a, b, c, **options)
        return job.requested(session, values, gradients)

    def __call__(self, session, input, delta, a, b, c, **options):
        job, values = self._bind(input, delta, a, b, c, **options)
        return job.run(session, values)


@dataclass(frozen=True, slots=True)
class _Job(SequenceJob):
    spec: Scan
    batches: int
    tokens: int
    channels: int
    heads: int
    groups: int
    states: int
    scalar_a: bool
    fixed_b: bool
    fixed_c: bool
    supplied: frozenset[str]
    final: bool

    interface = Interface("aigpu_ssm", _KEYS, ("enabled", "reset"), ("output", "final"), _Sizes, _Arrays)

    @property
    def channels_out(self):
        return self.channels

    @property
    def state_shape(self):
        return self.batches, self.channels, self.states

    @property
    def sequence_keys(self):
        keys = {"input", "delta", "gate", "enabled", "reset"}
        if not self.fixed_b:
            keys.add("b")
        if not self.fixed_c:
            keys.add("c")
        return frozenset(keys)

    def sizes(self):
        batch = self.batches, self.tokens
        activation = (*batch, self.channels)
        fixed = self.channels, self.states
        dynamic = (*batch, self.groups, self.states)
        return dict(input=activation, delta=(*batch, self.heads),
                    a=(self.heads,) if self.scalar_a else (self.heads, self.states),
                    b=fixed if self.fixed_b else dynamic, c=fixed if self.fixed_c else dynamic,
                    skip=(self.heads if self.spec.head_skip else self.channels,),
                    bias=(self.heads,), gate=activation)

    def config(self, gradients):
        self.validate_layout(_Shape, 48)
        spec = self.spec
        interval = spec.interval(self.tokens) if _TAPE.intersection(gradients) else 0
        flags = (spec.log_a, self.scalar_a, self.fixed_b, self.fixed_c, spec.head_skip,
                 spec.softplus, spec.exact_hold, "enabled" in self.supplied,
                 "reset" in self.supplied, self.final, self.final and bool(gradients))
        controls = sum(1 << i for i, enabled in enumerate(flags) if enabled)
        return _Shape(self.batches, self.tokens, self.channels, self.states, self.heads,
                      self.groups, *self.bits(_REQUIRED, gradients), controls, interval,
                      spec.minimum, spec.maximum)
