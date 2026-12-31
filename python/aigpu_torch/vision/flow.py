# SPDX-License-Identifier: Apache-2.0
"""Pull displacement fields, multiscale conversion and deformation diagnostics."""

from __future__ import annotations

from dataclasses import dataclass
import math

import torch

from ..kernels.execution import FLOATS, check, integer, select
from ..nn.base import boolean
from .coordinates import Coordinates
from .grid import GridSample, field_shape
from .resize import Resize
from .window import BORDERS, spatial


def _field(value):
    extent, batch = field_shape(value)
    check(value.dtype in FLOATS and value.device.type in ("cpu", "aigpu"),
          "expected floating displacement values on CPU or aigpu")
    return extent, batch


def _difference(tensor, axis):
    """Second-order central difference inside, adjacent one-sided slope at the edges."""
    width = tensor.size(axis)
    if width == 1:
        return tensor * 0.
    left = tensor.narrow(axis, 1, 1) - tensor.narrow(axis, 0, 1)
    right = tensor.narrow(axis, width - 1, 1) - tensor.narrow(axis, width - 2, 1)
    if width == 2:
        return torch.cat((left, right), dim=axis)
    # The center sample cancels algebraically. Form the difference
    # without that potentially much larger term or a sum of extremes.
    center = .5 * tensor.narrow(axis, 2, width - 2) - .5 * tensor.narrow(axis, 0, width - 2)
    return torch.cat((left, center, right), dim=axis)


@dataclass(frozen=True, slots=True)
class Flow:
    """Operate on [N,*spatial,D] or shared [*spatial,D] pull fields.

    Values are input pixel or normalized offsets from the identity
    map. Positive horizontal displacement samples the image to the
    right. Shared fields omit the batch dimension.
    """

    units: str = "pixels"
    boundary: str = "replicate"
    align_corners: bool = False
    mode: str = "linear"

    def __post_init__(self):
        select(self.units, ("normalized", "pixels"), "displacement units")
        select(self.boundary, BORDERS, "boundary")
        boolean(self.align_corners, "align_corners")
        select(self.mode, ("nearest", "linear", "cubic"), "flow interpolation")

    def apply(self, session, image, displacement, *, layout="preserve", enabled=None, fill=None):
        shape, _ = _field(displacement)
        sample = GridSample(shape, self.mode, self.boundary, self.align_corners,
                            offset=True, units=self.units, layout=layout)
        return sample(session, image, displacement, enabled=enabled, fill=fill)

    def convert(self, displacement, units):
        shape, _ = _field(displacement)
        select(units, ("pixels", "normalized"), "displacement units")
        if self.units == units:
            return displacement.float()
        coords = Coordinates(shape, self.align_corners)
        if units == "normalized":
            return coords.normalize(displacement, offset=True)
        return coords.pixels(displacement, offset=True)

    def compose(self, session, outer, inner):
        """Displacement of the composition outer(inner(x)) on a common lattice."""
        shape, batch = _field(outer)
        other, n = _field(inner)
        check(shape == other and (batch is None or n is None or batch == n), "flow lattices differ")
        check(outer.device == inner.device, "flow devices differ")
        a, b = outer.float(), inner.float()
        if batch is None and n is not None:
            a = a.expand(n, *a.shape)
        sampled = self.apply(session, a, b, layout="channels_last")
        return b + sampled

    def integrate(self, session, velocity, *, steps=6):
        """Approximate a stationary flow by scaling and squaring."""
        integer(steps, "integration steps", 0, 24)
        _field(velocity)
        result = velocity.float() * math.ldexp(1., -steps)
        for _ in range(steps):
            result = self.compose(session, result, result)
        return result

    def invert(self, session, displacement, *, iterations=8):
        """Fixed-point inverse approximation for small smooth deformations.

        Iteration count is explicit and convergence is not assumed.
        Use compose to measure the final cycle residual.
        """
        integer(iterations, "iterations", 1, 256)
        _field(displacement)
        original = displacement.float()
        result = -original
        for _ in range(iterations):
            result = -self.apply(session, original, result, layout="channels_last")
        return result

    def resize(self, session, displacement, size, *, antialias=False):
        """Move a deformation to a new grid, preserving normalized displacement."""
        source, _ = _field(displacement)
        target = spatial(size, "new grid")
        check(len(source) == len(target), "flow rank cannot change")
        normalized = self.convert(displacement, "normalized")
        sampler = Resize(target, self.mode, self.align_corners, antialias, "channels_last")
        new = sampler(session, normalized)
        if self.units == "normalized":
            return new
        return Coordinates(target, self.align_corners).pixels(new, offset=True)

    def jacobian(self, displacement):
        """Pixel-space derivative of the identity plus a displacement.

        Matrix entries [i,j] differentiate coordinate i with respect to
        input-lattice axis j. Both follow component order x, y, z.
        """
        values = self.convert(displacement, "pixels")
        rank = values.size(-1)
        columns = [_difference(values, -2 - i) for i in range(rank)]
        basis = torch.eye(rank, dtype=torch.float32, device="cpu").to(device=values.device)
        return torch.stack(columns, dim=-1) + basis

    def determinant(self, displacement):
        """Local oriented volume ratio. Negative samples indicate orientation reversal."""
        j = self.jacobian(displacement)
        if j.size(-1) == 1:
            return j[..., 0, 0]
        if j.size(-1) == 2:
            return j[..., 0, 0] * j[..., 1, 1] - j[..., 0, 1] * j[..., 1, 0]
        a, b, c = j[..., 0, :].unbind(-1)
        d, e, f = j[..., 1, :].unbind(-1)
        g, h, i = j[..., 2, :].unbind(-1)
        return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
