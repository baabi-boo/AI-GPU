# SPDX-License-Identifier: Apache-2.0
"""Self-attention over document-packed batches and prepared QKV streams."""

from __future__ import annotations

from dataclasses import dataclass

import torch
from torch import nn

from ..kernels.attention import Attention
from ..kernels.execution import check, dims, integer, scalar
from ..nn.attention import Context
from ..nn.base import Bound, boolean, factory_options
from ..nn.linear import Linear
from .documents import Documents, Visibility
from .layers import Projection
from .native import Transform
from .rotary import PositionMap, RotaryTable


@dataclass(frozen=True, slots=True, eq=False, init=False)
class AttentionBatch:
    """Precomputed controls shared by all layers of one forward/backward.

    When using learned rotary offsets, construct a fresh batch for each
    graph. The compact table participates in the graph and accumulates
    contributions from each layer before differentiating the angles.
    """

    documents: Documents
    enabled: torch.Tensor
    visibility: Visibility
    positions: PositionMap | None

    @classmethod
    def prepare(cls, documents, *, rotary=None, device=None, storage="auto", max_bytes=1 << 26):
        return cls(documents, rotary=rotary, device=device, storage=storage, max_bytes=max_bytes)

    def __init__(self, documents, *, rotary=None, device=None, storage="auto", max_bytes=1 << 26):
        # Always derive visibility and row controls from the same
        # partition. Externally paired masks could leak between documents.
        check(isinstance(documents, Documents), "expected document lengths")
        if rotary is not None:
            check(isinstance(rotary, RotaryTable), "expected a RotaryTable")
            if device is None:
                device = rotary.device
        device = torch.device("cpu" if device is None else device)
        check(device.type in ("aigpu", "cpu"), "invalid attention batch device")
        visibility = documents.visibility(device=device, storage=storage, max_bytes=max_bytes)
        enabled = documents.enabled(device=device)
        positions = None
        if rotary is not None:
            positions = rotary(documents.position_ids(device=device), enabled=enabled)
        object.__setattr__(self, "documents", documents)
        object.__setattr__(self, "enabled", enabled)
        object.__setattr__(self, "visibility", visibility)
        object.__setattr__(self, "positions", positions)

    @property
    def nbytes(self):
        table = self.positions.nbytes if self.positions is not None else 0
        return table + self.visibility.nbytes + self.enabled.nbytes

    def validate(self, input, transform, sinks):
        check(tuple(input.shape[:2]) == self.documents.shape,
              "attention batch does not match the activation")
        check(self.enabled.device == input.device, "attention batch is on another device")
        check(not self.documents.grouped or not sinks, "sinks require a single document per row")
        if self.positions is None:
            check(transform.rotation is None, "rotary configuration requires a position map")
        else:
            check(self.positions.rotation == transform.rotation,
                  "attention batch uses an incompatible rotary configuration")
        return self


