# SPDX-License-Identifier: Apache-2.0
"""Conversions between pixel-center and normalized sampling coordinates."""

from __future__ import annotations

from dataclasses import dataclass

import torch

from ..kernels.execution import FLOATS, check, dims, integer
from ..nn.base import boolean, factory_options
from .grid import matrix_shape
from .window import spatial


def _values(tensor, label):
    check(tensor.dtype in FLOATS and tensor.device.type in ("cpu", "aigpu"),
          f"{label} requires FP16, BF16 or FP32 values on CPU or aigpu")
    return tensor.float()


def _constant(like, entries):
    return torch.tensor(entries, dtype=torch.float32, device="cpu").to(device=like.device)


@dataclass(frozen=True, slots=True)
class Coordinates:
    """A spatial coordinate frame with final components ordered x, y, z."""

    size: tuple[int, ...]
    align_corners: bool = False

    def __post_init__(self):
        object.__setattr__(self, "size", spatial(self.size, "coordinate frame"))
        boolean(self.align_corners, "align_corners")

    @property
    def rank(self):
        return len(self.size)

    @property
    def center(self):
        return tuple((n - 1) / 2. for n in reversed(self.size))

    @property
    def scale(self):
        return tuple((n - int(self.align_corners)) / 2. for n in reversed(self.size))

    def _inverse(self):
        check(all(x != 0. for x in self.scale),
              "aligned singleton axes do not have an inverse coordinate scale")
        return tuple(1. / x for x in self.scale)

    def _point(self, value):
        shape = dims(value, "coordinates")
        check(shape[-1] == self.rank, "wrong number of spatial components")
        return _values(value, "coordinates")

    def pixels(self, normalized, *, offset=False):
        """Convert normalized positions or displacements to pixel units."""
        boolean(offset, "offset")
        values = self._point(normalized)
        result = values * _constant(values, self.scale)
        return result if offset else result + _constant(values, self.center)

    def normalize(self, pixels, *, offset=False):
        """Convert pixel-center positions or pixel displacements to normalized units."""
        boolean(offset, "offset")
        values = self._point(pixels)
        if not offset:
            values = values - _constant(values, self.center)
        return values * _constant(values, self._inverse())

    def convert(self, values, target, *, offset=False):
        """Re-express normalized coordinates in a different frame via common pixel units."""
        check(type(target) is Coordinates and target.rank == self.rank, "incompatible target frame")
        boolean(offset, "offset")
        point = self._point(values)
        target._inverse()
        ratio = tuple(src / dst for src, dst in zip(self.scale, target.scale))
        converted = point * _constant(point, ratio)
        if offset:
            return converted
        shift = tuple((a - b) / unit for a, b, unit in zip(self.center, target.center, target.scale))
        return converted + _constant(point, shift)

    def _validate_map(self, matrix, output):
        check(type(output) is Coordinates and self.rank == output.rank, "incompatible output grid")
        rank, _ = matrix_shape(matrix)
        check(rank == self.rank, "matrix rank mismatch")
        return _values(matrix, "matrix")

    def normalize_matrix(self, matrix, output=None):
        """Transform a pixel-space pull map for use in normalized GridSample.

        This frame describes the sampled input. The optional output
        frame describes where each pull originates.
        """
        output = self if output is None else output
        transform = self._validate_map(matrix, output)
        basis, shift = transform[..., :-1], transform[..., -1]
        origin = _constant(transform, output.center)
        displacement = ((basis * origin).sum(-1) - _constant(transform, self.center)) + shift
        shift = displacement * _constant(transform, self._inverse())
        # Evaluate ratios before conversion to FP32. Rounding the reciprocal
        # first can move an identity map by several ulps at the frame edge.
        ratios = [[x / y for x in output.scale] for y in self.scale]
        scaled = basis * _constant(transform, ratios)
        return torch.cat((scaled, shift.unsqueeze(-1)), dim=-1)

    def pixel_matrix(self, matrix, output=None):
        """Convert a normalized pull map to source pixel positions."""
        output = self if output is None else output
        transform = self._validate_map(matrix, output)
        basis, shift = transform[..., :-1], transform[..., -1]
        diagonal = _constant(transform, self.scale)
        output._inverse()
        ratios = [[y / x for x in output.scale] for y in self.scale]
        scaled = basis * _constant(transform, ratios)
        origin = _constant(transform, self.center) - (scaled * _constant(transform, output.center)).sum(-1)
        displacement = origin + diagonal * shift
        return torch.cat((scaled, displacement.unsqueeze(-1)), dim=-1)

    def centers(self, *, normalized=True, device=None, dtype=None):
        """Dense component-last reference lattice on the requested device."""
        boolean(normalized, "normalized")
        options = factory_options(device, dtype)
        axes = []
        for size in self.size:
            axis = torch.arange(size, dtype=torch.float64, device="cpu")
            if normalized and size > 1:
                axis = (axis * 2 + 1 - size) / (size - int(self.align_corners))
            axes.append(axis)
        components = torch.meshgrid(*axes, indexing="ij")
        result = torch.stack(tuple(reversed(components)), dim=-1)
        converted = result.to(dtype=options["dtype"])
        check(bool(converted.isfinite().all()), "grid exceeds the selected dtype")
        return converted.to(device=device)


