# SPDX-License-Identifier: Apache-2.0
"""Checked receptive fields for the B2 spatial operators."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from math import prod

from ..kernels.execution import U32, check, integer, select
from ..nn.base import boolean


BORDERS = ("zeros", "replicate", "reflect", "circular")
Triple = U32 * 3


class Field(ct.Structure):
    _fields_ = [
        ("rank", U32), ("boundary", U32),
        ("input", Triple), ("kernel", Triple), ("stride", Triple), ("dilation", Triple),
        ("before", Triple), ("after", Triple), ("output_padding", Triple), ("reserved", U32),
    ]


def vector(value, rank, label, minimum=1):
    if type(value) is int:
        value = (value,) * rank
    check(isinstance(value, (list, tuple)) and len(value) == rank,
          f"{label} requires one integer or exactly {rank} entries")
    return tuple(integer(n, label, minimum) for n in value)


def spatial(value, label):
    check(isinstance(value, (list, tuple)) and 1 <= len(value) <= 3,
          f"expected one to three dimensions in {label}")
    return vector(value, len(value), label)


def _pads(padding, extent, kernel, stride, dilation):
    rank = len(extent)
    if isinstance(padding, str):
        select(padding, ("valid", "same", "same_lower"), "padding")
        if padding == "valid":
            return ((0, 0),) * rank
        pads = []
        for n, k, s, d in zip(extent, kernel, stride, dilation, strict=True):
            total = max(0, (k - 1) * d - (n - 1) % s)
            half = total // 2
            other = integer(total - half, "same padding", 0)
            pads.append((half, other) if padding == "same" else (other, half))
        return tuple(pads)
    if isinstance(padding, (tuple, list)) and padding and isinstance(padding[0], (tuple, list)):
        check(len(padding) == rank, "padding requires a before/after pair for every axis")
        check(all(isinstance(pair, (tuple, list)) for pair in padding), "mixed padding syntax")
        return tuple(vector(pair, 2, "padding", 0) for pair in padding)
    return tuple((p, p) for p in vector(padding, rank, "padding", 0))


@dataclass(frozen=True, slots=True)
class Window:
    """A resolved, immutable relation between two spatial grids.

    Padding pairs follow axis order, outermost to innermost. A transposed
    relation uses the same taps, dilation, strides and boundary mapping.
    """

    source: tuple[int, ...]
    kernel: tuple[int, ...]
    stride: tuple[int, ...]
    padding: tuple[tuple[int, int], ...]
    dilation: tuple[int, ...]
    boundary: str
    transpose: bool
    output_padding: tuple[int, ...]
    ceil_mode: bool = False

    def __post_init__(self):
        check(type(self.source) is tuple, "source must be a tuple")
        spatial(self.source, "source")
        for label in ("kernel", "stride", "dilation", "output_padding"):
            value = getattr(self, label)
            check(type(value) is tuple, f"{label} must be a tuple")
            vector(value, self.rank, label, 0 if label == "output_padding" else 1)
        check(type(self.padding) is tuple and len(self.padding) == self.rank, "expected padding by axis")
        for pair in self.padding:
            check(type(pair) is tuple, "expected a padding pair")
            vector(pair, 2, "padding", 0)
        boolean(self.transpose, "transpose")
        boolean(self.ceil_mode, "ceil_mode")
        select(self.boundary, BORDERS, "boundary")
        check(not self.ceil_mode or (self.boundary == "zeros" and not self.transpose),
              "ceil_mode requires direct zero-padded sampling")
        for step, extra in zip(self.stride, self.output_padding, strict=True):
            check(extra < step and (extra == 0 or self.transpose),
                  "output_padding requires a transpose and must be smaller than stride")
        target = self.target
        if self.boundary == "reflect":
            domain = target if self.transpose else self.source
            check(all(max(pad) < n for n, pad in zip(domain, self.padding, strict=True)),
                  "reflection must use less than the unpadded extent")

    @classmethod
    def resolve(cls, source, kernel_size, *, stride=1, padding=0, dilation=1,
                boundary="zeros", transpose=False, output_padding=0,
                output_size=None, ceil_mode=False):
        extent = spatial(source, "source")
        rank = len(extent)
        taps = vector(kernel_size, rank, "kernel_size")
        steps = vector(stride, rank, "stride")
        gaps = vector(dilation, rank, "dilation")
        extras = vector(output_padding, rank, "output_padding", 0)
        check(not transpose or not isinstance(padding, str) or padding == "valid",
              "use explicit padding for transposed same windows")
        widths = _pads(padding, extent, taps, steps, gaps)
        if output_size is not None:
            check(transpose, "output_size selects a transpose")
            chosen = vector(output_size, rank, "output_size")
            extras = tuple(size + sum(pad) - (n - 1) * s - (k - 1) * d - 1
                           for size, pad, n, s, k, d in zip(chosen, widths, extent, steps, taps,
                                                            gaps, strict=True))
        return cls(extent, taps, steps, widths, gaps, boundary, transpose, extras, ceil_mode)

    @property
    def rank(self):
        return len(self.source)

    @property
    def spans(self):
        return tuple((k - 1) * d + 1 for k, d in zip(self.kernel, self.dilation, strict=True))

    @property
    def target(self):
        shape = []
        for n, k, s, (low, high), extra in zip(self.source, self.spans, self.stride,
                                               self.padding, self.output_padding, strict=True):
            if self.transpose:
                out = (n - 1) * s + k + extra - low - high
            elif self.ceil_mode:
                out = (n + low + high + s - 1 - k) // s + 1
                out = min(out, (n + low - 1) // s + 1)
                integer(max(0, (out - 1) * s + k - low - n), "trailing pad", 0)
            else:
                out = (n + low + high - k) // s + 1
            shape.append(integer(out, "output extent"))
        return tuple(shape)

    @property
    def taps(self):
        return prod(self.kernel)

    @property
    def sites(self):
        return prod(self.target)

    def adjoint(self):
        """Reverse the incidence relation, recovering the exact original extent."""
        check(not self.ceil_mode, "ceil mode produces a partial final window")
        return self.resolve(self.target, self.kernel, stride=self.stride, padding=self.padding,
                            dilation=self.dilation, boundary=self.boundary, transpose=not self.transpose,
                            output_size=None if self.transpose else self.source)

    def native(self):
        low, high = zip(*self.padding, strict=True)
        return Field(self.rank, BORDERS.index(self.boundary), Triple(*self.source),
                     Triple(*self.kernel), Triple(*self.stride), Triple(*self.dilation),
                     Triple(*low), Triple(*high), Triple(*self.output_padding), 0)

    def receptive_field(self, point):
        """Bounding intervals [begin, end) in the unextended input coordinate frame."""
        check(not self.transpose, "transpose maps an input to an output region")
        coords = vector(point, self.rank, "point", minimum=0)
        check(all(x < n for x, n in zip(coords, self.target, strict=True)),
              "point outside output grid")
        return tuple((x * s - pad[0], x * s - pad[0] + width)
                     for x, s, pad, width in zip(coords, self.stride, self.padding, self.spans, strict=True))
