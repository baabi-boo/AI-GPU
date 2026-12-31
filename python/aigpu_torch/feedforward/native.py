# SPDX-License-Identifier: Apache-2.0
"""Normalized, gated and residual feed-forward kernels with first-order gradients."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from math import prod

from ..kernels.batch import BatchJob, Interface
from ..kernels.execution import (Bytes, F32, Floats, U32, U64, BinaryPort, Port, active,
                                 check, dims, integer, require, scalar, select)
from ..nn.base import boolean


ACTIVATIONS = ("identity", "relu", "silu", "gelu", "gelu_tanh", "sigmoid", "squared_relu")
NORMALIZATIONS = ("linear", "rms", "layer")
_OPERANDS = ("input", "gate", "up", "down", "gate_bias", "up_bias", "down_bias",
             "gain", "offset", "residual", "channel")
_MASKS = ("hidden_keep", "output_keep", "enabled")
_REQUIRED = frozenset(("input", "gate", "down"))
_HIDDEN = frozenset(("input", "gate", "up", "gate_bias", "up_bias", "gain", "offset"))


class _Shape(ct.Structure):
    _fields_ = [(name, U32) for name in (
        "rows", "input", "hidden", "output", "optional", "gradients", "activation",
        "normalization", "controls", "reserved",
    )] + [(name, F32) for name in (
        "epsilon", "alpha", "beta", "silu_scale", "gate_limit", "up_limit",
        "up_shift", "hidden_multiplier", "output_multiplier",
    )] + [("reserved_tail", U32)]


class _Sizes(ct.Structure):
    _fields_ = [("elements", U64 * len(_OPERANDS))] + [(name, U64) for name in (
        "result_elements", "hidden_elements", "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = [("inputs", Floats * len(_OPERANDS)), ("output_upstream", Floats),
                ("hidden_keep", Bytes), ("output_keep", Bytes), ("enabled", Bytes),
                ("output", Floats), ("derivatives", Floats * len(_OPERANDS))]


@dataclass(frozen=True, slots=True)
class FeedForward:
    """Two or three matrix feed-forward path. Dropout masks are explicit operands."""

    activation: str = "silu"
    normalization: str = "linear"
    epsilon: float | None = None
    unit_offset: bool = False
    alpha: float = 1.
    beta: float | None = None
    silu_scale: float | None = None
    gate_limit: float = 0.
    gate_max_only: bool = False
    up_limit: float = 0.
    up_shift: float = 0.
    hidden_multiplier: float | None = None
    output_multiplier: float | None = None
    checkpoint: bool = False

    def __post_init__(self):
        select(self.activation, ACTIVATIONS, "activation")
        select(self.normalization, NORMALIZATIONS, "normalization")
        for key in ("unit_offset", "gate_max_only", "checkpoint"):
            boolean(getattr(self, key), key)
        if self.normalization != "linear":
            if self.epsilon is None:
                object.__setattr__(self, "epsilon", 1.e-5)
        else:
            check(self.epsilon is None, "epsilon requires pre-normalization")
        if self.silu_scale is not None:
            check(self.activation == "silu", "gate sigmoid scale requires SiLU")
        for key in ("epsilon", "alpha", "beta", "silu_scale", "gate_limit", "up_limit",
                    "up_shift", "hidden_multiplier", "output_multiplier"):
            value = getattr(self, key)
            if value is None:
                check(key in ("beta", "epsilon", "silu_scale", "hidden_multiplier", "output_multiplier"),
                      f"missing {key}")
                continue
            seen = scalar(value, key)
            if key in ("alpha", "beta"):
                check(seen != 0., f"{key} cannot vanish")
            elif key in ("epsilon", "silu_scale"):
                check(seen > 0., f"{key} must be positive")
            elif key in ("gate_limit", "up_limit"):
                check(seen >= 0., f"{key} cannot be negative")
            elif key.endswith("_multiplier"):
                check(seen >= 1., "keep multipliers must be at least one")
            object.__setattr__(self, key, seen)
        check(not self.gate_max_only or self.gate_limit, "an upper clamp needs a gate limit")

    def _bind(self, input, gate, down, up=None, *, gate_bias=None, up_bias=None, down_bias=None,
              gain=None, offset=None, residual=None, channel=None, enabled=None,
              hidden_keep=None, output_keep=None):
        operands = active(dict(input=input, gate=gate, up=up, down=down, gate_bias=gate_bias,
                               up_bias=up_bias, down_bias=down_bias, gain=gain, offset=offset,
                               residual=residual, channel=channel, hidden_keep=hidden_keep,
                               output_keep=output_keep, enabled=enabled))
        shape = dims(input, "feed-forward input")
        hidden, width = dims(gate, "gate matrix", minimum=2, maximum=2)
        output, projected = dims(down, "down matrix", minimum=2, maximum=2)
        check(width == shape[-1] and projected == hidden, "feed-forward projection shape mismatch")
        integer(prod(shape[:-1]), "row count")
        check(not self.unit_offset or gain is not None, "unit offset requires a gain")
        check(up is not None or (up_bias is None and not self.up_shift and not self.up_limit),
              "up bias, clipping or shift require the second projection")
        check(residual is not None or self.beta is None, "residual scale provided without a residual")
        check(hidden_keep is not None or self.hidden_multiplier is None, "missing hidden keep mask")
        check(output_keep is not None or self.output_multiplier is None, "missing output keep mask")
        return _Network(self, shape, hidden, output, frozenset(operands)), operands

    def estimate(self, session, input, gate, down, up=None, *, gradients=None, **options):
        job, values = self._bind(input, gate, down, up, **options)
        return job.requested(session, values, gradients)

    def __call__(self, session, input, gate, down, up=None, **options):
        job, values = self._bind(input, gate, down, up, **options)
        return job.apply(session, values).output


@dataclass(frozen=True, slots=True)
class _Network(BatchJob):
    operator: FeedForward
    shape: tuple[int, ...]
    hidden: int
    output: int
    supplied: frozenset[str]

    interface = Interface("aigpu_ffn", _OPERANDS, _MASKS, ("output",), _Sizes, _Arrays)

    @property
    def inputs(self):
        leading, width = self.shape[:-1], self.shape[-1]
        shapes = dict(
            input=self.shape, gate=(self.hidden, width), up=(self.hidden, width),
            down=(self.output, self.hidden), gate_bias=(self.hidden,), up_bias=(self.hidden,),
            down_bias=(self.output,), gain=(width,), offset=(width,), residual=leading + (self.output,),
            channel=(self.output,), hidden_keep=leading + (self.hidden,),
            output_keep=leading + (self.output,), enabled=leading,
        )
        return {k: (BinaryPort if k in _MASKS else Port)(shape)
                for k, shape in shapes.items() if k in self.supplied}

    @property
    def outputs(self):
        return {"output": Port(self.shape[:-1] + (self.output,))}

    def config(self, gradients):
        require(ct.sizeof(_Shape) == 80 and _Shape.epsilon.offset == 40
                and ct.sizeof(_Sizes) == 128, "feed-forward C ABI mismatch")
        op = self.operator
        controls = sum(1 << i for i, key in enumerate(_MASKS) if key in self.supplied)
        if op.unit_offset:
            controls |= 8
        if op.checkpoint and _HIDDEN.intersection(gradients):
            controls |= 16
        if op.gate_max_only:
            controls |= 32
        optional = self.interface.mask(self.supplied.difference(_REQUIRED, _MASKS))
        return _Shape(
            prod(self.shape[:-1]), self.shape[-1], self.hidden, self.output,
            optional, self.interface.mask(gradients), ACTIVATIONS.index(op.activation),
            NORMALIZATIONS.index(op.normalization), controls, 0, op.epsilon or 0., op.alpha,
            (op.beta or 1.) if "residual" in self.supplied else 0., op.silu_scale or 0.,
            op.gate_limit, op.up_limit, op.up_shift,
            (op.hidden_multiplier or 1.) if "hidden_keep" in self.supplied else 0.,
            (op.output_multiplier or 1.) if "output_keep" in self.supplied else 0., 0)

    def result_counts(self, native):
        require(native.hidden_elements == prod(self.shape[:-1]) * self.hidden,
                "feed-forward hidden size differs from the library")
        return (native.result_elements,)
