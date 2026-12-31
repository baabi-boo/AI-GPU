# SPDX-License-Identifier: Apache-2.0
"""Multiscale image decomposition, blending and learned top-down features."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass

import torch
from torch import nn

from ..kernels.execution import FLOATS, check, integer, select
from ..nn.base import Bound, boolean
from .convolution import Convolution
from .layer import ConvNd
from .layout import Image, LAYOUTS
from .resize import Resize
from .window import vector


def _image(value, layout, rank):
    info = Image.describe(value, layout, rank)
    check(value.device.type in ("cpu", "aigpu") and value.dtype in FLOATS,
          "pyramid values must be floating CPU or aigpu images")
    return info


def _compatible(image, other, value, tensor, *, channels=True):
    check(image.batch == other.batch and image.single == other.single,
          "inconsistent pyramid batch dimensions")
    check(len(image.extent) == len(other.extent), "inconsistent spatial rank")
    check(value.device == tensor.device and value.dtype == tensor.dtype,
          "pyramid images must share device and dtype")
    check(not channels or image.channels == other.channels, "pyramid channels must agree")


@dataclass(frozen=True, slots=True, eq=False)
class Bands:
    """Fine-to-coarse residuals and the final low-frequency approximation."""

    details: tuple[torch.Tensor, ...]
    coarse: torch.Tensor

    def tensors(self):
        return (*self.details, self.coarse)

    def detach(self):
        return Bands(tuple(x.detach() for x in self.details), self.coarse.detach())

    def map(self, function):
        """Apply function(level, tensor) to each residual and then the approximation."""
        result = tuple(function(i, x) for i, x in enumerate(self.tensors()))
        return Bands(result[:-1], result[-1])


@dataclass(frozen=True, slots=True)
class Pyramid:
    """Ceiling-sized anti-aliased levels with an explicit synthesis filter."""

    levels: int
    factor: int | tuple = 2
    reduction: str = "linear"
    expansion: str = "linear"
    layout: str = "preserve"
    rank: int | None = None

    def __post_init__(self):
        integer(self.levels, "number of pyramid reductions", 1, 32)
        select(self.layout, LAYOUTS, "layout")
        select(self.reduction, ("linear", "cubic", "lanczos3"), "reduction filter")
        select(self.expansion, ("nearest", "nearest-exact", "linear", "cubic", "lanczos3"),
               "expansion filter")
        if self.rank is not None:
            integer(self.rank, "spatial rank", 1, 3)
        if isinstance(self.factor, (list, tuple)):
            rank = integer(len(self.factor), "factor rank", 1, 3)
            check(self.rank is None or self.rank == rank, "downsampling factor rank mismatch")
            factors = vector(self.factor, rank, "factor")
            check(any(n > 1 for n in factors), "a pyramid needs at least one decimated axis")
            object.__setattr__(self, "rank", rank)
            object.__setattr__(self, "factor", factors)
        else:
            integer(self.factor, "factor", 2)

    def shapes(self, image):
        shape = _image(image, self.layout, self.rank).extent
        factors = vector(self.factor, len(shape), "factor")
        sizes = [shape]
        for _ in range(self.levels):
            children = tuple((n + factor - 1) // factor for n, factor in zip(shape, factors, strict=True))
            check(children != shape, "too many pyramid levels for this image")
            shape = children
            sizes.append(shape)
        return tuple(sizes)

    def lowpasses(self, session, image):
        """Return the original and every downsampled image consecutively."""
        sizes = self.shapes(image)
        outputs = [image]
        for size in sizes[1:]:
            reduce = Resize(size, self.reduction, antialias=True, layout=self.layout)
            outputs.append(reduce(session, outputs[-1]))
        return tuple(outputs)

    def _expand(self, session, x, size):
        return Resize(size, self.expansion, layout=self.layout)(session, x)

    def decompose(self, session, image):
        """Subtract an upsampled approximation from every finer level."""
        heights = self.shapes(image)
        scales = self.lowpasses(session, image)
        details = tuple(fine - self._expand(session, small, size)
                        for fine, small, size in zip(scales[:-1], scales[1:], heights[:-1], strict=True))
        return Bands(details, scales[-1])

    def _check_bands(self, bands):
        check(type(bands) is Bands and type(bands.details) is tuple and len(bands.details) == self.levels,
              "inconsistent pyramid level count")
        first = bands.details[0]
        info = _image(first, self.layout, self.rank)
        sizes = self.shapes(first)
        for value, shape in zip(bands.tensors(), sizes, strict=True):
            other = _image(value, self.layout, self.rank)
            _compatible(info, other, first, value)
            check(other.extent == shape, "pyramid level has the wrong size")
        return sizes

    def reconstruct(self, session, bands):
        sizes = self._check_bands(bands)
        current = bands.coarse
        for i in reversed(range(self.levels)):
            current = bands.details[i] + self._expand(session, current, sizes[i])
        return current

    def blend(self, session, left, right, mask):
        """Use a low-pass mask pyramid for a smooth multiband composite.

        A mask of one retains the left image. One-channel masks
        broadcast over all channels. Mask values are differentiable.
        """
        info = _image(left, self.layout, self.rank)
        other = _image(right, self.layout, self.rank)
        selection = _image(mask, self.layout, self.rank)
        _compatible(info, other, left, right)
        _compatible(info, selection, left, mask, channels=False)
        check(info.extent == other.extent == selection.extent, "blend requires matching image sizes")
        check(selection.channels in (1, info.channels), "mask must have one or all channels")
        weights = self.lowpasses(session, mask)
        a = self.decompose(session, left)
        b = self.decompose(session, right)
        # Preserve both endpoints even if a fine and coarse value
        # differ by more than a mantissa or span the FP32 range.
        parts = tuple(m * x + (1. - m) * y
                      for x, y, m in zip(a.tensors(), b.tensors(), weights, strict=True))
        return self.reconstruct(session, Bands(parts[:-1], parts[-1]))


class FeaturePyramid(Bound, nn.Module):
    """Merge backbone images by adding an upsampled path to each lateral projection.

    The input and output mappings run from the finest to the coarsest
    resolution. Convolutions share output width across all levels.
    """

    def __init__(self, session, channels, width, *, rank=2, layout="preserve", mode="nearest",
                 bias=True, activation="identity", extra_levels=0, device=None, dtype=None):
        super().__init__()
        self._bind(session)
        check(isinstance(channels, Mapping) and len(channels) >= 1, "expected an ordered channel mapping")
        self.rank = integer(rank, "spatial rank", 1, 3)
        self.width = integer(width, "feature width")
        self.extra_levels = integer(extra_levels, "additional levels", 0, 32)
        self.names = tuple(channels)
        check(all(isinstance(name, str) and name for name in self.names), "empty or invalid feature name")
        self.extra_names = tuple(f"extra{i + 1}" for i in range(extra_levels))
        check(not set(self.names).intersection(self.extra_names), "feature name collision")
        self.channels = tuple(integer(channels[key], "channel width") for key in self.names)
        select(layout, LAYOUTS, "layout")
        self.layout = layout
        select(mode, ("nearest", "nearest-exact", "linear", "cubic", "lanczos3"), "upsampling mode")
        self.mode = mode
        options = dict(rank=rank, bias=boolean(bias, "bias"), device=device, dtype=dtype)
        lateral = Convolution(layout=layout)
        smooth = Convolution(layout=layout, padding=1, activation=activation)
        lower = Convolution(layout=layout, stride=2, padding=1, activation=activation)
        self.lateral = nn.ModuleList(ConvNd(session, c, width, 1, spec=lateral, **options)
                                     for c in self.channels)
        self.smooth = nn.ModuleList(ConvNd(session, width, width, 3, spec=smooth, **options)
                                    for _ in self.channels)
        self.extra = nn.ModuleList(ConvNd(session, width, width, 3, spec=lower, **options)
                                   for _ in self.extra_names)

    def _validate(self, inputs):
        check(isinstance(inputs, Mapping) and tuple(inputs) == self.names, "feature key order differs")
        first = inputs[self.names[0]]
        base = _image(first, self.layout, self.rank)
        check(not base.single, "feature pyramids require batched inputs")
        grids = []
        for name, channels in zip(self.names, self.channels, strict=True):
            tensor = inputs[name]
            current = _image(tensor, self.layout, self.rank)
            _compatible(base, current, first, tensor, channels=False)
            check(current.channels == channels, f"unexpected number of channels at {name}")
            if grids:
                check(all(a >= b for a, b in zip(grids[-1], current.extent, strict=True)),
                      "feature grids must be ordered fine to coarse")
            grids.append(current.extent)
        return grids

    def forward(self, inputs):
        grids = self._validate(inputs)
        outputs = {}
        carry = None
        for level in reversed(range(len(self.names))):
            name = self.names[level]
            if carry is not None:
                resize = Resize(grids[level], mode=self.mode, layout=self.layout)
                carry = resize(self.session, carry)
            carry = self.lateral[level](inputs[name], residual=carry)
            outputs[name] = self.smooth[level](carry)
        result = OrderedDict((name, outputs[name]) for name in self.names)
        last = outputs[self.names[-1]]
        for name, layer in zip(self.extra_names, self.extra, strict=True):
            last = layer(last)
            result[name] = last
        return result

    def extra_repr(self):
        return f"names={self.names}, width={self.width}, rank={self.rank}, layout={self.layout}, mode={self.mode}"
