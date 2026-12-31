# SPDX-License-Identifier: Apache-2.0
"""Checked mappings from functional interpolation to native B2 resampling."""

from __future__ import annotations

from functools import partial
import math

from ..kernels.execution import check, integer
from ..vision import AffineGrid, GridSample, Resize
from ..vision.window import vector
from .nearest import nearest_pixels, nearest_resize


_GRID_INTERPOLATION = ("linear", "nearest", "cubic")
_GRID_BOUNDARY = ("zeros", "replicate", "reflect")
_AXES = {
    1: ("scales",),
    2: ("scales_h", "scales_w"),
    3: ("scales_d", "scales_h", "scales_w"),
}


def _grid(rank, session, input, grid, interpolation_mode, padding_mode, align_corners):
    check(input.ndim == grid.ndim == rank + 2, "incorrect grid sampling rank")
    check(input.shape[0] == grid.shape[0] and grid.shape[-1] == rank,
          "grid must match the input batch and spatial rank")
    check(input.dtype == grid.dtype, "image and grid dtypes must match")
    mode = _GRID_INTERPOLATION[integer(interpolation_mode, "interpolation mode", 0, 2)]
    border = _GRID_BOUNDARY[integer(padding_mode, "padding mode", 0, 2)]
    check(mode != "cubic" or rank == 2, "bicubic grid sampling requires a 2D image")
    units = "pixels" if mode == "nearest" else "normalized"
    plan = GridSample(mode=mode, boundary=border, align_corners=align_corners, rank=rank, units=units)
    if mode == "nearest":
        # A view can describe a large field with only a scalar allocation.
        # Check the native geometry and budget before expanding that view.
        plan.estimate(session, input, grid, gradients=())
        grid = nearest_pixels(grid, input.shape[2:], align_corners)
    return plan(session, input, grid)


def _affine(session, theta, size, align_corners):
    rank = len(size) - 2
    check(rank in (2, 3), "affine grids require images or volumes")
    integer(size[1], "channels")
    check(tuple(theta.shape) == (size[0], rank, rank + 1), "invalid affine matrix batch")
    plan = AffineGrid(tuple(size[2:]), align_corners, batches=size[0])
    return plan(session, theta)


def _interpolate(rank, mode, antialias, session, self, output_size, align_corners=False, **options):
    check(self.ndim == rank + 2, "upsample requires a batch with matching rank")
    target = vector(output_size, rank, "output_size")
    axes = _AXES[rank]
    check(set(options) == set(axes), "unrecognized interpolation scale arguments")
    for name, n, m in zip(axes, self.shape[2:], target, strict=True):
        factor = options[name]
        if factor is None:
            continue
        check(math.isfinite(factor) and factor > 0., "invalid scale factor")
        # PyTorch may pass the original, unrounded scale in addition
        # to floored extents. B2 interpolates from extents. Never
        # silently substitute a different sampling lattice.
        check(align_corners or factor == m / n,
              "scale factor changes the lattice, use recompute_scale_factor=True")
    if mode in ("nearest", "nearest-exact"):
        return nearest_resize(session, self, target, mode, tuple(options[name] for name in axes))
    return Resize(target, mode, align_corners, antialias)(session, self)


def handlers():
    yield "affine_grid_generator", _affine
    for rank in (2, 3):
        yield f"grid_sampler_{rank}d", partial(_grid, rank)
    for rank, word in enumerate(("linear", "bilinear", "trilinear"), start=1):
        yield f"upsample_nearest{rank}d", partial(_interpolate, rank, "nearest", False)
        yield f"_upsample_nearest_exact{rank}d", partial(_interpolate, rank, "nearest-exact", False)
        yield f"upsample_{word}{rank}d", partial(_interpolate, rank, "linear", False)
    yield "upsample_bicubic2d", partial(_interpolate, 2, "cubic", False)
    yield "_upsample_bilinear2d_aa", partial(_interpolate, 2, "linear", True)
    yield "_upsample_bicubic2d_aa", partial(_interpolate, 2, "cubic", True)
