# SPDX-License-Identifier: Apache-2.0
"""Dense and routed pre-normalized transformer building blocks."""

from __future__ import annotations

from torch import nn

from ..kernels.execution import check, integer
from .attention import GroupedAttention
from .base import Bound, boolean, input_width
from .experts import Mixture
from .linear import GatedMLP, Normalization


class TransformerBlock(Bound, nn.Module):
    """Pre-normalized attention, residual and gated feed-forward sublayers."""

    def __init__(self, session, width, heads, intermediate, *, kv_heads=None,
                 policy=None, activation="silu", rms=True, epsilon=1e-5,
                 residual_bias=False, attention_bias=False, device=None, dtype=None,
                 **attention_options):
        super().__init__()
        self._bind(session)
        self.width = integer(width, "width")
        self.rms = boolean(rms, "rms")
        options = dict(device=device, dtype=dtype)
        norm = dict(rms=rms, epsilon=epsilon, **options)
        self.input_layernorm = Normalization(session, width, **norm)
        self.post_attention_layernorm = Normalization(session, width, **norm)
        self.self_attn = GroupedAttention(session, width, heads, kv_heads=kv_heads,
                                          bias=attention_bias, **attention_options, **options)
        ff = dict(activation=activation, bias=residual_bias, **options)
        if policy is None:
            self.mlp = GatedMLP(session, width, intermediate, **ff)
        else:
            self.mlp = Mixture(session, width, intermediate, policy, **ff)

    def forward(self, input, *, enabled=None, **attention_options):
        input_width(input, self.width)
        sparse = isinstance(self.mlp, Mixture)
        check(enabled is None or sparse, "enabled is a routing mask for expert blocks")
        projected = self.self_attn(self.input_layernorm(input), residual=input, **attention_options)
        normalized = self.post_attention_layernorm(projected)
        if sparse:
            return self.mlp(normalized, enabled=enabled, residual=projected)
        return self.mlp(normalized, residual=projected)