class SelfAttention(Bound, nn.Module):
    """Fused input projection, normalized attention heads and native projection back.

    Input and output are [batch, time, width]. Packed document controls
    are optional. Disabled rows emit zero or the unchanged residual,
    independently of the output projection bias.
    """

    def __init__(self, session, width, transform, *, bias=False, output_bias=False,
                 gain=None, shift=None, rank=0, adapter_scale=None, freeze_base=False,
                 causal=True, window=None, sinks=0, partitions=0, dropout=0., cap=0.,
                 arithmetic="fma", device=None, dtype=None):
        super().__init__()
        self._bind(session)
        self.width = integer(width, "model width")
        check(isinstance(transform, Transform), "expected a projection transform")
        self.causal = boolean(causal, "causal")
        self.window = None if window is None else integer(window, "attention window")
        self.sinks = integer(sinks, "prefix sink count", 0)
        self.partitions = integer(partitions, "split accumulation", 0)
        self.dropout = scalar(dropout, "dropout probability", low=0.)
        check(self.dropout < 1., "dropout probability must be less than one")
        self.cap = scalar(cap, "attention score cap", low=0.)
        options = dict(rank=rank, adapter_scale=adapter_scale, freeze_base=freeze_base,
                       arithmetic=arithmetic, **factory_options(device, dtype))
        self.qkv = Projection(session, width, transform, bias=bias, gain=gain, shift=shift, **options)
        self.o_proj = Linear(session, transform.layout.attention_width, width,
                             bias=output_bias, **options)

    @property
    def spec(self):
        return self.qkv.spec

    def score_shape(self, batch, length):
        integer(batch, "batch")
        integer(length, "time")
        heads = self.spec.layout.heads
        if self.spec.order == "head_major":
            return batch, heads, length, length
        return batch, length, heads, length

    def sample_keep(self, batch, length, *, generator=None):
        if not (self.training and self.dropout):
            return None
        scores = self.score_shape(batch, length)
        draws = torch.rand(scores, device=self.o_proj.weight.device, dtype=torch.float32,
                           generator=generator)
        return draws >= self.dropout

    def attention(self, *, statistics=False):
        return Attention(order=self.spec.order, partitions=self.partitions,
                         left=self.window - 1 if self.window is not None else None,
                         right=0 if self.causal else None, sinks=self.sinks,
                         logsumexp=statistics, entropy=statistics)

    def project(self, input, batch=None, *, positions=None, packed_residual=None, beta=None):
        """Produce Q/K/V activations for inspection or a separate attention call."""
        dims(input, "self-attention input", minimum=3, maximum=3)
        enabled = None
        if batch is not None:
            check(isinstance(batch, AttentionBatch), "expected an AttentionBatch")
            check(positions is None, "batch already controls positions")
            batch.validate(input, self.spec, self.sinks)
            positions = batch.positions
            enabled = batch.enabled
        return self.qkv(input, positions=positions, enabled=enabled,
                        residual=packed_residual, beta=beta)

    def _forward(self, input, batch, *, statistics, positions=None, packed_residual=None, beta=None,
                 residual=None, keep=None, generator=None, bias=None, scale=None, slopes=None,
                 head_scales=None, mask=None, blocks=None):
        b, t, width = dims(input, "self-attention input", minimum=3, maximum=3)
        check(width == self.width, "wrong self-attention input width")
        if residual is not None:
            check(dims(residual, "output residual") == tuple(input.shape)
                  and residual.device == input.device, "incompatible output residual")
        dropout = self.dropout if self.training else 0.
        check(keep is None or generator is None, "provide a mask or generator")
        check(dropout or (keep is None and generator is None), "dropout is disabled")
        if batch is not None:
            check(mask is None and blocks is None, "batch already controls visibility")
        streams = self.project(input, batch, positions=positions, packed_residual=packed_residual,
                               beta=beta)
        if keep is None and dropout:
            keep = self.sample_keep(b, t, generator=generator)
        visibility = dict(mask=mask, blocks=blocks) if batch is None else batch.visibility.arguments()
        result = self.attention(statistics=statistics)(
            self.session, *streams, **visibility, bias=bias, scale=scale, cap=self.cap,
            slopes=slopes, head_scales=head_scales, keep=keep,
            multiplier=1. / (1. - dropout) if dropout else None)
        joined = result.output
        if self.spec.order == "head_major":
            joined = joined.transpose(1, 2)
        projected = self.o_proj(joined.reshape(b, t, -1), residual=residual)
        if batch is not None:
            otherwise = residual.to(projected.dtype) if residual is not None else 0.
            projected = torch.where(batch.enabled.unsqueeze(-1), projected, otherwise)
        if statistics:
            return Context(projected, result.logsumexp, result.entropy)
        return projected

    def forward(self, input, batch=None, **controls):
        return self._forward(input, batch, statistics=False, **controls)

    def with_statistics(self, input, batch=None, **controls):
        """Additionally return differentiable log-normalizers and entropy."""
        return self._forward(input, batch, statistics=True, **controls)
