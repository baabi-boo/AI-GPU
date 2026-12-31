# SPDX-License-Identifier: Apache-2.0
"""Grouped causal convolution with differentiable history and optional channel gates."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass

from ..feedforward.native import ACTIVATIONS
from ..kernels.batch import Interface
from ..kernels.execution import F32, U32, active, check, integer, scalar, select
from ..nn.base import boolean
from .shared import SequenceJob, counts, fields, same_steps, time_shape


_KEYS = ("input", "filter", "bias", "initial", "input_gate", "gate", "residual")
_REQUIRED = frozenset(_KEYS[:2])


class _Shape(ct.Structure):
    _fields_ = [(key, U32) for key in (
        "batches", "tokens", "input", "output", "groups", "width", "dilation", "optional",
        "gradients", "controls", "activation", "input_activation", "gate_activation",
    )] + [("beta", F32)]


class _Sizes(ct.Structure):
    _fields_ = counts(len(_KEYS))


class _Arrays(ct.Structure):
    _fields_ = fields(len(_KEYS))


@dataclass(frozen=True, slots=True)
class Causal:
    """Use PyTorch Conv1d filter order on channels-last sequence inputs."""

    groups: int = 1
    dilation: int = 1
    activation: str = "identity"
    input_activation: str = "identity"
    gate_activation: str = "identity"
    beta: float | None = None
    recompute: bool = False

    def __post_init__(self):
        integer(self.groups, "filter groups")
        integer(self.dilation, "filter dilation")
        for name in ("activation", "input_activation", "gate_activation"):
            select(getattr(self, name), ACTIVATIONS, name)
        boolean(self.recompute, "recompute input multiplier")
        if self.beta is not None:
            object.__setattr__(self, "beta", scalar(self.beta, "residual scale"))
            check(self.beta != 0., "residual scale cannot be zero")

    def history(self, width):
        integer(width, "filter width")
        return integer((width - 1) * self.dilation, "history span", 0)

    def _bind(self, input, filter, bias=None, *, initial=None, input_gate=None, gate=None,
              residual=None, enabled=None, reset=None, final=False):
        boolean(final, "return history")
        batches, tokens, channels = time_shape(input, "convolution input")
        output, depth, width = time_shape(filter, "convolution filter")
        check(channels == depth * self.groups and output % self.groups == 0,
              "channel counts are incompatible with filter groups")
        history = self.history(width)
        check(history or (initial is None and not final), "width-one convolution has no history")
        check(input_gate is not None or (self.input_activation == "identity" and not self.recompute),
              "input activation or recomputation needs an input gate")
        check(gate is not None or self.gate_activation == "identity", "missing output gate")
        check(residual is not None or self.beta is None, "missing convolution residual")
        values = active(dict(input=input, filter=filter, bias=bias, initial=initial, input_gate=input_gate,
                             gate=gate, residual=residual, enabled=enabled, reset=reset))
        job = _Job(self, batches, tokens, channels, output, width, history, frozenset(values), final)
        same_steps(input, values, job.sequence_keys)
        return job, values

    def estimate(self, session, input, filter, bias=None, *, gradients=None, **options):
        job, values = self._bind(input, filter, bias, **options)
        return job.requested(session, values, gradients)

    def __call__(self, session, input, filter, bias=None, **options):
        job, values = self._bind(input, filter, bias, **options)
        return job.run(session, values)


@dataclass(frozen=True, slots=True)
class _Job(SequenceJob):
    spec: Causal
    batches: int
    tokens: int
    channels: int
    channels_out: int
    width: int
    history: int
    supplied: frozenset[str]
    final: bool

    interface = Interface("aigpu_causal", _KEYS, ("enabled", "reset"), ("output", "final"), _Sizes, _Arrays)
    sequence_keys = frozenset(("input", "input_gate", "gate", "residual", "enabled", "reset"))

    @property
    def state_shape(self):
        return self.batches, self.channels, self.history

    def sizes(self):
        batch = self.batches, self.tokens
        activation = (*batch, self.channels)
        result = (*batch, self.channels_out)
        return dict(input=activation, filter=(self.channels_out, self.channels // self.spec.groups, self.width),
                    bias=(self.channels_out,), input_gate=activation, gate=result, residual=result)

    def config(self, gradients):
        self.validate_layout(_Shape, 56)
        spec = self.spec
        flags = ("enabled" in self.supplied, "reset" in self.supplied, self.final,
                 self.final and bool(gradients), spec.recompute)
        controls = sum(1 << i for i, enabled in enumerate(flags) if enabled)
        beta = (spec.beta or 1.) if "residual" in self.supplied else 0.
        return _Shape(self.batches, self.tokens, self.channels, self.channels_out, spec.groups,
                      self.width, spec.dilation, *self.bits(_REQUIRED, gradients), controls,
                      ACTIVATIONS.index(spec.activation), ACTIVATIONS.index(spec.input_activation),
                      ACTIVATIONS.index(spec.gate_activation), beta)
