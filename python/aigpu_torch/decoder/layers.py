# SPDX-License-Identifier: Apache-2.0
"""Pre-normalized decoder blocks with regular, latent and routed projections."""

from __future__ import annotations

from dataclasses import dataclass

import torch
from torch import nn

from aigpu_serve.moe.shape import Network

from ..feedforward import fused_gated
from ..kernels.attention import Attention
from ..kernels.execution import check, dims, integer
from ..kernels.experts import Dispatch
from ..nn import GatedMLP, Linear, Mixture, Normalization
from ..nn.base import Bound
from ..qkv import AttentionBatch, HeadTransform, Layout, SelfAttention, Transform


def _activation(config):
    names = {"swish": "silu", "gelu_new": "gelu_tanh", "gelu_pytorch_tanh": "gelu_tanh"}
    return names.get(config.activation, config.activation)


def _norm(session, width, config, options):
    return Normalization(session, width, rms=True, epsilon=config.epsilon, **options)


@dataclass(frozen=True, slots=True, eq=False)
class RouterReport:
    """Discrete decisions and differentiable auxiliary losses on active tokens."""

    layer: int
    dispatch: Dispatch
    balance: torch.Tensor
    z_loss: torch.Tensor

    @classmethod
    def calculate(cls, layer, dispatch, logits, enabled, policy):
        # The dispatch is fixed for this derivative. Probabilities refer
        # to all experts before group restriction and top-k selection.
        scores = logits.float().masked_fill(~enabled.unsqueeze(-1), 0.)
        if policy.scoring == "sigmoid":
            # Normalizing in the log domain keeps a valid distribution
            # when all sigmoid probabilities underflow in FP32.
            probability = nn.functional.logsigmoid(scores).softmax(-1)
        else:
            probability = scores.softmax(-1)
        mask = enabled.float()
        count = mask.sum().clamp_min(1.)
        means = (probability * mask.unsqueeze(-1)).reshape(-1, policy.experts).sum(0) / count
        assignments = dispatch.counts.to(device=logits.device, dtype=torch.float32)
        frequencies = assignments / assignments.sum().clamp_min(1.)
        balance = (means * frequencies).sum() * policy.experts
        # An uncentered logsumexp backward can lose the normalization
        # when even FP64 cannot retain log(experts) beside the maximum.
        center = scores.detach().amax(-1, keepdim=True).double()
        partition = torch.logsumexp(scores.double() - center, -1) + center.squeeze(-1)
        z = (partition.square() * mask).sum() / count
        return cls(layer, dispatch, balance, z)


class RoutedFeedForward(Bound, nn.Module):
    """Grouped sparse experts and an optional dense shared expert branch."""

    def __init__(self, session, config, index, *, fusion=None, **options):
        super().__init__()
        self._bind(session)
        self.index = index
        self.fusion = fusion
        network = Network.for_model(config, index)
        self.routed = Mixture(session, network.inputs, network.intermediate, network.gate,
                              bias=network.biases, activation=network.activation, **options)
        shared = config.mixture.shared_width
        self.shared = None
        self.shared_gate = None
        if shared:
            self.shared = GatedMLP(session, config.hidden, shared, bias=config.mlp_bias,
                                   activation=network.activation, **options)
            if config.mixture.shared_gate:
                self.shared_gate = Linear(session, config.hidden, 1, bias=False, **options)

    def forward(self, input, enabled, *, report=False):
        logits = self.routed.router(input)
        if report:
            selection = self.routed.route(input, enabled=enabled, logits=logits)
            result = selection.output
            routing = RouterReport.calculate(self.index, selection.dispatch, logits, enabled,
                                             self.routed.policy)
        else:
            result = self.routed(input, enabled=enabled, logits=logits)
            routing = None
        if self.shared is not None:
            if self.fusion is None:
                shared = self.shared(input)
            else:
                shared = fused_gated(self.shared, input, enabled=enabled, **self.fusion)
            if self.shared_gate is not None:
                shared = shared * self.shared_gate(input).sigmoid()
            result = result + shared
        return result, routing


@dataclass(frozen=True, slots=True, eq=False)
class Latents:
    query: torch.Tensor
    compressed: torch.Tensor
    positional: torch.Tensor


