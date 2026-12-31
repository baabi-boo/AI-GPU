# SPDX-License-Identifier: Apache-2.0
"""Checked fused attention from query and memory activations through output projection."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass, replace
import math

from ..kernels.batch import BatchJob, Interface
from ..kernels.execution import (MAX_U32, BinaryPort, Bytes, F32, Floats, Port, U32, U64,
                                 active, check, dims, integer, require, scalar)
from ..nn.base import boolean


_OPERANDS = ("input", "memory", "wq", "wk", "wv", "wo", "bq", "bk", "bv", "bo",
             "input_gain", "memory_gain", "head_scale", "slope", "residual", "layer_scale")
_REQUIRED = _OPERANDS[:6]
_MASKS = ("queries", "keys", "visible", "keep")


class _Shape(ct.Structure):
    _fields_ = [(key, U32) for key in (
        "batches", "queries", "keys", "input", "memory", "output",
        "heads", "groups", "depth", "values", "optional", "gradients",
        "controls", "left", "right",
    )] + [("offset", ct.c_int32)] + [(key, F32) for key in ("scale", "cap", "epsilon", "multiplier")]


class _Sizes(ct.Structure):
    _fields_ = [("elements", U64 * len(_OPERANDS))] + [(key, U64) for key in (
        "result_elements", "query_bytes", "key_bytes", "visible_bytes", "keep_bytes",
        "projection_bytes", "row_bytes", "context_bytes", "adjoint_bytes",
        "workspace_bytes", "staging_bytes", "device_bytes",
    )]


class _Arrays(ct.Structure):
    _fields_ = [("inputs", Floats * len(_OPERANDS)), ("output_upstream", Floats),
                ("queries", Bytes), ("keys", Bytes), ("visible", Bytes), ("keep", Bytes),
                ("output", Floats), ("derivatives", Floats * len(_OPERANDS))]


def _offset(value):
    return integer(value, "query position offset", -(1 << 31), (1 << 31) - 1)


def _triple(value, key):
    return dims(value, key, minimum=3, maximum=3)


@dataclass(frozen=True, slots=True)
class Attention:
    """Token-major grouped attention with projection weights in [head, feature, input] order.

    Each sample can supply independent masks even when the batch shares
    one memory. An offset of K-Q aligns the last query and last key.
    Windows count *distances* from that alignment on each side.
    """

    shared: bool = False
    normalize_input: bool = False
    normalize_memory: bool = False
    epsilon: float | None = None
    scale: float | None = None
    cap: float = 0.
    left: int | None = None
    right: int | None = None
    offset: int = 0
    multiplier: float | None = None
    recompute: bool = False

    def __post_init__(self):
        for key in ("shared", "normalize_input", "normalize_memory", "recompute"):
            boolean(getattr(self, key), key)
        if self.normalize_input or self.normalize_memory:
            if self.epsilon is None:
                object.__setattr__(self, "epsilon", 1.e-5)
        else:
            check(self.epsilon is None, "epsilon requires RMS normalization")
        for key in ("epsilon", "scale", "multiplier"):
            value = getattr(self, key)
            if value is not None:
                rounded = scalar(value, key, low=1. if key == "multiplier" else 0.)
                check(rounded > 0, f"{key} must be positive")
                object.__setattr__(self, key, rounded)
        object.__setattr__(self, "cap", scalar(self.cap, "score cap", low=0.))
        for key in ("left", "right"):
            if getattr(self, key) is not None:
                integer(getattr(self, key), key, 0, MAX_U32 - 1)
        _offset(self.offset)

    def aligned(self, query_count, key_count):
        """Return a descriptor anchored at the end of the memory."""
        origin = integer(key_count, "keys") - integer(query_count, "queries")
        return replace(self, offset=_offset(origin))

    def _bind(self, input, memory, wq, wk, wv, wo, *, bq=None, bk=None, bv=None, bo=None,
              input_gain=None, memory_gain=None, head_scale=None, slope=None, residual=None,
              layer_scale=None, queries=None, keys=None, visible=None, keep=None):
        batch, length, width = _triple(input, "input")
        banks, extent, channels = _triple(memory, "memory")
        heads, depth, q_width = _triple(wq, "query projection")
        groups, value_depth, m_width = _triple(wv, "value projection")
        output, out_heads, out_features = _triple(wo, "output projection")
        check(heads % groups == 0, "query heads must be divisible by key/value groups")
        check(banks == (1 if self.shared else batch), "incorrect memory batch count")
        check((q_width, m_width, out_heads, out_features) == (width, channels, heads, value_depth),
              "inconsistent projection shapes")
        check(_triple(wk, "key projection") == (groups, depth, channels), "invalid key projection")
        check(input_gain is None or self.normalize_input, "input gain requires input normalization")
        check(memory_gain is None or self.normalize_memory, "memory gain requires memory normalization")
        check(keep is not None or self.multiplier is None, "dropout multiplier requires a keep mask")
        operands = active(dict(input=input, memory=memory, wq=wq, wk=wk, wv=wv, wo=wo,
                               bq=bq, bk=bk, bv=bv, bo=bo, input_gain=input_gain,
                               memory_gain=memory_gain, head_scale=head_scale, slope=slope,
                               residual=residual, layer_scale=layer_scale, queries=queries,
                               keys=keys, visible=visible, keep=keep))
        job = _Projection(self, batch, length, extent, width, channels, output,
                          heads, groups, depth, value_depth, frozenset(operands))
        return job, operands

    def estimate(self, session, input, memory, wq, wk, wv, wo, *, gradients=None, **options):
        job, args = self._bind(input, memory, wq, wk, wv, wo, **options)
        return job.requested(session, args, gradients)

    def __call__(self, session, input, memory, wq, wk, wv, wo, **options):
        job, args = self._bind(input, memory, wq, wk, wv, wo, **options)
        return job.apply(session, args).output


@dataclass(frozen=True, slots=True)
class _Projection(BatchJob):
    operator: Attention
    batch: int
    length: int
    extent: int
    width: int
    channels: int
    output: int
    heads: int
    groups: int
    depth: int
    values: int
    supplied: frozenset[str]

    interface = Interface("aigpu_cross", _OPERANDS, _MASKS, ("output",), _Sizes, _Arrays)

    @property
    def banks(self):
        return 1 if self.operator.shared else self.batch

    @property
    def inputs(self):
        b, q, k = self.batch, self.length, self.extent
        h, g, d, v = self.heads, self.groups, self.depth, self.values
        shapes = dict(
            input=(b, q, self.width), memory=(self.banks, k, self.channels),
            wq=(h, d, self.width), wk=(g, d, self.channels), wv=(g, v, self.channels),
            wo=(self.output, h, v), bq=(h, d), bk=(g, d), bv=(g, v), bo=(self.output,),
            input_gain=(self.width,), memory_gain=(self.channels,), head_scale=(h,), slope=(h,),
            residual=(b, q, self.output), layer_scale=(self.output,), queries=(b, q),
            keys=(b, k), visible=(b, q, k), keep=(b, q, h, k),
        )
        return {key: (BinaryPort if key in _MASKS else Port)(shape)
                for key, shape in shapes.items() if key in self.supplied}

    @property
    def outputs(self):
        return {"output": Port((self.batch, self.length, self.output))}

    def config(self, gradients):
        require(ct.sizeof(_Shape) == 80 and _Shape.offset.offset == 60 and _Shape.scale.offset == 64
                and ct.sizeof(_Sizes) == 224, "cross-attention C ABI mismatch")
        spec = self.operator
        controls = (int(spec.shared) | (int(spec.normalize_input) << 1)
                    | (int(spec.normalize_memory) << 2) | (int(spec.recompute) << 7))
        for i, key in enumerate(_MASKS):
            if key in self.supplied:
                controls |= 8 << i
        optional = self.interface.mask(self.supplied.difference(_REQUIRED, _MASKS))
        return _Shape(
            self.batch, self.length, self.extent, self.width, self.channels, self.output,
            self.heads, self.groups, self.depth, self.values,
            optional, self.interface.mask(gradients), controls,
            MAX_U32 if spec.left is None else spec.left, MAX_U32 if spec.right is None else spec.right,
            spec.offset, spec.scale or 1. / math.sqrt(self.depth), spec.cap, spec.epsilon or 0.,
            (spec.multiplier or 1.) if "keep" in self.supplied else 0.,
        )

    def result_counts(self, native):
        masks = native.query_bytes, native.key_bytes, native.visible_bytes, native.keep_bytes
        ports = self.inputs
        require(masks == tuple(ports[k].nbytes if k in ports else 0 for k in _MASKS),
                "cross-attention mask storage mismatch")
        # The ABI uses FP32 ports but eight-byte workspace entries,
        # including a high and low word for each context accumulator.
        cache = (self.batch * self.length * self.heads * self.depth
                 + self.banks * self.extent * self.groups * (self.depth + self.values))
        require(native.projection_bytes == (0 if self.operator.recompute else cache * 8),
                "cross-attention projection storage mismatch")
        require(native.context_bytes == self.batch * self.length * self.heads * self.values * 16,
                "cross-attention context storage mismatch")
        require(native.workspace_bytes == (native.context_bytes + native.projection_bytes
                                           + native.row_bytes + native.adjoint_bytes),
                "cross-attention workspace size mismatch")
        return (native.result_elements,)
