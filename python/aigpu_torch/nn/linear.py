# SPDX-License-Identifier: Apache-2.0
"""Projection, low rank adaptation, activation and grouped normalization modules."""

from __future__ import annotations

import math

import torch
from torch import nn

from ..kernels.execution import check, integer, scalar, select
from ..kernels.operators import Activation, Operator, linear, normalize, pointwise, softmax
from .base import Bound, boolean, factory_options, input_width, optional, session_type


class Linear(Bound, nn.Linear):
    """Project using an explicit B2 library. Weights have PyTorch Linear layout.

    A nonzero rank adds `adapter_scale * (up @ down)` to the matrix.
    New adapters start at zero and keep the base trainable by default.
    """

    def __init__(self, session, in_features, out_features, bias=True, *,
                 rank=0, adapter_scale=None, freeze_base=False, activation="identity",
                 arithmetic="fma", device=None, dtype=None):
        session_type(session)
        integer(in_features, "input width")
        integer(out_features, "output width")
        integer(rank, "rank", 0)
        boolean(bias, "bias")
        boolean(freeze_base, "freeze_base")
        if adapter_scale is None:
            adapter_scale = 1 / rank if rank else 0.
        scale = scalar(adapter_scale, "adapter scale")
        check(bool(scale) == bool(rank), "nonzero adapter scale and rank must be specified together")
        spec = Operator("linear", activation=activation, arithmetic=arithmetic, adapter=scale)
        options = factory_options(device, dtype)
        super().__init__(in_features, out_features, bias, **options)
        self._bind(session)
        self.activation = spec.activation
        self.arithmetic = spec.arithmetic
        self.rank = rank
        self.adapter_scale = scale
        optional(self, "down", (rank, in_features), options, rank)
        optional(self, "up", (out_features, rank), options, rank)
        self.reset_adapter()
        if freeze_base:
            self.set_base_trainable(False)

    def reset_parameters(self):
        super().reset_parameters()
        if hasattr(self, "rank"):
            self.reset_adapter()

    def reset_adapter(self):
        if self.rank:
            nn.init.kaiming_uniform_(self.down, a=math.sqrt(5))
            nn.init.zeros_(self.up)

    def set_base_trainable(self, enabled=True):
        boolean(enabled, "trainability")
        self.weight.requires_grad_(enabled)
        if self.bias is not None:
            self.bias.requires_grad_(enabled)
        return self

    def forward(self, input, *, residual=None, gate=None, gain=None, row_gain=None, row_bias=None):
        input_width(input, self.in_features)
        return linear(self.session, input, self.weight, self.bias, down=self.down, up=self.up,
                      adapter=self.adapter_scale, activation=self.activation, arithmetic=self.arithmetic,
                      residual=residual, gate=gate, gain=gain, row_gain=row_gain, row_bias=row_bias)

    def effective_weight(self):
        if not self.rank:
            return self.weight
        # A caller may export while training under autocast. Even with
        # explicit FP32 arguments, matmul is eligible for autocasting.
        with torch.autocast(device_type=self.weight.device.type, enabled=False):
            delta = self.up.float() @ self.down.float()
            return (self.weight.float() + delta * self.adapter_scale).to(self.weight.dtype)

    @torch.no_grad()
    def export_linear(self):
        """Return an independent PyTorch projection with the adapter merged.

        Export of fused activations is rejected so a consumer cannot
        unknowingly omit part of the operator.
        """
        check(self.activation.kind == "identity", "cannot export a fused activation as Linear")
        result = nn.Linear(self.in_features, self.out_features, bias=self.bias is not None,
                           device="meta", dtype=self.weight.dtype)
        trainable = self.weight.requires_grad or bool(self.rank and
                                                    (self.up.requires_grad or self.down.requires_grad))
        result.weight = nn.Parameter(self.effective_weight().detach().clone(), requires_grad=trainable)
        if self.bias is not None:
            result.bias = nn.Parameter(self.bias.detach().clone(), requires_grad=self.bias.requires_grad)
        return result.train(self.training)

    @classmethod
    def from_linear(cls, session, layer, *, share=False, **options):
        """Adapt an existing projection without changing its stored matrix or bias."""
        check(type(layer) is nn.Linear, "expected an ordinary nn.Linear")
        boolean(share, "share")
        freeze = options.pop("freeze_base", False)
        boolean(freeze, "freeze_base")
        check(not (share and freeze), "freezing a shared projection would mutate the original model")
        if not options and cls is Linear:
            # A plain conversion already has every weight. Construct the
            # metadata without allocating a second matrix or advancing RNG.
            factory_options(layer.weight.device, layer.weight.dtype)
            result = cls.__new__(cls)
            nn.Module.__init__(result)
            result._bind(session)
            result.in_features = integer(layer.in_features, "input width")
            result.out_features = integer(layer.out_features, "output width")
            check(layer.weight.shape == (result.out_features, result.in_features),
                  "unexpected linear weight shape")
            check(layer.bias is None or (layer.bias.shape == (result.out_features,)
                  and layer.bias.device == layer.weight.device and layer.bias.dtype == layer.weight.dtype),
                  "unexpected linear bias")
            result.rank = 0
            result.activation = Activation()
            result.adapter_scale = 0.
            result.arithmetic = "fma"
            for key in ("weight", "bias", "down", "up"):
                result.register_parameter(key, None)
        else:
            result = cls(session, layer.in_features, layer.out_features, layer.bias is not None,
                         dtype=layer.weight.dtype, device=layer.weight.device, **options)

        def transform(value):
            if value is None or share:
                return value
            return nn.Parameter(value.detach().clone(), requires_grad=value.requires_grad and not freeze)

        result.weight = transform(layer.weight)
        result.bias = transform(layer.bias)
        return result.train(layer.training)

    def extra_repr(self):
        base = super().extra_repr()
        extra = f", rank={self.rank}, adapter_scale={self.adapter_scale:g}" if self.rank else ""
        return f"{base}, activation={self.activation.kind}, arithmetic={self.arithmetic}{extra}"


