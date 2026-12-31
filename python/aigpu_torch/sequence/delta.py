# SPDX-License-Identifier: Apache-2.0
"""Grouped gated delta memories and additive linear attention on B2."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass

import torch

from ..kernels.batch import Interface
from ..kernels.execution import F32, Port, U32, active, check, dims, scalar
from ..nn.base import boolean
from .shared import SequenceJob, counts, fields, interval, validate_checkpoint


_KEYS = ("q", "k", "v", "beta", "decay", "value_decay", "gate", "initial", "log_a", "dt_bias")
_REQUIRED = frozenset(_KEYS[:3])
_TAPE = frozenset(("q", "k", "beta", "decay", "value_decay", "log_a", "dt_bias"))


class _Shape(ct.Structure):
    _fields_ = [(name, U32) for name in (
        "batches", "tokens", "heads", "groups", "keys", "values",
        "optional", "gradients", "controls", "checkpoint",
    )] + [("scale", F32), ("epsilon", F32)]


class _Sizes(ct.Structure):
    _fields_ = counts(len(_KEYS))


class _Arrays(ct.Structure):
    _fields_ = fields(len(_KEYS))


def _vector(value, name):
    return dims(value, name, minimum=4, maximum=4)


def _positive(value, label):
    value = scalar(value, label, low=0.)
    check(value > 0, f"{label} must be positive")
    return value


@dataclass(frozen=True, slots=True)
class Delta:
    """Maintain a key by value matrix per head with optional reset, decay and replay.

    The default delta rule subtracts the key's prediction before writing.
    With additive=True the value is written directly. Scale defaults to
    the inverse square root of the key width.
    """

    normalize_q: bool = False
    normalize_k: bool = False
    sigmoid_beta: bool = False
    softplus: bool = False
    additive: bool = False
    silu_gate: bool = False
    checkpoint: str | int = "auto"
    scale: float | None = None
    epsilon: float = 1.e-6

    def __post_init__(self):
        for key in ("normalize_q", "normalize_k", "sigmoid_beta", "softplus", "additive", "silu_gate"):
            boolean(getattr(self, key), key)
        validate_checkpoint(self.checkpoint)
        if self.scale is not None:
            object.__setattr__(self, "scale", _positive(self.scale, "query scale"))
        object.__setattr__(self, "epsilon", _positive(self.epsilon, "normalization epsilon"))

    def interval(self, tokens):
        return interval(self.checkpoint, tokens)

    def _bind(self, q, k, v, *, beta=None, decay=None, value_decay=None, gate=None,
              initial=None, log_a=None, dt_bias=None, enabled=None, reset=None, final=False):
        boolean(final, "return memory")
        batches, tokens, groups, keys = _vector(q, "q")
        check(_vector(k, "k") == (batches, tokens, groups, keys), "query and key shapes differ")
        b, t, heads, values = _vector(v, "v")
        check((b, t) == (batches, tokens) and heads % groups == 0,
              "value heads must share complete groups over the same batch and time axes")
        check(not self.sigmoid_beta or beta is not None, "missing beta logits")
        check(not self.silu_gate or gate is not None, "missing SiLU gate")
        check(not self.softplus or decay is not None, "missing softplus input")
        check(self.softplus or (log_a is None and dt_bias is None), "learned decay requires softplus")
        per_key = decay is not None and len(dims(decay, "decay", minimum=3, maximum=4)) == 4
        sources = active(dict(q=q, k=k, v=v, beta=beta, decay=decay, value_decay=value_decay,
                              gate=gate, initial=initial, log_a=log_a, dt_bias=dt_bias,
                              enabled=enabled, reset=reset))
        job = _Job(self, batches, tokens, groups, heads, keys, values, per_key, frozenset(sources), final)
        return job, sources

    def estimate(self, session, q, k, v, *, gradients=None, **options):
        job, sources = self._bind(q, k, v, **options)
        return job.requested(session, sources, gradients)

    def __call__(self, session, q, k, v, **options):
        job, sources = self._bind(q, k, v, **options)
        return job.run(session, sources)


@dataclass(frozen=True, slots=True)
class _Job(SequenceJob):
    spec: Delta
    batches: int
    tokens: int
    groups: int
    heads: int
    keys: int
    values: int
    per_key: bool
    supplied: frozenset[str]
    final: bool

    interface = Interface("aigpu_delta", _KEYS, ("enabled", "reset"), ("output", "final"), _Sizes, _Arrays)
    sequence_keys = frozenset(("q", "k", "v", "beta", "decay", "value_decay", "gate", "enabled", "reset"))

    @property
    def state_shape(self):
        return self.batches, self.heads, self.keys, self.values

    @property
    def outputs(self):
        ports = {"output": Port((self.batches, self.tokens, self.heads, self.values))}
        if self.final:
            ports["final"] = Port(self.state_shape)
        return ports

    def result_type(self, key, source):
        return torch.float32 if key == "final" else source["q"].dtype

    def sizes(self):
        vector = self.batches, self.tokens, self.groups, self.keys
        steps = self.batches, self.tokens, self.heads
        value = (*steps, self.values)
        decay = (*steps, self.keys) if self.per_key else steps
        return dict(q=vector, k=vector, v=value, beta=steps, decay=decay, value_decay=value,
                    gate=value, log_a=(self.heads,), dt_bias=(self.heads,))

    def config(self, gradients):
        self.validate_layout(_Shape, 48)
        spec = self.spec
        flags = (spec.normalize_q, spec.normalize_k, spec.sigmoid_beta, self.per_key,
                 spec.softplus, spec.additive, spec.silu_gate, "enabled" in self.supplied,
                 "reset" in self.supplied, self.final, self.final and bool(gradients))
        controls = sum(1 << i for i, enabled in enumerate(flags) if enabled)
        checkpoint = spec.interval(self.tokens) if _TAPE.intersection(gradients) else 0
        scale = spec.scale if spec.scale is not None else self.keys ** -.5
        epsilon = spec.epsilon if spec.normalize_q or spec.normalize_k else 0.
        return _Shape(self.batches, self.tokens, self.heads, self.groups, self.keys, self.values,
                      *self.bits(_REQUIRED, gradients), controls, checkpoint, scale, epsilon)
