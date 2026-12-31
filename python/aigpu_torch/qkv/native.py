# SPDX-License-Identifier: Apache-2.0
"""Prepare B2 QKV transforms and their eight optional first derivatives."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass

import torch

from ..kernels.attention_layout import ORDERS, PAIRINGS, Rotation
from ..kernels.execution import (
    BinaryPort, Bytes, F32, Floats, Indices, Job, MAX_U32, Port, Schedule, U32, U64,
    active, check, dims, pointers, require, scalar, select,
)
from ..kernels.session import Footprint
from ..nn.base import boolean
from .layout import Layout, Streams


_REGIMES = ("linear", "rms", "layer")
_AFFINE = ("q_gain", "k_gain", "q_bias", "k_bias")
_LEAVES = ("input", "residual", "bias", *_AFFINE, "rotary")
_FLAGS = ("residual", "bias", *_AFFINE, "per_head", "unit_offset", "grouped",
          "enabled", "position_ids")


class _Shape(ct.Structure):
    _fields_ = [(key, U32) for key in (
        "batches", "tokens", "heads", "kv_heads", "width", "values", "order",
        "normalization", "flags", "gradients", "first_position", "positions",
        "first_feature", "rotary_features", "pairing", "reserved",
    )] + [("beta", F32), ("epsilon", F32)]


class _Sizes(ct.Structure):
    _fields_ = [(key, U64) for key in (
        "input", "channels", "query", "key", "value", "query_parameters", "key_parameters",
        "rotary", "token_count", "workspace_bytes", "device_bytes", "staging_bytes", "planning_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = ([(key, Floats) for key in _LEAVES]
                + [("position_ids", Indices), ("enabled", Bytes)]
                + [("g_" + key, Floats) for key in Streams._fields]
                + [(key, Floats) for key in Streams._fields]
                + [("d_" + key, Floats) for key in _LEAVES])


class _Positions(Port):
    __slots__ = ()

    def __init__(self, shape):
        super().__init__(shape, torch.uint32, False)

    def check_dtype(self, value, name):
        check(value.dtype in (torch.int32, torch.int64), "position IDs need int32 or int64")

    def stage(self, value):
        staging = value.detach().resolve_neg().to(device="cpu", dtype=torch.int64, copy=True,
                                                  memory_format=torch.contiguous_format)
        lo, hi = torch.aminmax(staging)
        check(lo.item() >= 0 and hi.item() <= MAX_U32, "position ID outside uint32")
        return staging.to(dtype=torch.uint32)


def _mask(keys, enabled):
    return sum(1 << bit for bit, name in enumerate(keys) if name in enabled)


@dataclass(frozen=True, slots=True)
class Transform:
    """Unpack, normalize and rotate the two attention score operands.

    All three streams receive the packed bias and scaled residual before
    normalization. Head parameters are shared across heads by default.
    Epsilon applies only to RMS and layer normalization. Rotation uses
    a single [positions, pairs, 2] table with differentiable entries.
    """

    layout: Layout
    order: str = "head_major"
    normalization: str = "linear"
    epsilon: float | None = None
    per_head: bool = False
    unit_offset: bool = False
    rotation: Rotation | None = None

    def __post_init__(self):
        check(isinstance(self.layout, Layout), "expected a QKV Layout")
        select(self.order, ORDERS, "head order")
        select(self.normalization, _REGIMES, "normalization")
        boolean(self.per_head, "per_head")
        boolean(self.unit_offset, "unit_offset")
        check(self.rotation is None or isinstance(self.rotation, Rotation), "invalid rotation")
        if self.normalization == "linear":
            check(self.epsilon is None, "epsilon requires head normalization")
        else:
            eps = self.epsilon if self.epsilon is not None else 1e-6
            object.__setattr__(self, "epsilon", scalar(eps, "epsilon", low=2.**-149))

    def parameter_shapes(self):
        g = self.layout
        return {name: ((g.heads if name.startswith("q_") else g.kv_heads, g.width)
                       if self.per_head else (g.width,)) for name in _AFFINE}

    def output_shapes(self, input):
        batch, time, channels = dims(input, "packed input", minimum=3, maximum=3)
        g = self.layout
        check(channels == g.channels, "packed projection has the wrong channel count")

        def shape(heads, width):
            return ((batch, time, heads, width) if self.order == "token_major"
                    else (batch, heads, time, width))

        return dict(query=shape(g.heads, g.width), key=shape(g.kv_heads, g.width),
                    value=shape(g.kv_heads, g.values))

    def _job(self, input, *, residual=None, beta=None, bias=None, q_gain=None, k_gain=None,
             q_bias=None, k_bias=None, rotary=None, position_ids=None, enabled=None):
        tensors = active(dict(input=input, residual=residual, bias=bias,
                              q_gain=q_gain, k_gain=k_gain, q_bias=q_bias, k_bias=k_bias,
                              rotary=rotary, position_ids=position_ids, enabled=enabled))
        output_shapes = self.output_shapes(input)
        batch, time, _ = input.shape
        sources = {"input": Port(tuple(input.shape))}
        if residual is not None:
            sources["residual"] = sources["input"]
            beta = 1. if beta is None else scalar(beta, "beta")
        else:
            check(beta is None, "beta requires a packed residual")
            beta = 0.
        if bias is not None:
            sources["bias"] = Port((self.layout.channels,))
        if self.per_head:
            check(any(name in tensors for name in _AFFINE), "per_head requires a gain or bias")
        if self.unit_offset:
            check(q_gain is not None or k_gain is not None, "unit_offset requires a gain")
        for name, shape in self.parameter_shapes().items():
            if name in tensors:
                sources[name] = Port(shape)
        if rotary is None:
            check(self.rotation is None and position_ids is None, "missing rotary table")
        else:
            rotation = self.rotation or Rotation()
            table = dims(rotary, "rotary", minimum=3, maximum=3)
            rotation.check(table, self.layout.width, ())
            sources["rotary"] = Port(table)
            if position_ids is None:
                check(enabled is not None or table[0] >= time, "time dimension exceeds rotary window")
            else:
                sources["position_ids"] = _Positions((batch, time))
        if enabled is not None:
            sources["enabled"] = BinaryPort((batch, time))
        destinations = {name: Port(shape) for name, shape in output_shapes.items()}
        return _Job(self, beta, sources, destinations), tensors

    def estimate(self, session, input, *, gradients=None, **kwargs):
        job, values = self._job(input, **kwargs)
        return job.requested(session, values, gradients)

    def __call__(self, session, input, **kwargs):
        job, values = self._job(input, **kwargs)
        return Streams(*job.apply(session, values).values)


@dataclass(frozen=True, slots=True)
class _Job(Job):
    spec: Transform
    beta: float
    inputs: dict
    outputs: dict

    name = "qkv"

    def _configuration(self, gradients):
        spec = self.spec
        g = spec.layout
        flags = set(self.inputs)
        if spec.per_head:
            flags.add("per_head")
        if spec.unit_offset:
            flags.add("unit_offset")
        if g.grouped:
            flags.add("grouped")
        batch, time, _ = self.inputs["input"].shape
        shape = _Shape(batches=batch, tokens=time, heads=g.heads, kv_heads=g.kv_heads,
                       width=g.width, values=g.values, order=ORDERS.index(spec.order),
                       normalization=_REGIMES.index(spec.normalization), flags=_mask(_FLAGS, flags),
                       gradients=_mask(_LEAVES, gradients), beta=self.beta, epsilon=spec.epsilon or 0.)
        if "rotary" in self.inputs:
            rot = spec.rotation or Rotation()
            positions, pairs, _ = self.inputs["rotary"].shape
            shape.first_position = rot.first_position
            shape.first_feature = rot.first_feature
            shape.positions = positions
            shape.rotary_features = pairs * 2
            shape.pairing = PAIRINGS.index(rot.pairing)
        return shape

    def _verify(self, sizes, incoming, outgoing):
        for key in Streams._fields:
            require(getattr(sizes, key) == self.outputs[key].elements, f"invalid QKV {key} allocation")
        batch, time, channels = self.inputs["input"].shape
        require(sizes.channels == channels and sizes.input == batch * time * channels
                and sizes.token_count == batch * time, "invalid QKV token sizes")
        for prefix, expected in (("q", sizes.query_parameters), ("k", sizes.key_parameters)):
            parameter = self.inputs.get(prefix + "_gain") or self.inputs.get(prefix + "_bias")
            require((parameter.elements if parameter else 0) == expected, "invalid QKV parameter count")
        rotary = self.inputs.get("rotary")
        require(sizes.rotary == (rotary.elements if rotary else 0)
                and sizes.staging_bytes == outgoing
                and sizes.device_bytes == sizes.workspace_bytes + incoming + outgoing
                and sizes.planning_bytes == sizes.workspace_bytes + sizes.rotary * 4,
                "invalid QKV workspace layout")

    def prepare(self, context, gradients):
        require(ct.sizeof(_Shape) == 72 and ct.sizeof(_Sizes) == 104
                and ct.sizeof(_Arrays) == 24 * ct.sizeof(ct.c_void_p)
                and _Arrays.query.offset == 13 * ct.sizeof(ct.c_void_p), "invalid QKV ABI")
        shape = self._configuration(gradients)
        protocol = context.protocol("aigpu_qkv", _Shape, _Sizes, _Arrays)
        sizes = protocol.requirements(shape)
        read, write = self.volumes(gradients)
        self._verify(sizes, read, write)
        # Position IDs are checked before narrowing to the wire type.
        scratch = sizes.planning_bytes + sizes.staging_bytes
        if "position_ids" in self.inputs:
            scratch += sizes.token_count * 8
        device = sizes.device_bytes if context.native is not None else 0
        return Schedule(Footprint(read, write, scratch, device), shape, protocol)

    def invoke(self, context, plan, data):
        arrays = _Arrays()
        pointers(arrays, **data.inputs, **data.outputs,
                 **{"g_" + k: v for k, v in data.upstream.items()},
                 **{"d_" + k: v for k, v in data.derivatives.items()})
        plan.protocol.run(plan.config, arrays)


def transform(session, input, layout, *, order="head_major", normalization="linear",
              epsilon=None, per_head=False, unit_offset=False, rotation=None, **operands):
    """Apply a one-shot transform. Use Transform.estimate to preflight a call."""
    operation = Transform(layout, order, normalization, epsilon, per_head, unit_offset, rotation)
    return operation(session, input, **operands)