def identity(rank, *, batches=None, device=None, dtype=None):
    """A new shared or independently writable batched affine identity."""
    integer(rank, "affine rank", 1, 3)
    options = factory_options(device, dtype)
    matrix = torch.eye(rank, rank + 1, dtype=options["dtype"], device="cpu")
    if batches is not None:
        integer(batches, "matrix batch")
        matrix = matrix.expand(batches, rank, rank + 1).clone()
    return matrix.to(device=device)


def compose(outer, inner):
    """Compose pull maps so that the inner map is applied to a point first."""
    rank, left = matrix_shape(outer)
    other, right = matrix_shape(inner)
    check(rank == other and (left is None or right is None or left == right),
          "affine dimensions or batches differ")
    check(outer.device == inner.device, "matrix devices differ")
    a = _values(outer, "outer")
    b = _values(inner, "inner")
    # A direct contraction avoids multiplying a homogeneous bottom row
    # and keeps composition in FP32 under a surrounding autocast context.
    linear = (a[..., :-1, None] * b.unsqueeze(-3)).sum(dim=-2)
    shift = linear[..., -1] + a[..., -1]
    return torch.cat((linear[..., :-1], shift.unsqueeze(-1)), dim=-1)


def affine_2d(angle, *, scale=None, translation=None, center=None):
    """Build x/y pull matrices for scalar or batched rotations in radians.

    Scale the two axes about the supplied center, then rotate about
    that point and translate. Parameters must inhabit the same frame.
    A length-two vector is shared across a batch of angles.
    """
    shape = dims(angle, "angle", minimum=0, maximum=1)
    radians = _values(angle, "angle")

    def pair(value, default, label):
        if value is None:
            return _constant(radians, (default, default))
        check(dims(value, label, maximum=2) in ((2,), (*shape, 2)), f"invalid {label} shape")
        check(value.device == radians.device, f"{label} must reside on the angle device")
        return _values(value, label)

    gain = pair(scale, 1., "scale")
    shift = pair(translation, 0., "translation")
    pivot = pair(center, 0., "center")
    cs, sn = radians.cos(), radians.sin()
    first = torch.stack((cs, -sn), dim=-1)
    second = torch.stack((sn, cs), dim=-1)
    basis = torch.stack((first, second), dim=-2) * gain.unsqueeze(-2)
    offset = (pivot - (basis * pivot.unsqueeze(-2)).sum(-1)) + shift
    return torch.cat((basis, offset.unsqueeze(-1)), dim=-1)
