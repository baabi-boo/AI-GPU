# SPDX-License-Identifier: Apache-2.0
"""Shared ABI and layout handling for image-to-image operators."""

from __future__ import annotations

import ctypes as ct

from ..kernels.execution import BinaryPort, Port, U32, U64, active, check, integer, select
from .layout import Image, LAYOUTS
from .native import SpatialJob
from .window import Triple, vector


class Pair(ct.Structure):
    _fields_ = [
        ("rank", U32), ("input", Triple), ("output", Triple), ("batches", U32), ("channels", U32),
    ]


def problem_fields(*fields):
    return [("shape", Pair), ("optional", U32), ("gradients", U32), ("controls", U32),
            *((key, U32) for key in fields)]


def image_sizes(count, *sections):
    return [
        ("elements", U64 * count), ("result_elements", U64),
        *((key, U64) for key in sections),
        ("workspace_bytes", U64), ("staging_bytes", U64), ("device_bytes", U64),
    ]


def size_rank(size, rank, layout):
    """Preserve scalar shorthand without inferring rank from a single image."""
    select(layout, LAYOUTS, "layout")
    if rank is not None:
        integer(rank, "spatial rank", 1, 3)
    if isinstance(size, (tuple, list)):
        integer(len(size), "size dimensions", 1, 3)
        check(rank is None or rank == len(size), "output size and spatial rank differ")
        rank = len(size)
        size = vector(size, rank, "output size")
    else:
        integer(size, "output size")
    return size, rank


def pair(image, target):
    return Pair(len(image.extent), Triple(*image.extent), Triple(*target), image.batch, image.channels)


class Sampling:
    """Common first-order operator behavior for fixed or computed spatial shapes."""

    __slots__ = ()

    def _bind(self, x, *args, **options):
        raise NotImplementedError

    def estimate(self, session, x, *args, gradients=None, **options):
        job, sources = self._bind(x, *args, **options)
        return job.requested(session, sources, gradients)

    def __call__(self, session, x, *args, **options):
        job, sources = self._bind(x, *args, **options)
        return job.image.unpack(job.apply(session, sources).output)


class ImageJob(SpatialJob):
    required = 1

    def __init__(self, spec, image, target, sources, *, input_mask=False):
        self.spec = spec
        self.image = image
        self.target = target
        self.inputs = {"x": Port(image.native_shape)}
        for key in self.keys[1:]:
            if key in sources:
                self.inputs[key] = Port((image.channels,))
        if "enabled" in sources:
            extent = image.extent if input_mask else target
            self.inputs["enabled"] = BinaryPort((image.batch, *extent))
        self.outputs = {"result": Port(image.shape(target))}

    @classmethod
    def simple(cls, op, x, enabled, **values):
        image = Image.describe(x, op.layout, op.rank)
        target = vector(op.size, len(image.extent), "target size")
        sources = active(dict(x=image.pack(x), **values, enabled=image.pack(enabled, mask=True)))
        return cls(op, image, target, sources), sources
