# SPDX-License-Identifier: Apache-2.0
"""Fixed and adaptive reductions with first-order B2 derivatives."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from typing import NamedTuple

import torch

from ..kernels.execution import (
    BinaryPort, Bytes, F32, Floats, Longs, Port, U32, active, check, integer,
    pointer, require, scalar, select,
)
from ..nn.base import boolean
from .convolution import _freeze, _padding
from .layout import Image, LAYOUTS
from .native import SpatialJob, flags, sizes
from .window import BORDERS, Field, Triple, Window, vector


_MODES = ("max", "min", "sum", "mean", "rms", "lp", "logmeanexp", "softmax")
_THERMAL = ("logmeanexp", "softmax")
_EXTREMA = ("max", "min")
_AVERAGE = ("mean", "rms")


class _Shape(ct.Structure):
    _fields_ = [("window", Field)] + [(name, U32) for name in (
        "batches", "channels", "optional", "gradients", "controls", "mode",
    )] + [("target", Triple), ("divisor", U32), ("power", F32), ("temperature", F32)]


class _Sizes(ct.Structure):
    _fields_ = sizes(2, "indices_bytes")


class _Arrays(ct.Structure):
    _fields_ = [
        ("inputs", Floats * 2), ("upstream", Floats), ("enabled", Bytes),
        ("result", Floats), ("indices", Longs), ("derivatives", Floats * 2),
    ]


class Extrema(NamedTuple):
    values: torch.Tensor
    indices: torch.Tensor


def _nontrivial(value, expected):
    if isinstance(value, tuple):
        return any(_nontrivial(x, expected) for x in value)
    return value != expected


def adaptive_size(value):
    if isinstance(value, (tuple, list)):
        check(1 <= len(value) <= 3, "invalid adaptive rank")
        return tuple(None if n is None else integer(n, "adaptive extent") for n in value)
    return integer(value, "adaptive extent")


def _adaptive_target(extent, value):
    if type(value) is int:
        return vector(value, len(extent), "target")
    check(len(value) == len(extent), "adaptive rank mismatch")
    return tuple(n if desired is None else desired for n, desired in zip(extent, value, strict=True))


@dataclass(frozen=True, slots=True)
class Pooling:
    """Reduce fixed-stride windows or adaptive bins in one to three dimensions.

    Pass either kernel_size or output_size. A scalar size assumes batched
    input unless rank is given. Tuple sizes infer rank, including single
    images. A tensor temperature passed at execution has one value per
    channel and replaces the configured scalar.
    """

    mode: str
    kernel_size: int | tuple | None = None
    stride: int | tuple | None = None
    padding: int | tuple | str = 0
    dilation: int | tuple = 1
    output_size: int | tuple | None = None
    rank: int | None = None
    boundary: str = "zeros"
    layout: str = "preserve"
    ceil_mode: bool = False
    include_pad: bool = False
    divisor: int | None = None
    power: float | None = None
    temperature: float | None = None
    indexed: bool = False
    return_indices: bool = False

    def __post_init__(self):
        select(self.mode, _MODES, "pooling")
        select(self.boundary, BORDERS, "boundary")
        select(self.layout, LAYOUTS, "layout")
        for key in ("ceil_mode", "include_pad", "indexed", "return_indices"):
            boolean(getattr(self, key), key)
        check((self.kernel_size is None) != (self.output_size is None),
              "choose exactly one of kernel_size and output_size")
        check(not self.return_indices or self.mode in _EXTREMA, "only extrema have indices")
        check(self.mode in _AVERAGE or (self.divisor is None and not self.include_pad),
              "divisor options require mean or rms")
        check(not (self.include_pad or self.ceil_mode) or self.boundary == "zeros",
              "explicit pad counts and ceil windows require zero padding")
        if self.divisor is not None:
            integer(self.divisor, "divisor")
        if self.rank is not None:
            integer(self.rank, "rank", 1, 3)
        if self.power is not None:
            check(self.mode == "lp", "power requires lp")
            object.__setattr__(self, "power", scalar(self.power, "power", low=1., high=128.))
        if self.temperature is not None:
            check(self.mode in _THERMAL, "temperature requires logmeanexp or softmax")
            value = scalar(self.temperature, "temperature", low=0.)
            check(value > 0., "temperature must be positive")
            object.__setattr__(self, "temperature", value)
        padding = _padding(self.padding)
        dilation = _freeze(self.dilation, "dilation")
        object.__setattr__(self, "padding", padding)
        object.__setattr__(self, "dilation", dilation)
        if self.output_size is not None:
            size = adaptive_size(self.output_size)
            object.__setattr__(self, "output_size", size)
            check(self.boundary == "zeros" and self.stride is None and not self.ceil_mode
                  and not self.include_pad and not self.indexed and not _nontrivial(padding, 0)
                  and not _nontrivial(dilation, 1), "incompatible adaptive pooling options")
        else:
            size = _freeze(self.kernel_size, "kernel size")
            object.__setattr__(self, "kernel_size", size)
            if self.stride is not None:
                object.__setattr__(self, "stride", _freeze(self.stride, "stride"))
        if isinstance(size, tuple):
            check(self.rank is None or self.rank == len(size), "pooling rank differs from size")
            object.__setattr__(self, "rank", len(size))

    def _bind(self, x, *, temperature=None, enabled=None):
        check(temperature is None or self.mode in _THERMAL, "per-channel temperature needs a thermal mode")
        image = Image.describe(x, self.layout, self.rank)
        window = None
        if self.output_size is not None:
            target = _adaptive_target(image.extent, self.output_size)
        else:
            window = Window.resolve(image.extent, self.kernel_size, stride=self.stride or self.kernel_size,
                                    padding=self.padding, dilation=self.dilation, boundary=self.boundary,
                                    ceil_mode=self.ceil_mode)
            target = window.target
        sources = active(dict(x=image.pack(x), temperature=temperature, enabled=image.pack(enabled, mask=True)))
        return _Job(self, image, window, target, sources), sources

    def estimate(self, session, x, *, gradients=None, **options):
        job, sources = self._bind(x, **options)
        return job.requested(session, sources, gradients)

    def __call__(self, session, x, *, temperature=None, enabled=None):
        job, sources = self._bind(x, temperature=temperature, enabled=enabled)
        result = job.apply(session, sources)
        values = job.image.unpack(result.output)
        if not self.return_indices:
            return values
        indices = result.diagnostics["indices"].to(device=x.device)
        return Extrema(values, job.image.unpack(indices))


class _Job(SpatialJob):
    keys = ("x", "temperature")
    required = 1
    name = "aigpu_pool"
    size_type = _Sizes
    array_type = _Arrays
    abi_bytes = (144, 80, 64)

    def __init__(self, spec, image, window, target, sources):
        self.spec = spec
        self.image = image
        self.window = window
        self.target = target
        self.inputs = {"x": Port(image.native_shape)}
        if "temperature" in sources:
            self.inputs["temperature"] = Port((image.channels,))
        if "enabled" in sources:
            self.inputs["enabled"] = BinaryPort((image.batch, *target))
        self.outputs = {"result": Port(image.shape(target))}
        self.indices = Port(image.shape(target), torch.int64, False) if spec.return_indices else None

    def volumes(self, gradients):
        read, write = super().volumes(gradients)
        return read, write + (self.indices.nbytes if self.indices else 0)

    def host_auxiliary(self, native):
        # The C bridge validates each decoded site in a private pair of
        # FP32 words before publishing into the caller's int64 storage.
        return native.indices_bytes

    def verify_geometry(self, native):
        super().verify_geometry(native)
        require(native.indices_bytes == (self.indices.nbytes if self.indices else 0),
                "invalid native storage for extrema indices")

    def config(self, gradients):
        spec = self.spec
        adaptive = self.window is None
        if adaptive:
            window = Field(rank=len(self.target), input=Triple(*self.image.extent))
        else:
            window = self.window.native()
        controls = flags(self.image.last, "enabled" in self.inputs, adaptive, spec.ceil_mode,
                         spec.include_pad, spec.indexed, spec.return_indices)
        target = Triple(*self.target) if adaptive else Triple()
        power = (spec.power or 2.) if spec.mode == "lp" else 0.
        temperature = 0.
        if spec.mode in _THERMAL and "temperature" not in self.inputs:
            temperature = spec.temperature or 1.
        return _Shape(window, self.image.batch, self.image.channels, *self.bits(gradients),
                      controls, _MODES.index(spec.mode), target, spec.divisor or 0, power, temperature)

    def packet(self, data):
        packet = super().packet(data)
        if self.indices is not None:
            # This destination is required on replay too. Its int64
            # contents have no upstream gradient and never enter the tape.
            indices = self.indices.allocate()
            data.extra["indices"] = indices
            packet.indices = pointer(indices, Longs)
        return packet
