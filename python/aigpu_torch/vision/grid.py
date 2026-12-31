# SPDX-License-Identifier: Apache-2.0
"""Differentiable coordinate generation and dynamic grid sampling on B2."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass
from math import prod

from ..kernels.execution import BinaryPort, Port, U32, active, check, dims, integer, require, select
from ..nn.base import boolean
from .layout import Image, LAYOUTS
from .native import SpatialJob, arrays, flags
from .sampling import Sampling, image_sizes, pair, problem_fields, size_rank
from .window import BORDERS, Triple, spatial, vector


_MODES = ("nearest", "linear", "cubic")
_UNITS = ("normalized", "pixels")


class _Sample(ct.Structure):
    _fields_ = problem_fields("mode", "boundary")


class _SampleSizes(ct.Structure):
    _fields_ = image_sizes(4, "stencil_bytes", "scatter_bytes", "coordinate_bytes")


class _SampleArrays(ct.Structure):
    _fields_ = arrays(4)


class _Generate(ct.Structure):
    _fields_ = [
        ("rank", U32), ("output", Triple), ("batches", U32),
        ("optional", U32), ("gradients", U32), ("controls", U32),
    ]


class _GenerateSizes(ct.Structure):
    _fields_ = image_sizes(2)


class _GenerateArrays(ct.Structure):
    _fields_ = arrays(2)


def matrix_shape(matrix):
    """Return spatial rank and optional batch for a normalized pull transform."""
    shape = dims(matrix, "matrix", minimum=2, maximum=3)
    rank = integer(shape[-2], "affine matrix rank", 1, 3)
    check(shape[-1] == rank + 1, "affine matrix needs a final translation column")
    return rank, shape[0] if len(shape) == 3 else None


def field_shape(field):
    """Return output grid and optional batch for a component-last vector field."""
    shape = dims(field, "field", minimum=2, maximum=5)
    rank = integer(shape[-1], "field components", 1, 3)
    check(len(shape) in (rank + 1, rank + 2), "field rank disagrees with its last dimension")
    return shape[-rank - 1:-1], shape[0] if len(shape) == rank + 2 else None


@dataclass(frozen=True, slots=True)
class _Mapping:
    batch: int
    target: tuple[int, ...]
    shared_matrix: bool
    shared_field: bool

    @classmethod
    def resolve(cls, requested, batches, matrix, field, enabled):
        target = spatial(requested, "target grid")
        rank = len(target)
        counts = []
        if batches is not None:
            counts.append(integer(batches, "batch count"))
        shared_matrix = shared_field = False
        if matrix is not None:
            features, n = matrix_shape(matrix)
            check(features == rank, "affine matrix does not match spatial rank")
            shared_matrix = n is None
            if n is not None:
                counts.append(n)
        if field is not None:
            grid, n = field_shape(field)
            check(grid == target, "field does not cover the requested output grid")
            shared_field = n is None
            if n is not None:
                counts.append(n)
        if enabled is not None:
            size = dims(enabled, "enabled", minimum=rank + 1, maximum=rank + 1)
            check(size[1:] == target, "enabled must mask the output grid")
            counts.append(size[0])
        check(len(set(counts)) <= 1, "inconsistent batch dimensions for grid operands")
        return cls(counts[0] if counts else 1, target, shared_matrix, shared_field)

    @property
    def rank(self):
        return len(self.target)

    def ports(self, sources):
        ports = {}
        if "field" in sources:
            prefix = () if self.shared_field else (self.batch,)
            ports["field"] = Port((*prefix, *self.target, self.rank))
        if "matrix" in sources:
            prefix = () if self.shared_matrix else (self.batch,)
            ports["matrix"] = Port((*prefix, self.rank, self.rank + 1))
        if "enabled" in sources:
            ports["enabled"] = BinaryPort((self.batch, *self.target))
        return ports

    def controls(self, aligned, mask, *, last=False, offset=False, pixels=False):
        return flags(last, mask, aligned, offset, pixels, self.shared_field, self.shared_matrix)


@dataclass(frozen=True, slots=True)
class AffineGrid:
    """Generate normalized [N,*size,D] coordinates from an affine map.

    The input matrix maps normalized output points into the source
    image's normalized coordinates, with the innermost axis first.
    A field adds a displacement in the same frame.
    """

    size: tuple[int, ...]
    align_corners: bool = False
    batches: int | None = None

    def __post_init__(self):
        object.__setattr__(self, "size", spatial(self.size, "output size"))
        boolean(self.align_corners, "align_corners")
        if self.batches is not None:
            integer(self.batches, "batches")

    def _bind(self, matrix, *, field=None, enabled=None):
        check(matrix is not None, "affine grid needs a matrix")
        mapping = _Mapping.resolve(self.size, self.batches, matrix, field, enabled)
        values = active(dict(matrix=matrix, field=field, enabled=enabled))
        return _GenerateJob(mapping, self.align_corners, values), values

    def estimate(self, session, matrix, *, gradients=None, **options):
        job, values = self._bind(matrix, **options)
        return job.requested(session, values, gradients)

    def __call__(self, session, matrix, *, field=None, enabled=None):
        job, values = self._bind(matrix, field=field, enabled=enabled)
        return job.apply(session, values).output


class _GenerateJob(SpatialJob):
    keys = ("matrix", "field")
    required = 1
    name = "aigpu_affine_grid"
    size_type = _GenerateSizes
    array_type = _GenerateArrays
    abi_bytes = (32, 48, 56)

    def __init__(self, mapping, aligned, sources):
        self.mapping = mapping
        self.aligned = aligned
        ports = mapping.ports(sources)
        self.inputs = {name: ports[name] for name in sources}
        self.outputs = {"result": Port((mapping.batch, *mapping.target, mapping.rank))}

    def config(self, gradients):
        m = self.mapping
        controls = m.controls(self.aligned, "enabled" in self.inputs)
        return _Generate(m.rank, Triple(*m.target), m.batch, *self.bits(gradients), controls)

    def verify_geometry(self, native):
        require(native.workspace_bytes == 0, "affine generation uses unexpected scratch")

    def result_type(self, key, source):
        return source["matrix"].dtype


@dataclass(frozen=True, slots=True)
class GridSample(Sampling):
    """Sample one to three dimensions using an affine map, a field or both.

    If no size is given, infer it from the field or use the image grid.
    Matrix coefficients are normalized. Units and offset refer only
    to the optional field. Supplying both operands requires offset=True.
    """

    size: tuple | int | None = None
    mode: str = "linear"
    boundary: str = "zeros"
    align_corners: bool = False
    offset: bool = False
    units: str = "normalized"
    layout: str = "preserve"
    rank: int | None = None

    def __post_init__(self):
        select(self.mode, _MODES, "interpolation")
        select(self.boundary, BORDERS, "boundary")
        select(self.units, _UNITS, "field units")
        boolean(self.align_corners, "align_corners")
        boolean(self.offset, "offset")
        if self.size is not None:
            size, rank = size_rank(self.size, self.rank, self.layout)
            object.__setattr__(self, "size", size)
            object.__setattr__(self, "rank", rank)
        else:
            select(self.layout, LAYOUTS, "layout")
            if self.rank is not None:
                integer(self.rank, "image rank", 1, 3)

    def _bind(self, x, field=None, *, matrix=None, fill=None, enabled=None):
        if field is None:
            check(not self.offset and self.units == "normalized", "field options require a vector field")
        else:
            check(matrix is None or self.offset, "a field combined with a matrix must be a displacement")
        if fill is not None:
            check(self.boundary == "zeros", "a learned fill needs zero extension")
        rank = self.rank
        target = self.size
        if field is not None:
            grid, _ = field_shape(field)
            if rank is None:
                rank = len(grid)
            if target is None:
                target = grid
        if rank is None and matrix is not None:
            rank = matrix_shape(matrix)[0]
        image = Image.describe(x, self.layout, rank)
        if target is None:
            target = image.extent
        requested = vector(target, len(image.extent), "sample extent")
        mask = image.pack(enabled, mask=True)
        mapping = _Mapping.resolve(requested, image.batch, matrix, field, mask)
        sources = active(dict(x=image.pack(x), field=field, matrix=matrix, fill=fill, enabled=mask))
        return _SampleJob(self, image, mapping, sources), sources


class _SampleJob(SpatialJob):
    keys = ("x", "field", "matrix", "fill")
    required = 1
    name = "aigpu_grid"
    size_type = _SampleSizes
    array_type = _SampleArrays
    abi_bytes = (56, 88, 88)

    def __init__(self, spec, image, mapping, values):
        self.image = image
        self.spec = spec
        self.mapping = mapping
        self.target = mapping.target
        ports = mapping.ports(values)
        ports["x"] = Port(image.native_shape)
        if "fill" in values:
            ports["fill"] = Port((image.channels,))
        self.inputs = {name: ports[name] for name in values}
        self.outputs = {"result": Port(image.shape(self.target))}

    def config(self, gradients):
        spec = self.spec
        controls = self.mapping.controls(spec.align_corners, "enabled" in self.inputs,
                                         last=self.image.last, offset=spec.offset, pixels=spec.units == "pixels")
        return _Sample(pair(self.image, self.target), *self.bits(gradients), controls,
                       _MODES.index(spec.mode), BORDERS.index(spec.boundary))

    def verify_geometry(self, native):
        taps = (1, 2, 4)[_MODES.index(self.spec.mode)]
        axes = self.image.batch * prod(self.target) * self.mapping.rank
        require(native.stencil_bytes == 8 * axes * (1 + 3 * taps)
                and native.coordinate_bytes in (0, 8 * axes)
                and native.stencil_bytes + native.scatter_bytes + native.coordinate_bytes
                == native.workspace_bytes, "inconsistent native grid sampling scratch")
