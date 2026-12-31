# SPDX-License-Identifier: Apache-2.0
"""Trainable deformable filters and offset predictors with PyTorch parameters."""

from __future__ import annotations

import math
from typing import NamedTuple

import torch
from torch import nn

from ..kernels.execution import check, integer, scalar
from ..nn.base import Bound, boolean, factory_options, optional, parameter
from .convolution import Convolution, filter_shape
from .deform import DeformConv
from .layer import ConvNd, _DIRECT
from .layout import Image
from .window import vector


class DeformConvNd(Bound, nn.Module):
    """A filter with explicit offset and optional modulation inputs.

    All field channels precede spatial axes, independent of image
    layout. Use fields(input) to query and convert the geometry.
    """

    def __init__(self, session, in_channels, out_channels, kernel_size, *, rank=None, spec=None,
                 bias=True, device=None, dtype=None):
        super().__init__()
        spec = DeformConv() if spec is None else spec
        shape = self._configure(session, in_channels, out_channels, kernel_size, rank, spec)
        options = factory_options(device, dtype)
        self.weight = parameter(shape, options)
        optional(self, "bias", (out_channels,), options, boolean(bias, "bias"))
        self.reset_parameters()

    def _configure(self, session, in_channels, out_channels, kernel_size, rank, spec):
        self._bind(session)
        check(type(spec) is DeformConv, "expected a deformable convolution policy")
        self.spec = spec
        self.in_channels = integer(in_channels, "input channels")
        self.out_channels = integer(out_channels, "output channels")
        check(in_channels % spec.offset_groups == 0, "input channels must divide into offset groups")
        if rank is None and isinstance(kernel_size, (tuple, list)):
            rank = len(kernel_size)
        self.rank = integer(rank, "spatial dimensions", 1, 3)
        self.kernel_size = vector(kernel_size, self.rank, "kernel_size")
        vector(spec.stride, self.rank, "stride")
        vector(spec.dilation, self.rank, "dilation")
        if isinstance(spec.padding, tuple):
            check(len(spec.padding) == self.rank, "unexpected padding rank")
        return filter_shape(in_channels, out_channels, spec.groups, self.kernel_size, False)

    def reset_parameters(self):
        nn.init.kaiming_uniform_(self.weight, a=math.sqrt(5))
        if self.bias is not None:
            bound = 1 / math.sqrt(math.prod(self.weight.shape[1:]))
            nn.init.uniform_(self.bias, -bound, bound)

    @classmethod
    def from_module(cls, session, layer, *, share=False, layout="preserve", **options):
        """Preserve an existing filter and its geometry without drawing random weights."""
        check(type(layer) in _DIRECT, "expected an ordinary direct ConvNd layer")
        base = ConvNd.from_module(session, layer, share=share, layout=layout)
        spec = DeformConv(stride=base.spec.stride, padding=base.spec.padding, dilation=base.spec.dilation,
                          boundary=base.spec.boundary, groups=base.spec.groups, layout=layout, **options)
        result = cls.__new__(cls)
        nn.Module.__init__(result)
        result._configure(session, base.in_channels, base.out_channels, base.kernel_size, base.rank, spec)
        result.register_parameter("weight", base.weight)
        result.register_parameter("bias", base.bias)
        return result.train(layer.training)

    def fields(self, input):
        image, fields = self.spec._describe(input, self.kernel_size)
        check(image.channels == self.in_channels, "unexpected image channels")
        return fields

    def regular(self, input):
        """Run the reference geometry with zero offsets and no modulation."""
        spec = self.spec
        standard = Convolution(stride=spec.stride, padding=spec.padding, dilation=spec.dilation,
                               groups=spec.groups, boundary=spec.boundary, layout=spec.layout)
        return standard(self.session, input, self.weight, self.bias)

    def forward(self, input, offset, mask=None, *, enabled=None):
        return self.spec(self.session, input, offset, self.weight, self.bias, mask=mask, enabled=enabled)

    def estimate(self, input, offset, mask=None, *, enabled=None, gradients=None):
        return self.spec.estimate(self.session, input, offset, self.weight, self.bias,
                                  mask=mask, enabled=enabled, gradients=gradients)

    def extra_repr(self):
        return (f"{self.in_channels}, {self.out_channels}, kernel_size={self.kernel_size}, "
                f"bias={self.bias is not None}, spec={self.spec}")


