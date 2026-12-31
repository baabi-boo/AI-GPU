# SPDX-License-Identifier: Apache-2.0
"""Per-channel indexed reconstruction with deterministic collision rules."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass

import torch
from torch import nn

from ..kernels.execution import (
    Bytes, Floats, Longs, Port, active, check, integer, pointer, require, select,
)
from ..nn.base import Bound
from .layer import _plain
from .layout import Image, LAYOUTS
from .native import flags
from .sampling import ImageJob, Sampling, image_sizes, pair, problem_fields, size_rank
from .window import vector


_RULES = ("sum", "mean", "first", "last", "max", "reject")
_MODULES = (nn.MaxUnpool1d, nn.MaxUnpool2d, nn.MaxUnpool3d)


class _Shape(ct.Structure):
    _fields_ = problem_fields("collision")


class _Sizes(ct.Structure):
    _fields_ = image_sizes(2, "indices_bytes")


class _Arrays(ct.Structure):
    _fields_ = [
        ("inputs", Floats * 2), ("indices", Longs), ("upstream", Floats),
        ("enabled", Bytes), ("result", Floats), ("derivatives", Floats * 2),
    ]


@dataclass(frozen=True, slots=True)
class Unpool(Sampling):
    """Scatter into an explicit output grid. An index of -1 skips a sample."""

    size: int | tuple
    collision: str = "sum"
    layout: str = "preserve"
    rank: int | None = None

    def __post_init__(self):
        size, rank = size_rank(self.size, self.rank, self.layout)
        object.__setattr__(self, "size", size)
        object.__setattr__(self, "rank", rank)
        select(self.collision, _RULES, "collision policy")

    def _bind(self, x, indices, *, fill=None, enabled=None):
        image = Image.describe(x, self.layout, self.rank)
        target = vector(self.size, len(image.extent), "output size")
        sources = active(dict(x=image.pack(x), fill=fill, indices=image.pack(indices),
                              enabled=image.pack(enabled, mask=True)))
        return _Job(self, image, target, sources), sources


class _Job(ImageJob):
    keys = ("x", "fill")
    name = "aigpu_unpool"
    size_type = _Sizes
    array_type = _Arrays
    abi_bytes = (52, 56, 64)

    def __init__(self, spec, image, target, sources):
        super().__init__(spec, image, target, sources, input_mask=True)
        self.inputs["indices"] = Port(image.native_shape, torch.int64, False)

    def config(self, gradients):
        controls = flags(self.image.last, "enabled" in self.inputs)
        return _Shape(pair(self.image, self.target), *self.bits(gradients), controls,
                      _RULES.index(self.spec.collision))

    def verify_geometry(self, native):
        require(self.inputs["indices"].nbytes == native.indices_bytes, "unexpected index storage")

    def host_auxiliary(self, native):
        # Unpool sends each signed index as two exact base-65536
        # digits. The host packing vector coexists with staged int64s.
        return native.indices_bytes

    def packet(self, data):
        packet = super().packet(data)
        packet.indices = pointer(data.inputs["indices"], Longs)
        return packet


class MaxUnpoolNd(Bound, nn.Module):
    """Resolve PyTorch-style unpool extents and reject ambiguous writes by default."""

    def __init__(self, session, kernel_size, *, stride=None, padding=0, rank=None,
                 collision="reject", layout="preserve"):
        super().__init__()
        self._bind(session)
        select(layout, LAYOUTS, "layout")
        select(collision, _RULES, "collision policy")
        if isinstance(kernel_size, (tuple, list)) and rank is None:
            rank = len(kernel_size)
        self.rank = integer(rank, "rank", 1, 3)
        self.kernel_size = vector(kernel_size, self.rank, "kernel_size")
        self.stride = self.kernel_size if stride is None else vector(stride, self.rank, "stride")
        self.padding = vector(padding, self.rank, "padding", 0)
        self.collision = collision
        self.layout = layout

    @classmethod
    def from_module(cls, session, layer, *, collision="reject"):
        check(type(layer) in _MODULES, "expected a plain PyTorch MaxUnpool layer")
        _plain(layer)
        rank = _MODULES.index(type(layer)) + 1
        result = cls(session, layer.kernel_size, stride=layer.stride, padding=layer.padding,
                     rank=rank, collision=collision)
        return result.train(layer.training)

    def resolve(self, input, output_size=None):
        image = Image.describe(input, self.layout, self.rank)
        target = tuple((n - 1) * step + k - 2 * pad for n, step, k, pad in
                       zip(image.extent, self.stride, self.kernel_size, self.padding, strict=True))
        if output_size is not None:
            chosen = image.output_size(output_size, image.channels)
            chosen = vector(chosen, self.rank, "output_size")
            check(all(abs(a - b) < s for a, b, s in zip(target, chosen, self.stride, strict=True)),
                  "unpool output_size differs from default by a full stride or more")
            target = chosen
        return Unpool(target, self.collision, self.layout)

    def forward(self, input, indices, output_size=None, *, fill=None, enabled=None):
        return self.resolve(input, output_size)(self.session, input, indices, fill=fill, enabled=enabled)

    def extra_repr(self):
        return (f"kernel_size={self.kernel_size}, stride={self.stride}, padding={self.padding}, "
                f"collision={self.collision}, layout={self.layout}")
