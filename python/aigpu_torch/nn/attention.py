# SPDX-License-Identifier: Apache-2.0
"""Grouped self- and cross-attention modules backed by the native FP32 kernels."""

from __future__ import annotations

from dataclasses import dataclass

import torch
from torch import nn

from ..kernels.attention import Attention
from ..kernels.attention_layout import Rotation
from ..kernels.execution import check, dims, integer, scalar
from .base import Bound, boolean, input_width
from .linear import Linear


@dataclass(frozen=True, slots=True)
class Context:
    output: torch.Tensor
    logsumexp: torch.Tensor
    entropy: torch.Tensor


class GroupedAttention(Bound, nn.Module):
    """Batched attention in [batch, time, model width] order.

    Dropout samples a new keep mask in training only. Pass an explicit
    mask to replay an earlier decision, including during checkpointing.
    The module does not store a mutable cache or attention tape.
    """

    def __init__(self, session, width, heads, *, kv_heads=None, head_dim=None,
                 value_dim=None, context_dim=None, bias=False, causal=False,
                 window=None, sinks=0, dropout=0., cap=0., partitions=0,
                 rotation=None, rotary_positions=None, rotary_dim=None, base=10000.,
                 arithmetic="fma", device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.width = integer(width, "width")
        self.heads = integer(heads, "heads")
        self.kv_heads = heads if kv_heads is None else integer(kv_heads, "KV heads")
        check(heads % self.kv_heads == 0, "heads must be divisible by kv_heads")
        if head_dim is None:
            check(width % heads == 0, "supply head_dim when width is not divisible by heads")
            head_dim = width // heads
        self.head_dim = integer(head_dim, "head dimension")
        self.value_dim = self.head_dim if value_dim is None else integer(value_dim, "value dimension")
        self.context_dim = width if context_dim is None else integer(context_dim, "context dimension")
        self.causal = boolean(causal, "causal")
        self.window = None if window is None else integer(window, "window")
        self.sinks = integer(sinks, "sinks", 0)
        self.partitions = integer(partitions, "partitions", 0)
        self.dropout = scalar(dropout, "dropout", low=0.)
        check(self.dropout < 1., "dropout must be less than one")
        self.cap = scalar(cap, "cap", low=0.)
        options = dict(bias=bias, arithmetic=arithmetic, device=device, dtype=dtype)
        self.q_proj = Linear(session, width, self.heads * self.head_dim, **options)
        self.k_proj = Linear(session, self.context_dim, self.kv_heads * self.head_dim, **options)
        self.v_proj = Linear(session, self.context_dim, self.kv_heads * self.value_dim, **options)
        self.o_proj = Linear(session, self.heads * self.value_dim, width, **options)
        if rotary_positions is not None:
            rotation = Rotation() if rotation is None else rotation
            check(isinstance(rotation, Rotation), "invalid rotary configuration")
            if rotary_dim is None:
                rotary_dim = self.head_dim - rotation.first_feature
            integer(rotary_dim, "rotary dimension", 2, self.head_dim - rotation.first_feature)
            table = rotation.table(rotary_positions, rotary_dim, base=base,
                                   device=self.q_proj.weight.device)
        else:
            check(rotation is None and rotary_dim is None and base == 10000.,
                  "rotary settings require a position count")
            table = None
        self.rotation = rotation
        self.register_buffer("rotary", table, persistent=False)

    def _project(self, input, context):
        b, t, _ = dims(input, "input", minimum=3, maximum=3)
        input_width(input, self.width)
        if context is None:
            context = input
        batches, length, _ = dims(context, "context", minimum=3, maximum=3)
        check(b == batches, "batch size mismatch")
        input_width(context, self.context_dim, "context")
        q = self.q_proj(input).reshape(b, t, self.heads, self.head_dim)
        k = self.k_proj(context).reshape(b, length, self.kv_heads, self.head_dim)
        v = self.v_proj(context).reshape(b, length, self.kv_heads, self.value_dim)
        return q.transpose(1, 2), k.transpose(1, 2), v.transpose(1, 2)

    def sample_keep(self, batch, queries, keys, *, generator=None):
        """Draw one Bernoulli decision per attention score on the projection device."""
        shape = (integer(batch, "batch"), self.heads, integer(queries, "queries"), integer(keys, "keys"))
        if not (self.training and self.dropout):
            return None
        sample = torch.rand(shape, generator=generator, dtype=torch.float32,
                            device=self.q_proj.weight.device)
        return sample >= self.dropout

    def _run(self, input, context, *, statistics, mask=None, bias=None, sequences=None, blocks=None,
             keep=None, generator=None, slopes=None, head_scales=None, scale=None, residual=None):
        check(keep is None or generator is None, "supply a keep mask or a generator")
        dropout = self.dropout if self.training else 0.
        check(dropout or (keep is None and generator is None), "dropout is disabled")
        q, k, v = self._project(input, context)
        if keep is None:
            keep = self.sample_keep(q.shape[0], q.shape[2], k.shape[2], generator=generator)
        left = None if self.window is None else self.window - 1
        op = Attention(partitions=self.partitions, left=left, right=0 if self.causal else None,
                       sinks=self.sinks, logsumexp=statistics, entropy=statistics)
        result = op(self.session, q, k, v, sequences=sequences, bias=bias, blocks=blocks, mask=mask,
                    scale=scale, cap=self.cap, slopes=slopes, head_scales=head_scales, keep=keep,
                    multiplier=1 / (1 - dropout) if dropout else None,
                    rotary=self.rotary, rotation=self.rotation)
        joined = result.output.transpose(1, 2).reshape(q.shape[0], q.shape[2], -1)
        output = self.o_proj(joined, residual=residual)
        if statistics:
            return Context(output, result.logsumexp, result.entropy)
        return output

    def forward(self, input, context=None, **options):
        return self._run(input, context, statistics=False, **options)

    def with_statistics(self, input, context=None, **options):
        """Return projected activations and differentiable FP32 attention statistics."""
        return self._run(input, context, statistics=True, **options)

    def extra_repr(self):
        return (f"width={self.width}, heads={self.heads}, kv_heads={self.kv_heads}, "
                f"causal={self.causal}, dropout={self.dropout:g}")