class Prediction(NamedTuple):
    offset: torch.Tensor
    mask: torch.Tensor | None


class DeformPredictor(nn.Module):
    """Generate a deformable layer's fields with a second native convolution.

    A separate guide may supply the features for predicting the fields.
    Both images must have the same batch and spatial extent. Prediction
    uses the same sampling window as the deformable filter. The guide's
    number of channels is independent of the filter's input channels.
    """

    def __init__(self, layer, *, guide_channels=None, groups=1, modulated=None, limit=None,
                 algorithm="direct"):
        super().__init__()
        check(type(layer) is DeformConvNd, "expected a DeformConvNd filter")
        spec = layer.spec
        check(not spec.shared, "per-image predictors require unshared fields")
        if guide_channels is None:
            guide_channels = layer.in_channels
        if modulated is None:
            modulated = spec.modulation != "raw"
        self.modulated = boolean(modulated, "modulated")
        check(modulated or spec.modulation == "raw", "the filter needs modulation logits")
        self.limit = None
        if limit is not None:
            self.limit = scalar(limit, "offset limit", low=0.)
            check(self.limit > 0 and math.isfinite(self.limit / spec.offset_scale),
                  "offset limit must be positive")
            scalar(self.limit / spec.offset_scale, "unscaled offset limit")
        self.filter = layer
        self.guide_channels = integer(guide_channels, "guide channels")
        self.mask_channels = integer(spec.offset_groups * math.prod(layer.kernel_size), "mask channels")
        self.offset_channels = integer(self.mask_channels * layer.rank, "offset channels")
        channels = integer(self.offset_channels + self.mask_channels * modulated, "prediction channels")
        plan = Convolution(stride=spec.stride, padding=spec.padding, dilation=spec.dilation,
                           groups=groups, boundary=spec.boundary, layout=spec.layout, algorithm=algorithm)
        self.projection = ConvNd(layer.session, guide_channels, channels, layer.kernel_size, spec=plan,
                                 device=layer.weight.device, dtype=layer.weight.dtype)
        self.reset_prediction()
        self.train(layer.training)

    @torch.no_grad()
    def reset_prediction(self):
        """Start with zero offsets and neutral raw masks or zero logits."""
        self.projection.weight.zero_()
        self.projection.bias.zero_()
        if self.modulated and self.filter.spec.modulation == "raw":
            self.projection.bias[self.offset_channels:].fill_(1.)

    def predict(self, input, guide=None):
        guide = input if guide is None else guide
        layer = self.filter
        spec = layer.spec
        fields = layer.fields(input)
        source = Image.describe(guide, spec.layout, layer.rank)
        check(guide.device == input.device and source.extent == fields.window.source
              and source.channels == self.guide_channels, "incompatible guidance image")
        check((None if source.single else source.batch) == fields.batch,
              "guide and input batch axes differ")
        check(layer.session is self.projection.session, "predictor and filter sessions differ")
        prediction = self.projection(guide)
        offset, mask = fields.split(prediction, modulated=self.modulated, last=spec.layout == "channels_last")
        if self.limit is not None:
            offset = offset.float().tanh() * (self.limit / spec.offset_scale)
        return Prediction(offset, mask)

    def forward(self, input, guide=None, *, enabled=None):
        fields = self.predict(input, guide)
        return self.filter(input, fields.offset, fields.mask, enabled=enabled)

    def extra_repr(self):
        return (f"guide_channels={self.guide_channels}, modulated={self.modulated}, "
                f"limit={self.limit}")
