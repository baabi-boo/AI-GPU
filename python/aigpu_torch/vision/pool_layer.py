# SPDX-License-Identifier: Apache-2.0
"""Bound fixed-window, adaptive and learnable reduction layers."""

from __future__ import annotations

import math

import torch
from torch import nn

from ..kernels.execution import check, integer, scalar
from ..nn.base import Bound, factory_options, parameter
from .layer import _plain
from .pooling import Pooling, _THERMAL


_MAX = (nn.MaxPool1d, nn.MaxPool2d, nn.MaxPool3d)
_AVG = (nn.AvgPool1d, nn.AvgPool2d, nn.AvgPool3d)
_ADAPTIVE_MAX = (nn.AdaptiveMaxPool1d, nn.AdaptiveMaxPool2d, nn.AdaptiveMaxPool3d)
_ADAPTIVE_AVG = (nn.AdaptiveAvgPool1d, nn.AdaptiveAvgPool2d, nn.AdaptiveAvgPool3d)


def _settings(layer):
    for family in (_MAX, _AVG, _ADAPTIVE_MAX, _ADAPTIVE_AVG):
        if type(layer) in family:
            rank = family.index(type(layer)) + 1
            break
    else:
        raise ValueError("expected an ordinary MaxPool, AvgPool or adaptive counterpart")
    _plain(layer)
    maximum = family in (_MAX, _ADAPTIVE_MAX)
    adaptive = family in (_ADAPTIVE_MAX, _ADAPTIVE_AVG)
    settings = dict(mode="max" if maximum else "mean", rank=rank)
    if maximum:
        settings["return_indices"] = layer.return_indices
    if adaptive:
        settings["output_size"] = layer.output_size
        return settings
    settings.update(kernel_size=layer.kernel_size, padding=layer.padding, stride=layer.stride,
                    ceil_mode=layer.ceil_mode)
    if maximum:
        settings["dilation"] = layer.dilation
    else:
        settings["include_pad"] = layer.count_include_pad
        settings["divisor"] = getattr(layer, "divisor_override", None)
    return settings


class PoolNd(Bound, nn.Module):
    """Reusable pooling with an optional positive channel temperature.

    With a learnable temperature, the trainable parameter stores the
    logarithm of the excess over a strictly positive floor. The scalar
    initial temperature in the policy defaults to one.
    """

    def __init__(self, session, spec, *, learnable_channels=None, floor=1.e-6, device=None, dtype=None):
        super().__init__()
        self._bind(session)
        check(type(spec) is Pooling, "expected a Pooling policy")
        self.spec = spec
        self.floor = scalar(floor, "temperature floor", low=0.)
        check(self.floor > 0., "temperature floor must be positive")
        if learnable_channels is None:
            self.register_parameter("log_temperature", None)
        else:
            channels = integer(learnable_channels, "temperature channels")
            check(spec.mode in _THERMAL, "only thermal pooling can learn temperatures")
            check((spec.temperature or 1.) > self.floor, "initial temperature must exceed the floor")
            self.log_temperature = parameter((channels,), factory_options(device, dtype))
            self.reset_parameters()

    def reset_parameters(self):
        if self.log_temperature is not None:
            initial = math.log((self.spec.temperature or 1.) - self.floor)
            nn.init.constant_(self.log_temperature, initial)

    @property
    def temperature(self):
        if self.log_temperature is None:
            return None
        return self.log_temperature.float().exp() + self.floor

    def forward(self, input, *, enabled=None):
        return self.spec(self.session, input, enabled=enabled, temperature=self.temperature)

    def estimate(self, input, *, enabled=None, gradients=None):
        return self.spec.estimate(self.session, input, enabled=enabled, temperature=self.temperature,
                                  gradients=gradients)

    @classmethod
    def from_module(cls, session, layer, *, layout="preserve", indexed=False):
        policy = Pooling(**_settings(layer), layout=layout, indexed=indexed)
        return cls(session, policy).train(layer.training)

    def extra_repr(self):
        learned = self.log_temperature is not None
        extra = f", learnable_channels={self.log_temperature.numel()}, floor={self.floor:g}" if learned else ""
        return f"spec={self.spec}{extra}"
