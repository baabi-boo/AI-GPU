# SPDX-License-Identifier: Apache-2.0
"""Trainable spatial kernels and parameter-preserving PyTorch conversion."""

from __future__ import annotations

import math
from dataclasses import replace

import torch
from torch import nn

from ..kernels.execution import check, integer, scalar
from ..nn.base import Bound, boolean, factory_options, optional, parameter
from .convolution import Convolution, filter_shape
from .window import vector


_DIRECT = (nn.Conv1d, nn.Conv2d, nn.Conv3d)
_REVERSE = (nn.ConvTranspose1d, nn.ConvTranspose2d, nn.ConvTranspose3d)
_NORMS = (nn.BatchNorm1d, nn.BatchNorm2d, nn.BatchNorm3d)


def _parameter(source, share):
    if source is None or share:
        return source
    return nn.Parameter(source.detach().clone(), requires_grad=source.requires_grad)


def _plain(layer):
    check("forward" not in vars(layer) and not any((layer._forward_hooks, layer._forward_pre_hooks,
                                                   layer._backward_pre_hooks, layer._backward_hooks)),
          "cannot convert modules with a custom forward or registered hooks")


class ConvNd(Bound, nn.Module):
    """PyTorch-compatible filter and bias with an explicit convolution policy.

    Rank follows a kernel tuple, or must be supplied for a scalar kernel.
    With a learned gain, each output channel gets a trainable scale after
    activation. Supplying a residual applies the policy's beta coefficient.
    """

    def __init__(self, session, in_channels, out_channels, kernel_size, *, rank=None,
                 spec=None, bias=True, gain=False, device=None, dtype=None):
        super().__init__()
        shape = self._configure(session, in_channels, out_channels, kernel_size, rank, spec)
        options = factory_options(device, dtype)
        self.weight = parameter(shape, options)
        optional(self, "bias", (out_channels,), options, boolean(bias, "bias"))
        optional(self, "gain", (out_channels,), options, boolean(gain, "gain"))
        self.reset_parameters()

    def _configure(self, session, in_channels, out_channels, kernel_size, rank, spec):
        self._bind(session)
        self.in_channels = integer(in_channels, "input channels")
        self.out_channels = integer(out_channels, "output channels")
        if rank is None and isinstance(kernel_size, (tuple, list)):
            rank = len(kernel_size)
        self.rank = integer(rank, "spatial dimensions", 1, 3)
        self.kernel_size = vector(kernel_size, self.rank, "kernel_size")
        self.spec = Convolution() if spec is None else spec
        check(type(self.spec) is Convolution, "expected a Convolution policy")
        vector(self.spec.dilation, self.rank, "dilation")
        padding = self.spec.padding
        if isinstance(padding, tuple):
            check(len(padding) == self.rank, "padding rank does not match filter")
        stride = vector(self.spec.stride, self.rank, "stride")
        extra = vector(self.spec.output_padding, self.rank, "output_padding", 0)
        check(all(a < b for a, b in zip(extra, stride, strict=True)),
              "output_padding must be smaller than stride")
        return filter_shape(in_channels, out_channels, self.spec.groups, self.kernel_size,
                            self.spec.transpose)

    def reset_parameters(self):
        nn.init.kaiming_uniform_(self.weight, a=math.sqrt(5))
        if self.bias is not None:
            limit = 1 / math.sqrt(math.prod(self.weight.shape[1:]))
            nn.init.uniform_(self.bias, -limit, limit)
        if self.gain is not None:
            nn.init.ones_(self.gain)

    def forward(self, input, output_size=None, *, residual=None, enabled=None):
        return self.spec(self.session, input, self.weight, self.bias, gain=self.gain,
                         output_size=output_size, residual=residual, enabled=enabled)

    def estimate(self, input, output_size=None, *, residual=None, enabled=None, gradients=None):
        return self.spec.estimate(self.session, input, self.weight, self.bias, gain=self.gain,
                                  output_size=output_size, residual=residual, enabled=enabled,
                                  gradients=gradients)

    @classmethod
    def from_module(cls, session, layer, *, share=False, algorithm="direct", layout="preserve"):
        """Copy or share an ordinary Conv[Transpose]Nd, retaining requires_grad flags."""
        check(type(layer) in (*_DIRECT, *_REVERSE), "expected a plain PyTorch convolution")
        _plain(layer)
        boolean(share, "share")
        transpose = type(layer) in _REVERSE
        rank = (_REVERSE if transpose else _DIRECT).index(type(layer)) + 1
        spec = Convolution(stride=layer.stride, padding=layer.padding, dilation=layer.dilation,
                           groups=layer.groups, transpose=transpose, output_padding=layer.output_padding,
                           boundary=layer.padding_mode, layout=layout, algorithm=algorithm)
        weight = layer.weight
        check(type(weight) is nn.Parameter and (layer.bias is None or type(layer.bias) is nn.Parameter),
              "ordinary parameters are required")
        if layer.bias is not None:
            check(tuple(layer.bias.shape) == (layer.out_channels,) and layer.bias.device == weight.device
                  and layer.bias.dtype == weight.dtype, "invalid convolution bias")
        # Construct only the module metadata. Adapting weights must not
        # consume a random draw or allocate a second temporary filter.
        result = cls.__new__(cls)
        nn.Module.__init__(result)
        factory_options(weight.device, weight.dtype)
        shape = result._configure(session, layer.in_channels, layer.out_channels, layer.kernel_size, rank, spec)
        check(tuple(weight.shape) == shape, "malformed filter")
        result.register_parameter("weight", _parameter(weight, share))
        result.register_parameter("bias", _parameter(layer.bias, share))
        result.register_parameter("gain", None)
        return result.train(layer.training)

    def export(self, *, share=False):
        """Export when the entire unmasked operation is a standard torch.nn layer."""
        boolean(share, "share")
        _plain(self)
        spec = self.spec
        check(self.gain is None and spec.activation == "identity" and spec.alpha == 1.,
              "gain, scaling or activation requires an explicit fusion step")
        check(spec.layout != "channels_last", "PyTorch expects channel-first logical axes")
        if spec.transpose:
            check(spec.boundary == "zeros", "transposed border extensions require a B2 operator")
        padding = spec.padding
        if isinstance(padding, str):
            if padding == "valid":
                padding = 0
            else:
                check(padding == "same" and max(vector(spec.stride, self.rank, "stride")) == 1,
                      "strided or lower same padding is unavailable in torch.nn")
        elif isinstance(padding, tuple) and isinstance(padding[0], tuple):
            check(all(left == right for left, right in padding), "asymmetric padding requires an adapter")
            padding = tuple(p[0] for p in padding)
        layer_type = (_REVERSE if spec.transpose else _DIRECT)[self.rank - 1]
        kwargs = {"output_padding": spec.output_padding} if spec.transpose else {}
        output = layer_type(self.in_channels, self.out_channels, self.kernel_size, stride=spec.stride,
                            padding=padding, dilation=spec.dilation, groups=spec.groups,
                            bias=self.bias is not None, padding_mode=spec.boundary,
                            device="meta", dtype=self.weight.dtype, **kwargs)
        output.weight = _parameter(self.weight, share)
        output.bias = _parameter(self.bias, share)
        return output.train(self.training)

    def extra_repr(self):
        return (f"{self.in_channels}, {self.out_channels}, kernel_size={self.kernel_size}, "
                f"bias={self.bias is not None}, gain={self.gain is not None}, spec={self.spec}")


