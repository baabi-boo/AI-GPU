# SPDX-License-Identifier: Apache-2.0
"""Session-bound causal filters and learned continuous-time recurrences."""

from __future__ import annotations

from dataclasses import asdict
import math

import torch
from torch import nn

from ..kernels.execution import check, integer, scalar
from ..nn.base import Bound, boolean, factory_options, input_width, optional, parameter
from .causal import Causal
from .scan import Scan
from .stream import Boundaries, Stream


def _check_stream(stream):
    check(isinstance(stream, Stream), "expected a time-window Stream")
    return stream


def controls(boundaries):
    check(boundaries is None or isinstance(boundaries, Boundaries), "invalid sequence boundaries")
    return {} if boundaries is None else boundaries.operands()


class Filter(Bound, nn.Module):
    """Grouped channels-last filter with optional state, input and output streams."""

    def __init__(self, session, channels, width, *, output=None, bias=True, spec=Causal(),
                 stream=Stream(), device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.channels = integer(channels, "input channels")
        self.width = integer(width, "filter width")
        self.output = channels if output is None else integer(output, "output channels")
        check(type(spec) is Causal, "expected a Causal operator")
        self.spec = spec
        self.stream = _check_stream(stream)
        self.history = spec.history(width)
        check(channels % spec.groups == 0 and self.output % spec.groups == 0,
              "filters must have equally sized channel groups")
        options = factory_options(device, dtype)
        self.weight = parameter((self.output, channels // spec.groups, width), options)
        optional(self, "bias", (self.output,), options, boolean(bias, "filter bias"))
        self.reset_parameters()

    def reset_parameters(self):
        nn.init.kaiming_uniform_(self.weight, a=math.sqrt(5))
        if self.bias is not None:
            bound = (self.weight.size(1) * self.width) ** -.5
            nn.init.uniform_(self.bias, -bound, bound)

    @classmethod
    def from_conv(cls, session, layer, *, activation="identity", share=False, stream=Stream()):
        """Reuse weights from an ordinary, stride-one unpadded PyTorch filter.

        The caller must supply channels-last data. This forward adds
        left history, so a length T sequence always has T output rows.
        """
        boolean(share, "share")
        check(type(layer) is nn.Conv1d and layer.stride == (1,) and
              layer.padding == (0,) and layer.padding_mode == "zeros",
              "expected a plain unpadded stride-one Conv1d")
        spec = Causal(layer.groups, layer.dilation[0], activation)
        result = cls(session, layer.in_channels, layer.kernel_size[0], output=layer.out_channels,
                     bias=layer.bias is not None, spec=spec, stream=stream, device=layer.weight.device,
                     dtype=layer.weight.dtype)

        def convert(value):
            if share or value is None:
                return value
            return nn.Parameter(value.detach().clone(), requires_grad=value.requires_grad)

        result.weight = convert(layer.weight)
        result.bias = convert(layer.bias)
        return result.train(layer.training)

    def get_extra_state(self):
        return {"version": 1, "causal": asdict(self.spec)}

    def set_extra_state(self, state):
        check(state == self.get_extra_state(), "causal checkpoint configuration differs")

    def estimate(self, input, *, boundaries=None, **kwargs):
        return self.stream.estimate(self.session, self.spec, input, filter=self.weight, bias=self.bias,
                                    **controls(boundaries), **kwargs)

    def forward(self, input, *, initial=None, boundaries=None, final=False, input_gate=None,
                gate=None, residual=None):
        return self.stream(self.session, self.spec, input, filter=self.weight, bias=self.bias,
                           input_gate=input_gate, gate=gate, residual=residual, initial=initial,
                           final=final, **controls(boundaries))


def _duration(value, key):
    result = scalar(value, key, low=0.)
    check(result > 0, "initial durations must be positive")
    return result


class Dynamics(Bound, nn.Module):
    """A learned stable diagonal system with optional fixed input and output vectors.

    Durations and decay rates are trained in log-like domains. Provide
    the dynamic B or C coefficients at forward unless configured as
    fixed. Time-independent coefficients remain trainable.
    """

    def __init__(self, session, channels, states, *, heads=None, groups=1, scalar_a=False,
                 fixed_b=False, fixed_c=False, skip=True, bias=True, dt_min=.001, dt_max=.1,
                 spec=Scan(), stream=Stream(), device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.channels = integer(channels, "channels")
        self.states = integer(states, "states")
        self.heads = channels if heads is None else integer(heads, "heads")
        self.groups = integer(groups, "coefficient groups")
        check(self.channels % self.heads == 0 and self.heads % groups == 0,
              "coefficient groups and heads must divide channels")
        check(type(spec) is Scan and spec.log_a and spec.softplus,
              "learned dynamics require log rates and softplus durations")
        check(not spec.head_skip or skip, "head skips require skip parameters")
        self.spec = spec
        self.stream = _check_stream(stream)
        self.dt_min = _duration(dt_min, "minimum initial duration")
        self.dt_max = _duration(dt_max, "maximum initial duration")
        check(self.dt_min <= self.dt_max, "initial duration range is reversed")
        self.scalar_a = boolean(scalar_a, "scalar rate")
        options = factory_options(device, dtype)
        shape = (self.heads,) if self.scalar_a else (self.heads, states)
        self.a_log = parameter(shape, options)
        optional(self, "dt_bias", (self.heads,), options, boolean(bias, "duration bias"))
        optional(self, "skip", (self.heads if spec.head_skip else channels,), options, boolean(skip, "skip"))
        optional(self, "b", (channels, states), options, boolean(fixed_b, "fixed B"))
        optional(self, "c", (channels, states), options, boolean(fixed_c, "fixed C"))
        self.reset_parameters()

    @torch.no_grad()
    def reset_parameters(self):
        # Broadcast increasing decay rates along the state axis, or along
        # the head axis when a single decay governs the complete head.
        n = self.heads if self.scalar_a else self.states
        grid = torch.arange(1, n + 1, device="cpu", dtype=torch.float64).log()
        self.a_log.copy_(grid.expand(self.a_log.shape))
        if self.dt_bias is not None:
            log_dt = torch.empty((self.heads,), device="cpu", dtype=torch.float64)
            dt = log_dt.uniform_(math.log(self.dt_min), math.log(self.dt_max)).exp()
            # Stable inverse softplus for both small and large durations.
            bias = dt + (-torch.expm1(-dt)).log()
            converted = bias.to(dtype=self.dt_bias.dtype)
            check(bool(converted.isfinite().all()), "duration bias overflows parameter dtype")
            self.dt_bias.copy_(converted)
        if self.skip is not None:
            nn.init.ones_(self.skip)
        for value in (self.b, self.c):
            if value is not None:
                nn.init.uniform_(value, -self.states ** -.5, self.states ** -.5)

    def get_extra_state(self):
        options = asdict(self.spec)
        options.pop("checkpoint")
        return {"version": 1, "scan": options, "groups": self.groups, "channels": self.channels,
                "states": self.states, "heads": self.heads}

    def set_extra_state(self, state):
        check(state == self.get_extra_state(), "selective checkpoint configuration differs")

    def _coefficient(self, fixed, variable, label):
        check((fixed is None) != (variable is None), f"expected exactly one source for {label}")
        if variable is None:
            return fixed
        check(isinstance(variable, torch.Tensor) and variable.ndim == 4 and
              tuple(variable.shape[2:]) == (self.groups, self.states), f"incorrect dynamic {label} geometry")
        return variable

    def _options(self, delta, b, c, boundaries):
        return dict(delta=delta, a=self.a_log, b=self._coefficient(self.b, b, "B"),
                    c=self._coefficient(self.c, c, "C"), skip=self.skip, bias=self.dt_bias,
                    **controls(boundaries))

    def estimate(self, input, delta, b=None, c=None, *, boundaries=None, **kwargs):
        input_width(input, self.channels)
        return self.stream.estimate(self.session, self.spec, input,
                                    **self._options(delta, b, c, boundaries), **kwargs)

    def forward(self, input, delta, b=None, c=None, *, boundaries=None, initial=None, final=False, gate=None):
        input_width(input, self.channels)
        return self.stream(self.session, self.spec, input, **self._options(delta, b, c, boundaries),
                           initial=initial, final=final, gate=gate)
