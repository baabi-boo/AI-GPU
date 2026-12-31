# SPDX-License-Identifier: Apache-2.0
"""Autograd bindings for the B2 linear, activation and row operator C ABI."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from math import prod

from .execution import (F32, U32, U64, Floats, Job, Port, Schedule, check, dims, integer,
                        pointer, require, scalar, select)
from .session import Footprint


_OPERATIONS = ("linear", "pointwise", "layer_norm", "rms_norm", "softmax", "log_softmax")
_ACTIVATIONS = ("identity", "relu", "clamp", "leaky_relu", "elu", "sigmoid", "tanh", "softplus",
                "silu", "gelu", "gelu_tanh", "hard_swish", "mish", "squared_relu")
_ARITHMETIC = ("fma", "compensated", "fp64")
_KEYS = ("input", "weight", "gain", "bias", "gate", "residual", "down", "up", "row_gain",
         "row_bias", "score_bias")
_REQUIRED = frozenset(("input", "weight", "down", "up"))
_BASIC = frozenset(("gain", "bias", "gate", "residual"))
_ROW = frozenset(("row_gain", "row_bias"))
_SCORES = frozenset(("bias", "score_bias"))


class _Config(ct.Structure):
    _fields_ = [(key, U32) for key in (
        "operation", "rows", "cols", "depth", "rank", "groups", "optional", "gradients",
        "activation", "arithmetic", "unit_offset", "reserved",
    )] + [(key, F32) for key in (
        "alpha", "beta", "adapter", "first", "second", "epsilon", "cap",
    )] + [("tail", U32)]


class _Sizes(ct.Structure):
    _fields_ = [("elements", U64 * len(_KEYS))] + [(name, U64) for name in (
        "result_elements", "external_bytes", "temporary_bytes", "record_bytes", "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = [("inputs", Floats * len(_KEYS)), ("upstream", Floats), ("result", Floats),
                ("derivatives", Floats * len(_KEYS))]


def _mask(keys):
    return sum(1 << _KEYS.index(key) for key in keys)


@dataclass(frozen=True, slots=True)
class Activation:
    kind: str = "identity"
    first: float = 0.
    second: float = 0.

    def __post_init__(self):
        select(self.kind, _ACTIVATIONS, "activation")
        for label in ("first", "second"):
            object.__setattr__(self, label, scalar(getattr(self, label), label))
        if self.kind == "clamp":
            check(self.first <= self.second, "inverted clamp interval")
        elif self.kind in ("leaky_relu", "elu"):
            check(self.first >= 0 and self.second == 0, "invalid negative-branch slope")
        else:
            check(self.first == self.second == 0, "this activation takes no parameters")

    @classmethod
    def clamp(cls, low, high):
        return cls("clamp", low, high)

    @classmethod
    def leaky_relu(cls, slope=.01):
        return cls("leaky_relu", slope)

    @classmethod
    def elu(cls, alpha=1.):
        return cls("elu", alpha)


@dataclass(frozen=True, slots=True)
class Operator:
    """An immutable operation reusable across shapes with independent leaf selection."""

    kind: str
    activation: Activation | str = Activation()
    alpha: float = 1.
    beta: float = 0.
    adapter: float = 0.
    arithmetic: str = "fma"
    groups: int = 0
    epsilon: float = 0.
    unit_offset: bool = False
    cap: float = 0.

    def __post_init__(self):
        select(self.kind, _OPERATIONS, "operator")
        select(self.arithmetic, _ARITHMETIC, "arithmetic")
        if isinstance(self.activation, str):
            object.__setattr__(self, "activation", Activation(self.activation))
        check(isinstance(self.activation, Activation), "expected an Activation or its name")
        for label in ("alpha", "beta", "adapter", "epsilon", "cap"):
            object.__setattr__(self, label, scalar(getattr(self, label), label))
        integer(self.groups, "normalization groups", 0)
        check(type(self.unit_offset) is bool, "unit_offset must be boolean")
        if self.kind != "linear":
            check(not self.adapter and self.arithmetic == "fma",
                  "adapters and dot arithmetic require a linear operation")
        if self.norm:
            check(self.groups > 0 and self.epsilon > 0, "normalization needs groups and epsilon")
        else:
            check(not self.groups and not self.epsilon and not self.unit_offset,
                  "normalization options for another operation")
        if self.scores:
            check(self.cap >= 0 and self.alpha > 0, "invalid softmax cap or score scale")
        else:
            check(not self.cap, "score cap requires softmax")
        if self.norm or self.scores:
            check(self.activation.kind == "identity", "unsupported activation after row normalization")

    @property
    def norm(self):
        return self.kind in ("layer_norm", "rms_norm")

    @property
    def scores(self):
        return self.kind in ("softmax", "log_softmax")

    @property
    def allowed(self):
        if self.norm:
            return _BASIC
        if self.scores:
            return _SCORES
        return _BASIC | _ROW

    def _job(self, x, options):
        supplied = {"input": x, **{k: v for k, v in options.items() if v is not None}}
        check("input" not in options, "supply the input tensor positionally")
        names = frozenset(supplied)
        check(names <= _REQUIRED | self.allowed, f"unknown or inapplicable {self.kind} operand")
        check(("weight" in names) == (self.kind == "linear"), "only linear requires a weight")
        check(("residual" in names) == bool(self.beta), "residual requires a nonzero beta")
        check(("down" in names) == ("up" in names) == bool(self.adapter),
              "an adapter requires down, up and a nonzero multiplier")
        check(not self.unit_offset or "gain" in names, "unit_offset requires a gain vector")
        shape = dims(x, "operator input")
        leading = shape[:-1]
        rows = integer(prod(leading), "flattened row count")
        cols, depth, rank = shape[-1], 0, 0
        if self.kind == "linear":
            depth = cols
            cols, width = dims(supplied["weight"], "weight", minimum=2, maximum=2)
            check(width == depth, "input and weight reduction dimensions differ")
            if self.adapter:
                rank, width = dims(supplied["down"], "down", minimum=2, maximum=2)
                check(width == depth, "down projection has wrong input width")
        check(self.groups <= cols, "there are more normalization groups than columns")
        job = _Matrix(self, names, leading, rows, cols, depth, rank)
        job.validate(supplied)
        return job, supplied

    def estimate(self, session, x, *, gradients=None, **operands):
        """Query the current C library without copying data or executing the operator."""
        job, values = self._job(x, operands)
        return job.requested(session, values, gradients)

    def __call__(self, session, x, **operands):
        job, values = self._job(x, operands)
        return job.apply(session, values).output


@dataclass(frozen=True, slots=True)
class _Matrix(Job):
    op: Operator
    supplied: frozenset[str]
    leading: tuple[int, ...]
    rows: int
    cols: int
    depth: int
    rank: int

    @property
    def name(self):
        return self.op.kind

    @property
    def inputs(self):
        output = self.leading + (self.cols,)
        shapes = {
            "input": self.leading + (self.depth or self.cols,),
            "weight": (self.cols, self.depth),
            "gain": (self.cols,),
            "bias": (self.cols,),
            "gate": output,
            "residual": output,
            "down": (self.rank, self.depth),
            "up": (self.cols, self.rank),
            "row_gain": self.leading,
            "row_bias": self.leading,
            "score_bias": output,
        }
        return {key: Port(shapes[key]) for key in _KEYS if key in self.supplied}

    @property
    def outputs(self):
        return {"output": Port(self.leading + (self.cols,))}

    def _shape(self, gradients):
        op = self.op
        a = op.activation
        return _Config(_OPERATIONS.index(op.kind), self.rows, self.cols, self.depth, self.rank,
                       op.groups, _mask(self.supplied - _REQUIRED), _mask(gradients),
                       _ACTIVATIONS.index(a.kind), _ARITHMETIC.index(op.arithmetic),
                       int(op.unit_offset), 0, op.alpha, op.beta, op.adapter,
                       a.first, a.second, op.epsilon, op.cap, 0)

    def prepare(self, context, gradients):
        require(ct.sizeof(_Config) == 80 and _Config.alpha.offset == 48 and ct.sizeof(_Sizes) == 128
                and ct.sizeof(_Arrays) == 24 * ct.sizeof(ct.c_void_p), "operator ABI layout mismatch")
        shape = self._shape(gradients)
        protocol = context.protocol("aigpu_op", _Config, _Sizes, _Arrays)
        sizes = protocol.requirements(shape)
        inputs = self.inputs
        elements = [inputs[k].elements if k in inputs else 0 for k in _KEYS]
        require(elements == list(sizes.elements) and sizes.result_elements == self.rows * self.cols,
                "operator operand counts disagree with library")
        read, write = self.volumes(gradients)
        require(sizes.external_bytes >= read + write and sizes.device_bytes == (
            sizes.external_bytes + sizes.temporary_bytes + sizes.record_bytes
        ), "invalid operator workspace counts")
        on_device = context.native is not None
        # The device bridge retains a private publication of all outputs
        # while Arena::decode stages individual readbacks. Reserve both.
        scratch = sizes.external_bytes + write if on_device else sizes.device_bytes
        footprint = Footprint(read, write, scratch, sizes.device_bytes if on_device else 0)
        return Schedule(footprint, shape, protocol)

    def invoke(self, context, plan, data):
        arrays = _Arrays()
        for slot, key in enumerate(_KEYS):
            arrays.inputs[slot] = pointer(data.inputs.get(key))
            arrays.derivatives[slot] = pointer(data.derivatives.get(key))
        arrays.upstream = pointer(data.upstream.get("output"))
        arrays.result = pointer(data.outputs["output"])
        plan.protocol.run(plan.config, arrays)


def linear(session, x, weight, bias=None, *, gain=None, gate=None, residual=None,
           down=None, up=None, adapter=0., row_gain=None, row_bias=None,
           alpha=1., beta=None, arithmetic="fma", activation="identity"):
    """Project the last dimension with optional LoRA and gated epilogue."""
    if beta is None:
        beta = 1. if residual is not None else 0.
    op = Operator("linear", activation, alpha, beta, adapter, arithmetic)
    return op(session, x, weight=weight, gain=gain, bias=bias, gate=gate, residual=residual,
              down=down, up=up, row_gain=row_gain, row_bias=row_bias)


def pointwise(session, x, activation, *, gain=None, bias=None, gate=None,
              row_gain=None, row_bias=None, residual=None, alpha=1., beta=None):
    """Apply row then column affine parameters, residual, activation and gate."""
    if beta is None:
        beta = 1. if residual is not None else 0.
    op = Operator("pointwise", activation, alpha, beta)
    return op(session, x, gain=gain, bias=bias, gate=gate, residual=residual,
              row_gain=row_gain, row_bias=row_bias)


def normalize(session, x, gain=None, bias=None, *, epsilon=1e-5, rms=False, groups=1,
              unit_offset=False, alpha=1., residual=None, beta=None, gate=None):
    """Normalize contiguous groups of the last dimension, larger groups first."""
    check(type(rms) is bool, "rms must be boolean")
    if beta is None:
        beta = 1. if residual is not None else 0.
    op = Operator("rms_norm" if rms else "layer_norm", alpha=alpha, beta=beta,
                  groups=groups, epsilon=epsilon, unit_offset=unit_offset)
    return op(session, x, gain=gain, bias=bias, residual=residual, gate=gate)


def softmax(session, x, *, log=False, scale=1., cap=0., bias=None, score_bias=None):
    """Scale, bias, optionally soft-cap, and normalize each last-dimension row."""
    check(type(log) is bool, "log must be boolean")
    op = Operator("log_softmax" if log else "softmax", alpha=scale, cap=cap)
    return op(session, x, bias=bias, score_bias=score_bias)
