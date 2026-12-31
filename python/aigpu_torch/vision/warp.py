# SPDX-License-Identifier: Apache-2.0
"""Trainable affine and displacement warps with explicit session ownership."""

from __future__ import annotations

from dataclasses import dataclass
import math

import torch
from torch import nn

from ..kernels.execution import check, dims, integer, scalar, select
from ..nn.base import Bound, boolean, factory_options, optional
from .coordinates import Coordinates, affine_2d, identity
from .grid import AffineGrid, GridSample, matrix_shape
from .layout import Image, LAYOUTS
from .window import BORDERS, spatial


class Warp(Bound, nn.Module):
    """Fit a normalized affine transform and optional dense offset on a fixed grid.

    The default parameters are shared over a batch. A fixed batch
    size gives every image its own map. The optional dense field is
    independent at each output site.
    """

    def __init__(self, session, size, *, affine=True, displacement=False, batches=None,
                 mode="linear", boundary="zeros", layout="preserve", align_corners=False,
                 fill_channels=None, device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.size = spatial(size, "warp grid")
        rank = len(self.size)
        self.batches = None if batches is None else integer(batches, "warp batch")
        boolean(affine, "affine")
        boolean(displacement, "displacement")
        check(affine or displacement, "warp needs at least one transform")
        if fill_channels is not None:
            integer(fill_channels, "fill channels")
            check(boundary == "zeros", "learned border requires zero extension")
        self.policy = GridSample(self.size, mode=mode, offset=displacement,
                                 boundary=boundary, layout=layout, align_corners=align_corners)
        opts = factory_options(device, dtype)
        leading = () if batches is None else (batches,)
        optional(self, "matrix", (*leading, rank, rank + 1), opts, affine)
        optional(self, "field", (*leading, *self.size, rank), opts, displacement)
        optional(self, "fill", (fill_channels,), opts, fill_channels is not None)
        self.reset_parameters()

    @torch.no_grad()
    def reset_parameters(self):
        if self.matrix is not None:
            self.matrix.copy_(identity(len(self.size), batches=self.batches, dtype=self.matrix.dtype))
        if self.field is not None:
            self.field.zero_()
        if self.fill is not None:
            self.fill.zero_()

    def _operands(self, enabled):
        return dict(field=self.field, matrix=self.matrix, fill=self.fill, enabled=enabled)

    def forward(self, input, *, enabled=None):
        return self.policy(self.session, input, **self._operands(enabled))

    def estimate(self, input, *, gradients=None, enabled=None):
        return self.policy.estimate(self.session, input, gradients=gradients, **self._operands(enabled))

    def coordinates(self, *, batches=None, enabled=None):
        if batches is None:
            batches = self.batches
        check(self.batches is None or batches == self.batches, "warp batch size is fixed")
        grid = AffineGrid(self.size, self.policy.align_corners, batches)
        matrix = self.matrix
        if matrix is None:
            matrix = identity(len(self.size), device=self.field.device, dtype=self.field.dtype)
        return grid(self.session, matrix, field=self.field, enabled=enabled)

    def extra_repr(self):
        return (f"size={self.size}, batches={self.batches}, affine={self.matrix is not None}, "
                f"displacement={self.field is not None}, mode={self.policy.mode}")


def _interval(pair, label, *, positive=False):
    check(isinstance(pair, (tuple, list)) and len(pair) == 2, f"{label} must be an inclusive pair")
    low, high = (scalar(v, label) for v in pair)
    check(low <= high and (not positive or low > 0), f"invalid {label} bounds")
    return low, high


@dataclass(frozen=True, slots=True)
class Jitter:
    """Draw replayable 2D pull transforms in pixel units using an explicit CPU generator.

    Angles are radians. Zoom values above one narrow the sampled
    rectangle. Translation magnitudes are fractions of width and height.
    Horizontal and vertical flips are independent probabilities.
    """

    angle: tuple[float, float] = (0., 0.)
    zoom: tuple[float, float] = (1., 1.)
    translate: tuple[float, float] = (0., 0.)
    horizontal: float = 0.
    vertical: float = 0.
    align_corners: bool = False

    def __post_init__(self):
        object.__setattr__(self, "angle", _interval(self.angle, "angle"))
        object.__setattr__(self, "zoom", _interval(self.zoom, "zoom", positive=True))
        check(isinstance(self.translate, (list, tuple)) and len(self.translate) == 2,
              "translation requires x and y fractions")
        offsets = tuple(scalar(n, "translation", low=0., high=1.) for n in self.translate)
        object.__setattr__(self, "translate", offsets)
        for name in ("horizontal", "vertical"):
            object.__setattr__(self, name, scalar(getattr(self, name), name, low=0., high=1.))
        boolean(self.align_corners, "align_corners")

    def draw(self, size, batches, generator, *, device=None):
        """Draw exactly six independent FP32 uniforms per example."""
        source = Coordinates(size, self.align_corners)
        check(source.rank == 2, "2D jitter requires height and width")
        check(all(source.scale), "aligned jitter requires non-singleton axes")
        check(isinstance(generator, torch.Generator) and generator.device.type == "cpu",
              "supply a CPU torch.Generator")
        integer(batches, "batches")
        factory_options(device, torch.float32)
        low, high = self.zoom
        check(math.isfinite(1. / low) and 1. / low <= torch.finfo(torch.float32).max,
              "zoom is too small for FP32")
        values = torch.rand((batches, 6), generator=generator, device="cpu", dtype=torch.float32)
        radians = self.angle[0] * (1. - values[:, 0]) + self.angle[1] * values[:, 0]
        zoom = low * (1. - values[:, 1]) + high * values[:, 1]
        probability = torch.tensor([self.horizontal, self.vertical], device="cpu", dtype=torch.float32)
        direction = torch.where(values[:, 2:4] < probability, -1., 1.)
        limits = torch.tensor([ratio * width for ratio, width in zip(self.translate, reversed(source.size),
                                                                     strict=True)],
                              device="cpu", dtype=torch.float32)
        shift = (2. * values[:, 4:] - 1.) * limits
        center = torch.tensor(source.center, device="cpu", dtype=torch.float32)
        pixels = affine_2d(radians, scale=direction / zoom[:, None], translation=shift, center=center)
        matrix = source.normalize_matrix(pixels)
        check(bool(matrix.isfinite().all()), "drawn affine transform exceeds FP32")
        return matrix.to(device=device)

    def apply(self, session, images, matrices, *, layout="preserve", mode="linear",
              boundary="zeros", fill=None):
        """Replay a draw on images with the same normalized frame."""
        select(layout, LAYOUTS, "layout")
        select(boundary, BORDERS, "boundary")
        info = Image.describe(images, layout, 2)
        rank, batch = matrix_shape(matrices)
        check(rank == 2 and batch in (None, info.batch), "jitter matrix batch or rank differs")
        sampler = GridSample(info.extent, mode=mode, boundary=boundary, align_corners=self.align_corners,
                             layout=layout)
        return sampler(session, images, matrix=matrices, fill=fill)

    def labels(self, session, labels, matrices, *, outside=-1, boundary="zeros"):
        """Replay with nearest sampling on unbatched or batched integer segmentation maps.

        A full int64 class ID is encoded by its index in a local
        vocabulary. Only those compact indices cross the FP32 kernel
        interface. Decoding restores the original IDs, including a
        caller-chosen outside label for zero extension.
        """
        shape = dims(labels, "segmentation", minimum=2, maximum=3)
        check(labels.device.type in ("cpu", "aigpu") and labels.dtype in
              (torch.uint8, torch.int8, torch.int16, torch.int32, torch.int64),
              "expected integer labels on CPU or aigpu")
        select(boundary, BORDERS, "boundary")
        matrix_shape(matrices)
        check(matrices.device == labels.device, "label and transform devices differ")
        single = len(shape) == 2
        data = labels.detach().to("cpu").reshape(-1)
        info = torch.iinfo(labels.dtype)
        if boundary == "zeros":
            integer(outside, "outside label", info.min, info.max)
            data = torch.cat((data, data.new_tensor([outside])))
        unique, ids = torch.unique(data, return_inverse=True)
        check(unique.numel() <= (1 << 24), "too many label codes for exact FP32 indices")
        fill = ids[-1:].float().to(labels.device) if boundary == "zeros" else None
        encoded = ids[:labels.numel()].float().reshape(shape).to(labels.device)
        images = encoded.unsqueeze(0 if single else 1)
        with torch.no_grad():
            output = self.apply(session, images, matrices, mode="nearest", boundary=boundary, fill=fill)
            selection = output.to("cpu").reshape(-1).to(dtype=torch.int64)
            return unique.index_select(0, selection).reshape(shape).to(labels.device)