class Normalization(Bound, nn.Module):
    """Last-axis LayerNorm or RMSNorm with optional uneven contiguous groups."""

    def __init__(self, session, width, *, rms=False, groups=1, epsilon=1e-5, affine=True,
                 bias=None, unit_offset=False, device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.width = integer(width, "width")
        self.rms = boolean(rms, "rms")
        self.groups = integer(groups, "groups", 1, width)
        self.epsilon = scalar(epsilon, "epsilon", low=0.)
        check(self.epsilon > 0., "epsilon must be positive")
        self.unit_offset = boolean(unit_offset, "unit_offset")
        boolean(affine, "affine")
        if bias is None:
            bias = affine and not rms
        boolean(bias, "bias")
        check(affine or not (unit_offset or bias), "bias and unit offset require affine normalization")
        options = factory_options(device, dtype)
        optional(self, "weight", (width,), options, affine)
        optional(self, "bias", (width,), options, bias)
        self.reset_parameters()

    def reset_parameters(self):
        if self.weight is not None:
            nn.init.constant_(self.weight, 0. if self.unit_offset else 1.)
        if self.bias is not None:
            nn.init.zeros_(self.bias)

    def forward(self, input, *, residual=None, gate=None):
        input_width(input, self.width)
        return normalize(self.session, input, self.weight, self.bias, rms=self.rms,
                         groups=self.groups, epsilon=self.epsilon, unit_offset=self.unit_offset,
                         residual=residual, gate=gate)

    def extra_repr(self):
        return (f"width={self.width}, rms={self.rms}, groups={self.groups}, "
                f"epsilon={self.epsilon:g}, unit_offset={self.unit_offset}")


class Pointwise(Bound, nn.Module):
    def __init__(self, session, activation="identity"):
        super().__init__()
        self._bind(session)
        self.activation = activation if isinstance(activation, Activation) else Activation(activation)

    def forward(self, input, *, gain=None, bias=None, residual=None, gate=None):
        return pointwise(self.session, input, self.activation, gain=gain, bias=bias,
                         residual=residual, gate=gate)

    def extra_repr(self):
        return str(self.activation)


class Softmax(Bound, nn.Module):
    def __init__(self, session, *, log=False, scale=1., cap=0.):
        super().__init__()
        self._bind(session)
        self.log = boolean(log, "log")
        op = Operator("log_softmax" if self.log else "softmax", alpha=scale, cap=cap)
        self.scale = op.alpha
        self.cap = op.cap

    def forward(self, input, *, bias=None, score_bias=None):
        return softmax(self.session, input, log=self.log, scale=self.scale,
                       cap=self.cap, bias=bias, score_bias=score_bias)


class GatedMLP(Bound, nn.Module):
    """Up projection, gated nonlinear projection and down projection."""

    def __init__(self, session, width, intermediate, *, activation="silu",
                 bias=False, arithmetic="fma", device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.width = integer(width, "model width")
        self.intermediate = integer(intermediate, "intermediate width")
        select(activation, ("silu", "relu", "gelu", "gelu_tanh", "squared_relu"), "gated activation")
        options = dict(bias=bias, arithmetic=arithmetic, device=device, dtype=dtype)
        self.up_proj = Linear(session, width, intermediate, **options)
        self.gate_proj = Linear(session, width, intermediate, activation=activation, **options)
        self.down_proj = Linear(session, intermediate, width, **options)

    def forward(self, input, *, residual=None):
        hidden = self.gate_proj(input, gate=self.up_proj(input))
        return self.down_proj(hidden, residual=residual)
