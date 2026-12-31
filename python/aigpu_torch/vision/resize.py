# SPDX-License-Identifier: Apache-2.0
"""Separable image resampling and channel-wise affine output on B2."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
import math

from torch import nn

from ..kernels.execution import MAX_U32, U32, check, integer, require, select
from ..nn.base import Bound, boolean, factory_options, optional
from .layer import _plain
from .layout import Image, LAYOUTS
from .native import arrays, flags
from .sampling import ImageJob, Sampling, image_sizes, pair, problem_fields, size_rank
from .window import Triple


_MODES = ("nearest", "nearest-exact", "linear", "cubic", "lanczos3")


class _Shape(ct.Structure):
    _fields_ = problem_fields("mode")


class _Sizes(ct.Structure):
    _fields_ = [("order", Triple), ("reserved", U32)] + image_sizes(
        3, "filter_bytes", "inverse_bytes", "intermediate_bytes"
    )


class _Arrays(ct.Structure):
    _fields_ = arrays(3)


def _mode(mode, align_corners, antialias):
    select(mode, _MODES, "resampling mode")
    boolean(align_corners, "align_corners")
    boolean(antialias, "antialias")
    check(not (align_corners and antialias), "aligned corners and antialiasing are mutually exclusive")
    check(mode not in _MODES[:2] or not (align_corners or antialias),
          "nearest sampling does not take alignment or antialias options")


@dataclass(frozen=True, slots=True)
class Resize(Sampling):
    """Resize to exact spatial extents and optionally scale, shift and mask the result."""

    size: int | tuple
    mode: str = "linear"
    align_corners: bool = False
    antialias: bool = False
    layout: str = "preserve"
    rank: int | None = None

    def __post_init__(self):
        size, rank = size_rank(self.size, self.rank, self.layout)
        object.__setattr__(self, "size", size)
        object.__setattr__(self, "rank", rank)
        _mode(self.mode, self.align_corners, self.antialias)

    def _bind(self, x, *, gain=None, bias=None, enabled=None):
        return _Job.simple(self, x, enabled, gain=gain, bias=bias)


class _Job(ImageJob):
    keys = ("x", "gain", "bias")
    name = "aigpu_resize"
    size_type = _Sizes
    array_type = _Arrays
    abi_bytes = (52, 96, 72)

    def config(self, gradients):
        spec = self.spec
        controls = flags(self.image.last, "enabled" in self.inputs, spec.align_corners, spec.antialias)
        return _Shape(pair(self.image, self.target), *self.bits(gradients), controls, _MODES.index(spec.mode))

    def verify_geometry(self, native):
        rank = len(self.target)
        order = tuple(native.order)
        require(not native.reserved and sorted(order[:rank]) == list(range(rank))
                and order[rank:] == (MAX_U32,) * (3 - rank), "invalid resampling pass order")
        extents = list(self.image.extent)
        expected = 0
        for axis in order[:rank - 1]:
            extents[axis] = self.target[axis]
            expected += 8 * self.image.channels * self.image.batch * math.prod(extents)
        require(expected == native.intermediate_bytes and native.filter_bytes > 0
                and expected + native.filter_bytes + native.inverse_bytes <= native.workspace_bytes,
                "invalid resampling workspace")


def _scales(value, rank):
    factors = value if isinstance(value, (list, tuple)) else (value,) * (rank or 1)
    check(1 <= len(factors) <= 3 and (rank is None or len(factors) == rank), "invalid scale factor rank")
    result = []
    for entry in factors:
        check(type(entry) in (float, int), "expected a real scale factor")
        try:
            scale = float(entry)
        except OverflowError as exc:
            raise ValueError("scale factor exceeds FP64 range") from exc
        check(math.isfinite(scale) and 0 < scale <= MAX_U32, "invalid scale factor")
        result.append(scale)
    return tuple(result)


@dataclass(frozen=True, slots=True)
class Scale(Sampling):
    """Choose floor(input * factor), then recompute weights from the resulting sizes."""

    factor: float | tuple
    mode: str = "linear"
    align_corners: bool = False
    antialias: bool = False
    layout: str = "preserve"
    rank: int | None = None

    def __post_init__(self):
        if self.rank is not None:
            integer(self.rank, "rank", 1, 3)
        select(self.layout, LAYOUTS, "layout")
        _mode(self.mode, self.align_corners, self.antialias)
        factors = _scales(self.factor, self.rank)
        if isinstance(self.factor, (tuple, list)):
            object.__setattr__(self, "rank", len(factors))
            object.__setattr__(self, "factor", factors)
        else:
            object.__setattr__(self, "factor", factors[0])

    def resolve(self, x):
        image = Image.describe(x, self.layout, self.rank)
        factors = _scales(self.factor, len(image.extent))
        target = tuple(integer(math.floor(n * scale), "scaled extent")
                       for n, scale in zip(image.extent, factors, strict=True))
        return Resize(target, self.mode, self.align_corners, self.antialias, self.layout)

    def _bind(self, x, **options):
        return self.resolve(x)._bind(x, **options)


class ResizeNd(Bound, nn.Module):
    """A bound resize policy with optional learned per-channel output calibration."""

    def __init__(self, session, policy, *, channels=None, bias=True, device=None, dtype=None):
        super().__init__()
        self._bind(session)
        check(type(policy) in (Resize, Scale), "expected Resize or Scale")
        self.policy = policy
        boolean(bias, "bias")
        if channels is not None:
            integer(channels, "channels")
        opts = factory_options(device, dtype)
        optional(self, "gain", (channels,), opts, channels is not None)
        optional(self, "bias", (channels,), opts, channels is not None and bias)
        self.reset_parameters()

    def reset_parameters(self):
        if self.gain is not None:
            nn.init.ones_(self.gain)
        if self.bias is not None:
            nn.init.zeros_(self.bias)

    def forward(self, input, *, enabled=None):
        return self.policy(self.session, input, enabled=enabled, gain=self.gain, bias=self.bias)

    def estimate(self, input, *, enabled=None, gradients=None):
        return self.policy.estimate(self.session, input, enabled=enabled, gain=self.gain, bias=self.bias,
                                    gradients=gradients)

    @classmethod
    def from_module(cls, session, layer):
        """Adapt a plain PyTorch Upsample when extent-based weights are valid."""
        check(type(layer) in (nn.Upsample, nn.UpsamplingBilinear2d, nn.UpsamplingNearest2d),
              "expected a plain Upsample module")
        _plain(layer)
        modes = {
            "nearest": ("nearest", None), "nearest-exact": ("nearest-exact", None),
            "linear": ("linear", 1), "bilinear": ("linear", 2), "bicubic": ("cubic", 2),
            "trilinear": ("linear", 3),
        }
        check(layer.mode in modes, "unsupported upsampling mode")
        mode, rank = modes[layer.mode]
        if type(layer) is nn.UpsamplingNearest2d:
            rank = 2
        options = dict(mode=mode, rank=rank, align_corners=bool(layer.align_corners))
        check((layer.size is None) != (layer.scale_factor is None), "ambiguous size and scale_factor")
        if layer.size is not None:
            check(not layer.recompute_scale_factor, "recompute_scale_factor is incompatible with size")
            policy = Resize(layer.size, **options)
        else:
            factors = _scales(layer.scale_factor, rank)
            check(all(v.is_integer() for v in factors) or layer.recompute_scale_factor or layer.align_corners,
                  "fractional scale factors require recompute_scale_factor or aligned corners")
            policy = Scale(layer.scale_factor, **options)
        return cls(session, policy).train(layer.training)

    def extra_repr(self):
        channels = self.gain.numel() if self.gain is not None else None
        return f"{self.policy}, channels={channels}, bias={self.bias is not None}"
