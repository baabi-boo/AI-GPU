# SPDX-License-Identifier: Apache-2.0
"""Trainable overlapping patch analysis and synthesis using native jobs."""

from __future__ import annotations

import math
from typing import NamedTuple

import torch
from torch import nn

from ..kernels.execution import check, dims, integer, scalar, select
from ..kernels.operators import linear
from ..nn import Linear
from ..nn.base import Bound, boolean, factory_options
from .patches import Patches
from .window import spatial


def taper(kernel_size, kind="sine", *, sigma=None, device=None, dtype=None):
    """Separable cell-centered taper with strictly positive analytic samples."""
    shape = spatial(kernel_size, "kernel_size")
    select(kind, ("flat", "sine", "hann", "gaussian"), "taper")
    check(sigma is None or kind == "gaussian", "sigma controls a Gaussian taper")
    options = factory_options(device, dtype)
    if sigma is None:
        sigma = .5
    sigma = scalar(sigma, "relative standard deviation", low=0.)
    check(sigma > 0, "sigma must be positive")
    result = torch.ones((), dtype=torch.float64, device="cpu")
    for width in shape:
        position = (torch.arange(width, dtype=torch.float64, device="cpu") + .5) / width
        if kind == "flat":
            axis = torch.ones_like(position)
        elif kind == "gaussian":
            axis = torch.exp(-.5 * ((position * 2. - 1.) / sigma).square())
        else:
            axis = torch.sin(math.pi * position)
            if kind == "hann":
                axis = axis.square()
        result = result.unsqueeze(-1) * axis
    converted = result.to(dtype=options["dtype"])
    check(bool((converted > 0.).all()), "taper would underflow in the requested dtype")
    return converted.to(device=device)


class PatchCodes(NamedTuple):
    tokens: torch.Tensor
    reconstruction: torch.Tensor


class PatchCodec(Bound, nn.Module):
    """Learn a patch basis and overlap-add its reconstruction.

    The analysis matrix maps a C-major flattened patch into the token
    dimension. The decoder can share its transpose. Both directions use
    exactly the same optional taper. With energy normalization a full
    orthonormal basis reconstructs every covered pixel in exact arithmetic.
    """

    def __init__(self, session, grid, channels, width, *, tied=True, bias=False,
                 window="flat", learnable=False, per_channel=False, normalization="energy",
                 epsilon=0., arithmetic="fma", device=None, dtype=None):
        super().__init__()
        self._bind(session)
        check(type(grid) is Patches, "expected a patch grid")
        self.grid = grid
        self.channels = integer(channels, "channels")
        self.width = integer(width, "token width")
        self.depth = integer(grid.window.taps * channels, "patch depth")
        self.tied = boolean(tied, "tied")
        self.per_channel = boolean(per_channel, "per_channel")
        boolean(learnable, "learnable")
        boolean(bias, "bias")
        select(normalization, ("sum", "mean", "energy"), "normalization")
        self.normalization = normalization
        self.epsilon = scalar(epsilon, "energy epsilon", low=0.)
        check(not epsilon or normalization == "energy", "epsilon requires energy normalization")
        options = factory_options(device, dtype)
        values = taper(grid.window.kernel, window, **options)
        if per_channel:
            values = values.expand(channels, *values.shape).clone()
        if learnable:
            self.taper = nn.Parameter(values)
        else:
            self.register_buffer("taper", values)
        self.analysis = Linear(session, self.depth, width, bias=bias, arithmetic=arithmetic, **options)
        if tied:
            self.synthesis = None
            if bias:
                self.output_bias = nn.Parameter(torch.zeros(self.depth, **options))
            else:
                self.register_parameter("output_bias", None)
        else:
            self.synthesis = Linear(session, width, self.depth, bias=bias, arithmetic=arithmetic, **options)
            self.register_parameter("output_bias", None)

    @torch.no_grad()
    def identity_(self):
        """Install a complete coordinate basis, leaving the taper unchanged."""
        check(self.width >= self.depth, "an identity basis requires at least the patch depth")
        matrix = torch.eye(self.width, self.depth, device="cpu", dtype=self.analysis.weight.dtype)
        self.analysis.weight.copy_(matrix)
        if self.synthesis is not None:
            self.synthesis.weight.copy_(matrix.T)
        for value in (self.analysis.bias, self.output_bias,
                      self.synthesis.bias if self.synthesis is not None else None):
            if value is not None:
                value.zero_()
        return self

    def _mask(self, tokens, enabled):
        if enabled is None:
            return tokens
        check(isinstance(enabled, torch.Tensor) and enabled.device == tokens.device
              and enabled.dtype in (torch.bool, torch.uint8), "expected a binary patch mask on the image device")
        leading = tuple(tokens.shape[:-2])
        check(tuple(enabled.shape) in ((*leading, self.grid.window.sites), (*leading, *self.grid.grid)),
              "mask shape does not cover the token sequence")
        return tokens * enabled.reshape(*tokens.shape[:-1], 1).to(dtype=tokens.dtype)

    def encode(self, image, *, enabled=None):
        patches = self.grid.extract(self.session, image, weight=self.taper, enabled=enabled)
        flat = self.grid.reorder(patches, "tokens")
        check(flat.size(-1) == self.depth, "unexpected image channels")
        return self._mask(self.analysis(flat), enabled)

    def decode(self, tokens, *, enabled=None):
        shape = dims(tokens, "patch tokens", minimum=2, maximum=3)
        check(shape[-2:] == (self.grid.window.sites, self.width), "invalid patch token shape")
        if self.tied:
            patches = linear(self.session, tokens, self.analysis.weight.T, self.output_bias,
                             arithmetic=self.analysis.arithmetic)
        else:
            patches = self.synthesis(tokens)
        layout = Patches(self.grid.window, self.grid.layout, "tokens", self.grid.indexed)
        return layout.fold(self.session, patches, weight=self.taper, enabled=enabled,
                           normalization=self.normalization, epsilon=self.epsilon)

    def forward(self, input, *, enabled=None):
        tokens = self.encode(input, enabled=enabled)
        return PatchCodes(tokens, self.decode(tokens, enabled=enabled))

    def coverage(self, *, batch=None, enabled=None):
        """Return differentiable overlap energy, including the live taper."""
        return self.grid.coverage(self.session, self.channels, batch=batch, weight=self.taper, enabled=enabled)

    def extra_repr(self):
        return (f"channels={self.channels}, width={self.width}, grid={self.grid.grid}, "
                f"tied={self.tied}, normalization={self.normalization}")