def _channel_vector(tensor, channels, name, default):
    if tensor is None:
        return torch.full((channels,), float(default), dtype=torch.float64, device="cpu")
    check(tensor.shape == (channels,) and tensor.is_floating_point(), f"invalid {name}")
    vector = tensor.detach().to(device="cpu", dtype=torch.float64, copy=True)
    check(bool(vector.isfinite().all()), f"nonfinite {name}")
    return vector


def _frozen(tensor, like):
    converted = tensor.to(dtype=like.dtype)
    check(bool(converted.isfinite().all()), "folded parameters exceed the convolution dtype")
    return nn.Parameter(converted.to(device=like.device), requires_grad=False)


@torch.no_grad()
def fold_batch_norm(layer, norm):
    """Freeze an eval-mode ConvNd followed by a running-stat BatchNorm.

    Compute the affine parameters and channel scaling in FP64. For a
    transposed grouped filter the output axis is split over groups and
    the second filter dimension. Never modify the supplied layers.
    """
    check(type(layer) is ConvNd and type(norm) is _NORMS[layer.rank - 1], "incompatible BatchNorm rank")
    _plain(layer)
    _plain(norm)
    check(not layer.training and not norm.training and norm.track_running_stats
          and norm.running_mean is not None and norm.running_var is not None,
          "folding requires evaluation mode with running statistics")
    spec = layer.spec
    check(spec.layout != "channels_last", "BatchNorm uses channel-first logical axes")
    check(spec.activation == "identity" and norm.num_features == layer.out_channels,
          "expected linear activation and matching BatchNorm features")
    channels = layer.out_channels
    var = _channel_vector(norm.running_var, channels, "running variance", 0.)
    mean = _channel_vector(norm.running_mean, channels, "running mean", 0.)
    shift = _channel_vector(norm.bias, channels, "normalization bias", 0.)
    scale = _channel_vector(norm.weight, channels, "normalization weight", 1.)
    epsilon = scalar(norm.eps, "normalization epsilon", low=0.)
    check(bool((var >= 0).all()) and bool((var + epsilon > 0).all()), "invalid running variance")
    scale = scale * torch.rsqrt(var + epsilon)
    gain = _channel_vector(layer.gain, channels, "channel gain", 1.)
    bias = _channel_vector(layer.bias, channels, "convolution bias", 0.)
    folded_bias = (bias * gain - mean) * scale + shift
    factor = scale * gain * spec.alpha
    matrix = layer.weight.detach().to(device="cpu", dtype=torch.float64)
    if spec.transpose:
        grouped = matrix.reshape(spec.groups, layer.in_channels // spec.groups,
                                 channels // spec.groups, *layer.kernel_size)
        multiplier = factor.reshape(spec.groups, 1, channels // spec.groups, *([1] * layer.rank))
        matrix = (grouped * multiplier).reshape_as(matrix)
    else:
        matrix = matrix * factor.reshape(channels, *([1] * (layer.rank + 1)))
    weight = _frozen(matrix, layer.weight)
    bias = _frozen(folded_bias, layer.weight)
    # The folded operator represents an ordinary image-to-image path.
    # Preserve arbitrary asymmetric and strided-same padding in the plan.
    return FrozenConv(layer, weight, bias)


class FrozenConv(Bound, nn.Module):
    """A standalone folded inference operation with no residual input."""

    def __init__(self, layer, weight, bias):
        super().__init__()
        self._bind(layer.session)
        self.spec = replace(layer.spec, alpha=1., beta=1.)
        self.register_buffer("weight", weight.detach())
        self.register_buffer("bias", bias.detach())
        self.eval()

    def forward(self, input, output_size=None):
        check(isinstance(input, torch.Tensor) and input.ndim == self.weight.ndim,
              "folded BatchNorm requires a batch dimension")
        return self.spec(self.session, input, self.weight, self.bias, output_size=output_size)
