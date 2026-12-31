# SPDX-License-Identifier: Apache-2.0
"""Differentiable, independently grouped deformable convolution on B2."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from math import prod

import torch

from ..kernels.execution import (
    BinaryPort, F32, FLOATS, Port, U32, U64, active, check, dims, integer, require, scalar, select,
)
from ..nn.base import boolean
from .convolution import _freeze, _padding, filter_shape
from .layout import Image, LAYOUTS
from .native import SpatialJob, arrays, flags
from .window import BORDERS, Field, Triple, Window, spatial


_MODES = ("raw", "sigmoid", "softmax")
_OPERANDS = ("x", "weight", "offset", "mask", "bias")


class _Shape(ct.Structure):
    _fields_ = [("window", Field)] + [(key, U32) for key in (
        "batches", "input", "output", "groups", "offset_groups", "optional", "gradients",
        "controls", "modulation",
    )] + [("offset_scale", F32)]


class _Sizes(ct.Structure):
    _fields_ = [
        ("output", Triple), ("rank", U32), ("elements", U64 * len(_OPERANDS)),
        ("result_elements", U64), ("stencil_bytes", U64), ("lowered_bytes", U64),
        ("scatter_bytes", U64), ("modulation_bytes", U64), ("workspace_bytes", U64),
        ("staging_bytes", U64), ("device_bytes", U64),
    ]


class _Arrays(ct.Structure):
    _fields_ = arrays(len(_OPERANDS))


@dataclass(frozen=True, slots=True)
class DeformFields:
    """Layout of a convolution's learned sample positions and tap gains.

    Fields have a channel axis before their spatial dimensions even
    for a spatial operator with channels-last inputs. A shared field
    omits the batch dimension. Tap order follows contiguous filters.
    """

    window: Window
    groups: int
    batch: int | None
    scale: float = 1.

    def __post_init__(self):
        check(type(self.window) is Window and not (self.window.transpose or self.window.ceil_mode),
              "deformation needs a forward convolution window")
        integer(self.groups, "offset groups")
        if self.batch is not None:
            integer(self.batch, "field batch")
        value = scalar(self.scale, "offset scale", low=0.)
        check(value > 0, "offset scale must be positive")
        object.__setattr__(self, "scale", value)
        integer(self.offset_channels, "offset channels")

    @property
    def _leading(self):
        return () if self.batch is None else (self.batch,)

    @property
    def offset_channels(self):
        return self.mask_channels * self.window.rank

    @property
    def mask_channels(self):
        return self.groups * self.window.taps

    @property
    def offset_shape(self):
        return (*self._leading, self.offset_channels, *self.window.target)

    @property
    def mask_shape(self):
        return (*self._leading, self.mask_channels, *self.window.target)

    @property
    def vectors_shape(self):
        return (*self._leading, self.groups, self.window.taps, self.window.rank, *self.window.target)

    def _check(self, value, shape, name):
        check(dims(value, name) == shape and value.dtype in FLOATS
              and value.device.type in ("cpu", "aigpu"), f"expected floating {name} with shape {shape}")

    def split(self, predicted, *, modulated=True, last=False):
        """Separate a predictor output with offsets followed by modulation channels."""
        boolean(modulated, "modulated")
        boolean(last, "last")
        channels = self.offset_channels + int(modulated) * self.mask_channels
        shape = (*self._leading, *self.window.target, channels) if last else (
            *self._leading, channels, *self.window.target)
        self._check(predicted, shape, "field prediction")
        axis = len(self._leading)
        if last:
            predicted = predicted.movedim(-1, axis)
        if not modulated:
            return predicted, None
        return predicted.split((self.offset_channels, self.mask_channels), axis)

    def unpack(self, offset):
        """Return a view where possible with distinct group, tap and axis indices."""
        self._check(offset, self.offset_shape, "offset")
        return offset.reshape(self.vectors_shape)

    def pack(self, vectors):
        self._check(vectors, self.vectors_shape, "displacements")
        return vectors.reshape(self.offset_shape)

    def displace(self, flow):
        """Expand one Cartesian pull flow per location to all groups and taps.

        The last flow dimension is ordered (x,y,z) up to the spatial
        rank. Values are measured in input pixels, before offset scaling.
        """
        rank = self.window.rank
        shape = (*self._leading, *self.window.target, rank)
        self._check(flow, shape, "flow")
        vectors = torch.stack(tuple(flow[..., i] for i in reversed(range(rank))), len(self._leading))
        vectors = (vectors.double() / self.scale).float()
        for _ in range(2):
            vectors = vectors.unsqueeze(len(self._leading))
        return self.pack(vectors.expand(self.vectors_shape))

    def _origin(self, device):
        # The resolved forward window bounds site * step + tap * gap
        # by the padded extent. Compute that integer exactly, even if a
        # large stride is almost cancelled by a large leading pad.
        frame = self.window
        values = []
        for index, (size, step, gap, pad, width) in enumerate(zip(
                frame.target, frame.stride, frame.dilation, frame.padding, frame.kernel, strict=True)):
            target_shape = [1] * frame.rank
            target_shape[index] = size
            tap_shape = [1] * frame.rank
            tap_shape[index] = width
            site = torch.arange(size, dtype=torch.int64, device=device).reshape(target_shape)
            tap = torch.arange(width, dtype=torch.int64, device=device).reshape(tap_shape)
            tap = tap.expand(frame.kernel).reshape((frame.taps,) + (1,) * frame.rank)
            origin = site * step - pad[0] + tap * gap
            values.append(origin.expand(frame.taps, *frame.target))
        return torch.stack(values, dim=1)

    def nominal(self, *, device=None):
        """Sampling sites before interpolation and border extension, in spatial axis order."""
        return self._origin(device).float()

    def locations(self, offset):
        """Map packed displacements to absolute input-pixel coordinates in FP32."""
        vectors = self.unpack(offset)
        return (self._origin(offset.device).double() + self.scale * vectors.double()).float()

    def from_locations(self, locations):
        """Recover packed offsets from absolute coordinates before border folding."""
        self._check(locations, self.vectors_shape, "locations")
        shifted = locations.double() - self._origin(locations.device).double()
        return self.pack((shifted / self.scale).float())


@dataclass(frozen=True, slots=True)
class DeformConv:
    """Forward 1D, 2D or 3D convolution with trainable interpolation points.

    Use raw modulation for torchvision-style masks, sigmoid for
    independent logits or softmax to distribute a unit mass per group
    and output position across the filter's taps.
    """

    stride: int | tuple = 1
    padding: int | tuple | str = 0
    dilation: int | tuple = 1
    groups: int = 1
    offset_groups: int = 1
    offset_scale: float = 1.
    boundary: str = "zeros"
    layout: str = "preserve"
    modulation: str = "raw"
    shared: bool = False
    indexed: bool = False
    lowered: bool = False

    def __post_init__(self):
        integer(self.groups, "groups")
        integer(self.offset_groups, "offset groups")
        select(self.modulation, _MODES, "modulation")
        select(self.boundary, BORDERS, "boundary")
        select(self.layout, LAYOUTS, "layout")
        for key in ("shared", "indexed", "lowered"):
            boolean(getattr(self, key), key)
        for key in ("stride", "dilation"):
            object.__setattr__(self, key, _freeze(getattr(self, key), key))
        object.__setattr__(self, "padding", _padding(self.padding))
        value = scalar(self.offset_scale, "offset scale", low=0.)
        check(value > 0., "offset scale must be positive")
        object.__setattr__(self, "offset_scale", value)

    def window(self, source, kernel_size):
        return Window.resolve(source, kernel_size, stride=self.stride, dilation=self.dilation,
                              padding=self.padding, boundary=self.boundary)

    def _describe(self, x, kernel):
        image = Image.describe(x, self.layout, len(kernel))
        check(image.channels % self.offset_groups == 0, "offset groups must divide input channels")
        check(image.channels % self.groups == 0, "convolution groups must divide input channels")
        batch = None if self.shared or image.single else image.batch
        fields = DeformFields(self.window(image.extent, kernel), self.offset_groups, batch, self.offset_scale)
        return image, fields

    def fields(self, x, kernel_size):
        return self._describe(x, spatial(kernel_size, "kernel_size"))[1]

    def _bind(self, x, offset, weight, bias=None, *, mask=None, enabled=None):
        shape = dims(weight, "weight", minimum=3, maximum=5)
        image, fields = self._describe(x, shape[2:])
        check(filter_shape(image.channels, shape[0], self.groups, shape[2:], False) == shape,
              "unexpected grouped filter dimensions")
        check(mask is not None or self.modulation == "raw", "logit modulation requires a mask")
        sources = active(dict(x=image.pack(x), weight=weight, offset=offset, mask=mask,
                              bias=bias, enabled=image.pack(enabled, mask=True)))
        return _DeformJob(self, image, fields, shape, sources), sources

    def estimate(self, session, x, offset, weight, bias=None, *, gradients=None, **options):
        job, sources = self._bind(x, offset, weight, bias, **options)
        return job.requested(session, sources, gradients)

    def __call__(self, session, x, offset, weight, bias=None, **options):
        job, sources = self._bind(x, offset, weight, bias, **options)
        return job.image.unpack(job.apply(session, sources).output)


class _DeformJob(SpatialJob):
    keys = _OPERANDS
    required = 3
    name = "aigpu_deform"
    size_type = _Sizes
    array_type = _Arrays
    abi_bytes = (136, 120, 104)

    def __init__(self, spec, image, fields, weight_shape, sources):
        self.spec = spec
        self.image = image
        self.fields = fields
        self.channels = weight_shape[0]
        self.target = fields.window.target
        self.inputs = dict(x=Port(image.native_shape), weight=Port(weight_shape),
                           offset=Port(fields.offset_shape))
        if "mask" in sources:
            self.inputs["mask"] = Port(fields.mask_shape)
        if "bias" in sources:
            self.inputs["bias"] = Port((self.channels,))
        if "enabled" in sources:
            self.inputs["enabled"] = BinaryPort((image.batch, *self.target))
        self.outputs = {"result": Port(image.shape(self.target, self.channels))}

    def config(self, gradients):
        spec = self.spec
        controls = flags(self.image.last, "enabled" in self.inputs, spec.shared, spec.indexed, spec.lowered)
        return _Shape(self.fields.window.native(), self.image.batch, self.image.channels, self.channels,
                      spec.groups, spec.offset_groups, *self.bits(gradients), controls,
                      _MODES.index(spec.modulation), spec.offset_scale)

    def verify_geometry(self, native):
        window, spec = self.fields.window, self.spec
        require(tuple(native.output) == tuple(Triple(*self.target)) and native.rank == window.rank,
                "deformation geometry differs from the requested window")
        stencil = self.inputs["offset"].elements * 32 if spec.indexed else 0
        columns = self.image.batch * self.image.channels * window.taps * window.sites * 8
        require(native.stencil_bytes == stencil and native.lowered_bytes == (columns if spec.lowered else 0),
                "unexpected deformable sampling scratch")

    def prepare(self, context, gradients):
        plan = super().prepare(context, gradients)
        native = plan.extra
        scatter = self.inputs["x"].elements * 16 if "x" in gradients else 0
        norm = 0
        if self.spec.modulation == "softmax":
            norm = (self.fields.batch or 1) * self.spec.offset_groups * prod(self.target) * 16
            if "mask" in gradients:
                norm += self.inputs["mask"].elements * 8
        require(native.scatter_bytes == scatter and native.modulation_bytes == norm
                and native.workspace_bytes == (native.stencil_bytes + native.lowered_bytes + scatter + norm),
                "unexpected deformable normalization scratch")
        return plan
