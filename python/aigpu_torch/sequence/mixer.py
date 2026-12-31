# SPDX-License-Identifier: Apache-2.0
"""Project, filter, scan and read out a grouped selective sequence layer."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
import math

import torch
from torch import nn

from ..kernels.execution import FLOATS, check, dims, integer, scalar
from ..nn import Linear, Normalization
from ..nn.base import Bound, boolean, input_width
from .causal import Causal
from .layers import Dynamics, Filter, controls
from .scan import Scan
from .shared import time_shape
from .state import Geometry, State, Step
from .stream import Stream


@dataclass(frozen=True, slots=True)
class Layout:
    """Packed gate, X, B, C and duration projections in Mamba-2 order."""

    width: int
    channels: int
    states: int
    heads: int
    groups: int = 1
    kernel: int = 4
    bias: bool = False
    conv_bias: bool = True
    epsilon: float = 1.e-5
    minimum: float = 0.
    maximum: float = 0.

    def __post_init__(self):
        for name in ("width", "channels", "states", "heads", "groups", "kernel"):
            integer(getattr(self, name), name)
        check(self.channels % self.heads == 0 and self.heads % self.groups == 0,
              "channel and head counts must divide evenly")
        integer(self.projected, "input projection width")
        boolean(self.bias, "projection bias")
        boolean(self.conv_bias, "filter bias")
        for name in ("epsilon", "minimum", "maximum"):
            object.__setattr__(self, name, scalar(getattr(self, name), name, low=0.))
        check(self.epsilon > 0, "normalization epsilon must be positive")
        check(not self.maximum or self.maximum >= self.minimum, "duration bounds are reversed")

    @property
    def coefficient(self):
        return self.groups * self.states

    @property
    def features(self):
        return self.channels + 2 * self.coefficient

    @property
    def projected(self):
        return self.channels + self.features + self.heads

    @property
    def geometry(self):
        return Geometry(self.channels, self.states, self.features, self.kernel - 1)

    @classmethod
    def from_config(cls, config):
        """Parse the supported fields of a local Transformers Mamba2Config dictionary."""
        check(isinstance(config, Mapping) and config.get("model_type") == "mamba2",
              "expected a Mamba-2 configuration")
        check(config.get("hidden_act", "silu") in ("silu", "swish"), "unsupported convolution activation")
        check(config.get("rms_norm", True) is True, "mixer requires gated RMSNorm")
        width = integer(config.get("hidden_size"), "model width")
        expand = integer(config.get("expand"), "expansion factor")
        heads = integer(config.get("num_heads"), "heads")
        head_dim = integer(config.get("head_dim"), "head width")
        check(expand * width == heads * head_dim, "inconsistent head and projection dimensions")
        limit = config.get("time_step_limit", (0., math.inf))
        check(isinstance(limit, (tuple, list)) and len(limit) == 2, "invalid time-step limits")
        maximum = 0. if limit[1] == math.inf else scalar(limit[1], "time-step maximum")
        check(limit[1] == math.inf or maximum > 0., "expected a positive upper time-step bound")
        return cls(width, width * expand, config.get("state_size"), heads, config.get("n_groups", 1),
                   config.get("conv_kernel", 4), config.get("use_bias", False),
                   config.get("use_conv_bias", True), config.get("layer_norm_epsilon", 1.e-5),
                   limit[0], maximum)


def _mapping(layout):
    names = {
        "A_log": "dynamics.a_log",
        "D": "dynamics.skip",
        "dt_bias": "dynamics.dt_bias",
        "in_proj.weight": "in_proj.weight",
        "out_proj.weight": "out_proj.weight",
        "conv1d.weight": "filter.weight",
        "norm.weight": "norm.weight",
    }
    if layout.bias:
        names.update({"in_proj.bias": "in_proj.bias", "out_proj.bias": "out_proj.bias"})
    if layout.conv_bias:
        names["conv1d.bias"] = "filter.bias"
    return names


def _convert(source, target, name):
    check(dims(source, name) == tuple(target.shape), f"wrong projected checkpoint shape for {name}")
    check(source.dtype in FLOATS and source.device.type in ("cpu", "aigpu"),
          f"unsupported checkpoint type for {name}")
    value = source.detach().to(device=target.device, dtype=target.dtype, copy=True)
    check(bool(value.isfinite().all()), f"nonfinite checkpoint parameter {name}")
    return value


class Mixer(Bound, nn.Module):
    """One recurrent mixer. Layer state is always an explicit value."""

    def __init__(self, session, layout, *, stream=Stream(), checkpoint="auto", device=None, dtype=None):
        super().__init__()
        self._bind(session)
        check(isinstance(layout, Layout), "expected a sequence Layout")
        check(isinstance(stream, Stream), "expected a sequence Stream")
        self.layout = layout
        self.stream = stream
        scan = Scan(head_skip=True, minimum=layout.minimum, maximum=layout.maximum, checkpoint=checkpoint)
        causal = Causal(layout.features, activation="silu")
        options = dict(device=device, dtype=dtype)
        self.in_proj = Linear(session, layout.width, layout.projected, bias=layout.bias, **options)
        self.filter = Filter(session, layout.features, layout.kernel, spec=causal, bias=layout.conv_bias,
                             stream=stream, **options)
        self.dynamics = Dynamics(session, layout.channels, layout.states, heads=layout.heads,
                                 groups=layout.groups, scalar_a=True, spec=scan, stream=stream,
                                 device=device, dtype=torch.float32)
        self.norm = Normalization(session, layout.channels, epsilon=layout.epsilon, rms=True, **options)
        self.out_proj = Linear(session, layout.channels, layout.width, bias=layout.bias, **options)

    def get_extra_state(self):
        return {"version": 1, "layout": asdict(self.layout)}

    def set_extra_state(self, state):
        check(self.get_extra_state() == state, "mixer configuration differs from checkpoint")

    def parameters_by_key(self):
        """Reference parameters in the local Transformers mixer namespace."""
        return {key: self.get_parameter(name) for key, name in _mapping(self.layout).items()}

    def _prepare(self, tensors, prefix):
        check(isinstance(tensors, Mapping) and isinstance(prefix, str), "invalid parameter dictionary")
        expected = self.parameters_by_key()
        observed = {k[len(prefix):] for k in tensors if isinstance(k, str) and k.startswith(prefix)}
        check(observed == set(expected), "incomplete or unexpected mixer checkpoint keys")
        return [(parameter, _convert(tensors[prefix + name], parameter, prefix + name))
                for name, parameter in expected.items()]

    @torch.no_grad()
    def import_weights(self, tensors, *, prefix=""):
        """Validate every selected tensor, then copy without rebinding parameters."""
        for target, value in self._prepare(tensors, prefix):
            target.copy_(value)
        return self

    def export_weights(self, *, prefix=""):
        check(isinstance(prefix, str), "expected a text checkpoint prefix")
        return {prefix + k: t.detach().to(device="cpu", copy=True, memory_format=torch.contiguous_format)
                for k, t in self.parameters_by_key().items()}

    def zero_state(self, batches, *, max_bytes=None):
        return self.layout.geometry.zeros(batches, device=self.in_proj.weight.device, max_bytes=max_bytes)

    def forward(self, input, *, state=None, boundaries=None, final=False, residual=None):
        layout = self.layout
        boolean(final, "return mixer state")
        batches, tokens, _ = time_shape(input, "mixer input")
        input_width(input, layout.width)
        controls(boundaries)
        if state is not None:
            layout.geometry.validate(state, batches, input.device)
        if residual is not None:
            check(time_shape(residual, "residual") == tuple(input.shape) and
                  residual.device == input.device and residual.dtype in FLOATS, "invalid mixer residual")
        if boundaries is not None:
            boundaries.validate((batches, tokens), input.device)
        z, xbc, dt = self.in_proj(input).split((layout.channels, layout.features, layout.heads), dim=-1)
        convolved = self.filter(xbc, boundaries=boundaries, initial=state.history if state else None,
                                final=final and layout.kernel > 1)
        pieces = (layout.channels, layout.coefficient, layout.coefficient)
        x, b, c = convolved.output.split(pieces, dim=-1)
        shape = (batches, tokens, layout.groups, layout.states)
        mixed = self.dynamics(x, dt, b.reshape(shape), c.reshape(shape), gate=z, boundaries=boundaries,
                              initial=state.scan if state else None, final=final)
        projected = self.out_proj(self.norm(mixed.output), residual=residual)
        if boundaries is not None:
            # Output bias or a residual would otherwise revive disabled rows.
            projected = projected.masked_fill(~boundaries.enabled.bool().unsqueeze(-1), 0.)
        current = State(mixed.carry(), convolved.final) if final else None
        return Step(projected, current)