class LatentAttention(Bound, nn.Module):
    """Expanded multi-head latent attention with gradients to both low-rank projections.

    Expand the normalized KV bottleneck only for this invocation. Broadcast
    the shared positional key before rotation so gradients from all query
    heads reduce into the same projection.
    """

    def __init__(self, session, config, index, rotation, *, partitions=0, **options):
        super().__init__()
        self._bind(session)
        spec = config.latent
        check(spec is not None and config.heads == config.kv_heads, "invalid latent head layout")
        self.latent = spec
        self.width = config.hidden
        self.heads = config.heads
        self.layout = Layout(config.heads, config.heads, spec.key_width, spec.value_width)
        check(rotation.first_feature == spec.content_width, "incorrect rotary offset in latent head")
        self.transform = HeadTransform(session, Transform(self.layout, rotation=rotation), **options)
        window = config.windows[index]
        self.attention = Attention(left=None if window is None else window - 1, right=0,
                                   partitions=partitions)
        self.scale = config.policy(index).scale
        self.cap = config.attention_cap or 0.
        projected = self.heads * spec.key_width
        if spec.query_rank is None:
            self.q_proj = Linear(session, self.width, projected, bias=False, **options)
        else:
            self.q_a_proj = Linear(session, self.width, spec.query_rank, bias=config.qkv_bias, **options)
            self.q_a_layernorm = _norm(session, spec.query_rank, config, options)
            self.q_b_proj = Linear(session, spec.query_rank, projected, bias=False, **options)
        self.kv_a_proj_with_mqa = Linear(session, self.width, spec.kv_rank + spec.rotary_width,
                                         bias=config.qkv_bias, **options)
        self.kv_a_layernorm = _norm(session, spec.kv_rank, config, options)
        self.kv_b_proj = Linear(session, spec.kv_rank, self.heads * (spec.content_width + spec.value_width),
                                bias=False, **options)
        self.o_proj = Linear(session, self.layout.attention_width, self.width,
                             bias=config.output_bias, **options)

    def compress(self, input):
        b, t, width = dims(input, "latent input", minimum=3, maximum=3)
        check(width == self.width, "latent input width mismatch")
        if self.latent.query_rank is None:
            query = self.q_proj(input)
        else:
            low = self.q_a_layernorm(self.q_a_proj(input))
            query = self.q_b_proj(low)
        kv = self.kv_a_proj_with_mqa(input)
        latent, positional = kv.split((self.latent.kv_rank, self.latent.rotary_width), dim=-1)
        return Latents(query.view(b, t, self.heads, self.latent.key_width),
                       self.kv_a_layernorm(latent), positional.unsqueeze(2))

    def expand(self, latents):
        b, t, rank = dims(latents.compressed, "latent bottleneck", minimum=3, maximum=3)
        check(rank == self.latent.kv_rank, "latent KV rank mismatch")
        kv = self.kv_b_proj(latents.compressed).reshape(b, t, self.heads, -1)
        content, value = kv.split((self.latent.content_width, self.latent.value_width), dim=-1)
        key = torch.cat((content, latents.positional.expand(-1, -1, self.heads, -1)), dim=-1)
        return self.layout.pack(latents.query.flatten(2), key.flatten(2), value.flatten(2))

    def forward(self, input, batch, *, residual=None):
        batch.validate(input, self.transform.spec, 0)
        packed = self.expand(self.compress(input))
        operands = self.transform(packed, enabled=batch.enabled, positions=batch.positions)
        result = self.attention(self.session, *operands, scale=self.scale, cap=self.cap,
                                **batch.visibility.arguments())
        combined = result.output.transpose(1, 2).flatten(2)
        projected = self.o_proj(combined, residual=residual)
        return torch.where(batch.enabled.unsqueeze(-1), projected, residual if residual is not None else 0.)


class Layer(Bound, nn.Module):
    """One decoder layer. The same document mask applies to attention and routing."""

    def __init__(self, session, config, index, rotation, *, grouped=False, partitions=0,
                 fused_mlp=False, recompute_mlp=False, mlp_partition=None, **options):
        super().__init__()
        self._bind(session)
        self.index = integer(index, "decoder layer", 0, config.layers - 1)
        self.input_layernorm = _norm(session, config.hidden, config, options)
        self.post_attention_layernorm = _norm(session, config.hidden, config, options)
        self.scale = config.policy(index).scale
        if config.latent is None:
            layout = Layout(config.heads, config.kv_heads, config.key_width, config.value_width, grouped)
            self.self_attn = SelfAttention(
                session, config.hidden, Transform(layout, rotation=rotation),
                bias=config.qkv_bias, output_bias=config.output_bias, window=config.windows[index],
                cap=config.attention_cap or 0., partitions=partitions, **options)
        else:
            self.self_attn = LatentAttention(session, config, index, rotation,
                                             partitions=partitions, **options)
        self.fusion = dict(checkpoint=recompute_mlp, partition=mlp_partition) if fused_mlp else None
        if config.uses_experts(index):
            self.mlp = RoutedFeedForward(session, config, index, fusion=self.fusion, **options)
        else:
            self.mlp = GatedMLP(session, config.hidden, config.intermediate,
                                activation=_activation(config), bias=config.mlp_bias, **options)

    def forward(self, input, batch, *, report=False):
        check(isinstance(batch, AttentionBatch), "expected decoder attention controls")
        normalized = self.input_layernorm(input)
        if isinstance(self.self_attn, LatentAttention):
            attended = self.self_attn(normalized, batch, residual=input)
        else:
            attended = self.self_attn(normalized, batch, residual=input, scale=self.scale)
        if self.fusion is not None and isinstance(self.mlp, GatedMLP):
            output = fused_gated(self.mlp, attended, norm=self.post_attention_layernorm,
                                 residual=attended, enabled=batch.enabled, **self.fusion)
            return output, None
        normalized = self.post_attention_layernorm(attended)
        if isinstance(self.mlp, RoutedFeedForward):
            branch, decisions = self.mlp(normalized, batch.enabled, report=report)
            output = attended + branch
        else:
            output = self.mlp(normalized, residual=attended)
            decisions = None
        output = torch.where(batch.enabled.unsqueeze(-1), output, 0.)
        return output, decisions
