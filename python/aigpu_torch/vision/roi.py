# SPDX-License-Identifier: Apache-2.0
"""B2 region-of-interest alignment, pooling and coordinate gradients."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from math import prod
from numbers import Real

import torch
from torch import nn

from ..kernels.execution import (
    BinaryPort, F32, FLOATS, Port, U32, U64, active, check, dims, integer, require, scalar, select,
)
from ..nn.base import Bound, boolean
from .layout import Image, LAYOUTS, image_shape
from .native import SpatialJob, arrays, flags
from .window import BORDERS, Triple, spatial, vector


_OPERANDS = ("x", "boxes", "offset", "weight")
_MODES = ("align", "align_max", "pool", "pool_mean")
_BOUNDARIES = (*BORDERS, "clip")


class _Shape(ct.Structure):
    _fields_ = [
        ("rank", U32), ("image", Triple), ("pooled", Triple), ("samples", Triple),
        ("batches", U32), ("channels", U32), ("regions", U32), ("groups", U32),
        ("optional", U32), ("gradients", U32), ("controls", U32), ("mode", U32),
        ("boundary", U32), ("sample_limit", U32), ("scale", F32 * 3), ("offset_scale", F32),
    ]


class _Sizes(ct.Structure):
    _fields_ = [
        ("channels", U32), ("columns", U32), ("elements", U64 * len(_OPERANDS)),
        ("result_elements", U64), ("table_bytes", U64), ("winner_bytes", U64),
        ("scatter_bytes", U64), ("reduction_bytes", U64), ("workspace_bytes", U64),
        ("staging_bytes", U64), ("device_bytes", U64),
    ]


class _Arrays(ct.Structure):
    _fields_ = arrays(len(_OPERANDS))


def _positive(value, name):
    result = scalar(value, name, low=0.)
    check(result > 0., f"{name} must be positive")
    return result


def _scales(value, rank):
    if isinstance(value, Real):
        value = (value,) * rank
    check(isinstance(value, (tuple, list)) and len(value) == rank,
          "expected a spatial scale for each axis")
    return tuple(_positive(v, "spatial scale") for v in value)


def pack_boxes(boxes):
    """Prefix each per-image coordinate matrix by its batch ID.

    Empty matrices are allowed for individual images. Convert IDs
    and coordinates to FP32 before concatenation so BF16 and FP16
    batch indices cannot collide. At least one region is required.
    """
    check(isinstance(boxes, (list, tuple)) and boxes, "expected a nonempty list of box tensors")
    check(len(boxes) <= (1 << 24) + 1, "batch index would lose precision")
    device = None
    columns = None
    rows = 0
    for item in boxes:
        check(type(item) in (torch.Tensor, nn.Parameter) and item.layout == torch.strided
              and not item.is_nested and item.ndim == 2 and item.dtype in FLOATS
              and item.device.type in ("cpu", "aigpu"), "expected a dense floating box matrix")
        if device is None:
            device = item.device
            columns = item.shape[1]
            check(columns in (2, 4, 5, 6), "unexpected number of box coordinates")
        check(item.device == device and item.shape[1] == columns, "inconsistent box matrices")
        rows += item.shape[0]
    integer(rows, "number of boxes")
    joined = []
    for index, item in enumerate(boxes):
        batch = torch.full((item.shape[0], 1), float(index), device=device, dtype=torch.float32)
        joined.append(torch.cat((batch, item.float()), dim=1))
    return torch.cat(joined, dim=0)


def _boxes(boxes, batch, columns):
    if isinstance(boxes, (list, tuple)):
        check(len(boxes) == batch, "provide a box matrix for every image")
        boxes = pack_boxes(boxes)
    n, width = dims(boxes, "boxes", minimum=2, maximum=2)
    check(width == columns, "unexpected number of box coordinates")
    return boxes, n


@dataclass(frozen=True, slots=True)
class ROI:
    """Pool one output grid for each box. Sizes and scales follow spatial axis order.

    Boxes and offsets use Cartesian order. A box row is a batch
    index followed by lower and upper corners, or by center, width,
    height and angle for a rotated 2D rectangle.
    """

    size: tuple
    mode: str = "align"
    scale: float | tuple = 1.
    samples: int | tuple = 0
    sample_limit: int | None = None
    aligned: bool = False
    boundary: str = "clip"
    rotated: bool = False
    clockwise: bool = False
    degrees: bool = False
    layout: str = "preserve"
    position_sensitive: bool = False
    groups: int = 1
    offset_scale: float = 1.
    sigmoid: bool = False
    indexed: bool = False

    def __post_init__(self):
        object.__setattr__(self, "size", spatial(self.size, "pooled size"))
        select(self.mode, _MODES, "region operation")
        select(self.boundary, _BOUNDARIES, "region boundary")
        select(self.layout, LAYOUTS, "layout")
        for label in ("aligned", "rotated", "clockwise", "degrees", "position_sensitive",
                      "sigmoid", "indexed"):
            boolean(getattr(self, label), label)
        integer(self.groups, "field groups")
        check(not self.rotated or self.rank == 2, "rotated regions require 2D images")
        check(self.rotated or not (self.clockwise or self.degrees), "angle options require rotated boxes")
        object.__setattr__(self, "offset_scale", _positive(self.offset_scale, "offset scale"))
        object.__setattr__(self, "scale", _scales(self.scale, self.rank))
        object.__setattr__(self, "samples", vector(self.samples, self.rank, "sample grid", 0))
        limit = self.sample_limit
        if self.quantized:
            check(not (self.rotated or self.indexed or self.aligned or any(self.samples))
                  and self.boundary == "clip", "integer region pooling only accepts clipped bins")
            limit = 0 if limit is None else integer(limit, "sample limit", 0, 0)
        else:
            minimum = prod(max(1, s) for s in self.samples)
            if limit is None:
                limit = minimum if all(self.samples) else max(256, minimum)
            integer(limit, "sample limit", minimum)
        object.__setattr__(self, "sample_limit", limit)

    @property
    def rank(self):
        return len(self.size)

    @property
    def columns(self):
        return 6 if self.rotated else 1 + 2 * self.rank

    @property
    def quantized(self):
        return self.mode in ("pool", "pool_mean")

    def output_channels(self, channels):
        integer(channels, "input channels")
        if self.position_sensitive:
            bins = prod(self.size)
            check(channels % bins == 0, "position-sensitive channels must divide into pooled bins")
            channels //= bins
        check(channels % self.groups == 0, "field groups must divide the output channels")
        return channels

    def _bind(self, x, boxes, *, offset=None, weight=None, enabled=None):
        image = Image.describe(x, self.layout, self.rank)
        check(not image.single, "expected a batch of images")
        check(not self.quantized or offset is None, "offsets require region alignment")
        check(not self.sigmoid or weight is not None, "sigmoid requires per-bin logits")
        boxes, regions = _boxes(boxes, image.batch, self.columns)
        values = active(dict(x=image.pack(x), boxes=boxes, offset=offset, weight=weight, enabled=enabled))
        return _RegionJob(self, image, regions, values), values

    def estimate(self, session, x, boxes, *, gradients=None, **options):
        job, inputs = self._bind(x, boxes, **options)
        return job.requested(session, inputs, gradients)

    def __call__(self, session, x, boxes, **options):
        job, inputs = self._bind(x, boxes, **options)
        return job.image.unpack(job.apply(session, inputs).output)


class RegionPool(Bound, nn.Module):
    """Module form of a single ROI operation."""

    def __init__(self, session, spec):
        super().__init__()
        self._bind(session)
        check(type(spec) is ROI, "expected an ROI policy")
        self.spec = spec

    def forward(self, input, boxes, *, offset=None, weight=None, enabled=None):
        return self.spec(self.session, input, boxes, offset=offset, weight=weight, enabled=enabled)

    def estimate(self, input, boxes, *, offset=None, weight=None, enabled=None, gradients=None):
        return self.spec.estimate(self.session, input, boxes, offset=offset, weight=weight,
                                  enabled=enabled, gradients=gradients)

    def extra_repr(self):
        return repr(self.spec)


class _RegionJob(SpatialJob):
    name = "aigpu_roi"
    keys = _OPERANDS
    required = 2
    size_type = _Sizes
    array_type = _Arrays
    abi_bytes = (96, 104, 88)

    def __init__(self, spec, image, regions, values):
        self.spec = spec
        self.image = image
        self.regions = regions
        self.target = spec.size
        self.channels = spec.output_channels(image.channels)
        self.inputs = dict(x=Port(image.native_shape),
                           boxes=Port((regions, spec.columns), differentiable=not spec.quantized))
        if "offset" in values:
            self.inputs["offset"] = Port((regions, spec.groups, spec.rank, *spec.size))
        if "weight" in values:
            self.inputs["weight"] = Port((regions, spec.groups, *spec.size))
        if "enabled" in values:
            self.inputs["enabled"] = BinaryPort((regions,))
        shape = image_shape(regions, self.channels, spec.size, image.last)
        self.outputs = {"result": Port(shape)}

    def config(self, gradients):
        spec = self.spec
        controls = flags(self.image.last, "enabled" in self.inputs, spec.aligned, spec.position_sensitive,
                         spec.rotated, spec.clockwise, spec.degrees, spec.indexed, spec.sigmoid)
        scale = spec.offset_scale if "offset" in self.inputs else 0.
        return _Shape(spec.rank, Triple(*self.image.extent), Triple(*spec.size), Triple(*spec.samples),
                      self.image.batch, self.image.channels, self.regions, spec.groups, *self.bits(gradients),
                      controls, _MODES.index(spec.mode), _BOUNDARIES.index(spec.boundary), spec.sample_limit,
                      (F32 * 3)(*spec.scale), scale)

    def verify_geometry(self, native):
        require(native.channels == self.channels and native.columns == self.spec.columns,
                "unexpected native region geometry")

    def prepare(self, context, gradients):
        plan = super().prepare(context, gradients)
        spec = self.spec
        native = plan.extra
        fields = self.regions * spec.groups * prod(spec.size)
        table = fields * spec.sample_limit * (1 + 4 * spec.rank) * 8 if spec.indexed else 0
        winner = spec.mode in ("align_max", "pool") and any(k in gradients for k in ("x", "boxes", "offset"))
        count = self.outputs["result"].elements
        winners = count * 8 if winner else 0
        scatter = self.inputs["x"].elements * 16 if "x" in gradients else 0
        reduction = count * 8 if "weight" in gradients else 0
        if "boxes" in gradients:
            reduction += fields * (spec.columns - 1) * 16
        require((table, winners, scatter, reduction) == (
            native.table_bytes, native.winner_bytes, native.scatter_bytes, native.reduction_bytes)
            and table + winners + scatter + reduction == native.workspace_bytes,
            "native region scratch allocation differs")
        return plan
