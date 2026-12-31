# SPDX-License-Identifier: Apache-2.0
"""Host decoder kernels shared by dense and sparse inference."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Protocol

import numpy as np

from .attention import attend_batch
from .errors import (InvalidModel, NumericalError, array, check, integer)
from .latent import Projection
from .routing import GroupedExperts, sigmoid


def finite(result, name):
    check(np.isfinite(result).all(), f"nonfinite {name}", NumericalError)
    return result


def rms_norm(x, weight, epsilon):
    """FP64 sum of squares avoids overflowing on finite BF16/FP32 input."""
    array(x, (len(x), len(weight)), "RMS input", exact_dtype=np.float32)
    array(weight, (x.shape[1],), "RMS weights", exact_dtype=np.float32)
    square = np.einsum("td,td->t", x, x, dtype=np.float64)
    inv = 1 / np.sqrt(square / x.shape[1] + epsilon)
    with np.errstate(over="ignore", invalid="ignore"):
        result = ((x * inv[:, None]) * weight).astype(np.float32)
    return finite(result, "RMS output")


def activation(x, name):
    if name in ("silu", "swish"):
        return x * sigmoid(x)
    if name == "relu":
        return np.maximum(x, np.float32(0))
    if name in ("gelu_new", "gelu_pytorch_tanh"):
        with np.errstate(over="ignore"):
            argument = math.sqrt(2 / math.pi) * (x + .044715 * x * x * x)
            return (.5 * x) * (1 + np.tanh(argument))
    if name == "gelu":
        normalized = x.astype(np.float64) * math.sqrt(.5)
        erf = np.fromiter((math.erf(z) for z in normalized.flat), dtype=np.float64,
                          count=x.size).reshape(x.shape)
        return (.5 * x * (1 + erf)).astype(np.float32)
    raise InvalidModel(f"unsupported activation {name}")


def residual(x, branch):
    array(branch, x.shape, "residual branch", exact_dtype=np.float32)
    with np.errstate(over="ignore"):
        return finite(np.add(x, branch), "residual sum")


def gated_mlp(weights, prefix, hidden, name):
    gate = weights.linear(prefix + ".gate_proj", hidden)
    up = weights.linear(prefix + ".up_proj", hidden)
    with np.errstate(over="ignore", invalid="ignore"):
        gate = activation(gate, name)
        gate *= up
    finite(gate, "gated activations")
    return weights.linear(prefix + ".down_proj", gate)


class FeedForward:
    def __init__(self, weights, layer, *, expert_chunk, score_limit):
        self.weights = weights
        self.config = weights.config
        self.root = f"model.layers.{layer}.mlp"
        self.grouped = None
        if self.config.uses_experts(layer):
            self.grouped = GroupedExperts(self.config.mixture, chunk=expert_chunk, score_limit=score_limit)

    def _dense(self, name, hidden):
        return gated_mlp(self.weights, name, hidden, self.config.activation)

    def _expert(self, index, hidden):
        return self._dense(f"{self.root}.experts.{index}", hidden)

    def _indexed_expert(self, dispatch, hidden):
        weights = self.weights.for_rows(dispatch.rows)
        if weights is self.weights:
            return self._expert(dispatch.expert, hidden)
        name = f"{self.root}.experts.{dispatch.expert}"
        return gated_mlp(weights, name, hidden, self.config.activation)

    def __call__(self, hidden):
        if self.grouped is None:
            return self._dense(self.root, hidden), None
        mixture = self.config.mixture
        logits = self.weights.linear(self.root + ".gate", hidden)
        correction = None
        if mixture.correction:
            correction = self.weights.get(self.root + ".gate.e_score_correction_bias")
        result, stats = self.grouped.execute_indexed(hidden, logits, self._indexed_expert,
                                                     correction=correction)
        if mixture.shared_width:
            name = "shared_expert" if mixture.shared_gate else "shared_experts"
            value = self._dense(f"{self.root}.{name}", hidden)
            if mixture.shared_gate:
                gate = self.weights.linear(f"{self.root}.shared_expert_gate", hidden)
                value *= sigmoid(gate)
            result = residual(result, value)
        return result, stats


@dataclass(frozen=True, slots=True)
class AttentionShape:
    tokens: int
    query_heads: int
    kv_heads: int
    key: int
    value: int

    def validate(self, q, k, v):
        array(q, (self.tokens, self.query_heads, self.key), "queries", exact_dtype=np.float32)
        array(k, (self.tokens, self.kv_heads, self.key), "keys", exact_dtype=np.float32)
        array(v, (self.tokens, self.kv_heads, self.value), "values", exact_dtype=np.float32)


class AttentionBackend(Protocol):
    def apply(self, query, batch, layer, policy) -> tuple[np.ndarray, dict]:
        ...


class Paged:
    """Host reference backend. Alternate backends own their execution resources."""

    def __init__(self, *, query_tile=32, split=1, score_limit=1 << 22, output_bytes=1 << 28):
        self.query_tile = integer(query_tile, "query tile", 1, 4096)
        self.split = integer(split, "attention splits", 1, 256)
        self.score_limit = integer(score_limit, "attention score budget", 1)
        self.output_bytes = integer(output_bytes, "attention result budget", 1)

    def apply(self, query, batch, layer, policy):
        return attend_batch(query, batch.kv, layer, policy=policy, query_tile=self.query_tile,
                            split=self.split, score_limit=self.score_limit, output_limit=self.output_bytes)


class SelfAttention:
    def __init__(self, weights, layer, rotary, backend, *, latent_cache=False):
        self.config = weights.config
        self.weights = weights
        self.index = layer
        self.root = f"model.layers.{layer}.self_attn"
        self.rotary = rotary
        self.policy = self.config.policy(layer)
        self.backend = backend
        self.projection = Projection(weights, layer) if latent_cache else None

    def _project(self, name, x):
        return self.weights.linear(f"{self.root}.{name}", x)

    def _norm(self, name, x):
        multiplier = self.weights.get(f"{self.root}.{name}.weight")
        return rms_norm(x, multiplier, self.config.epsilon)

    def _regular(self, hidden, positions):
        c = self.config
        n = len(hidden)
        q = self._project("q_proj", hidden).reshape(n, c.heads, c.key_width)
        k = self._project("k_proj", hidden).reshape(n, c.kv_heads, c.key_width)
        v = self._project("v_proj", hidden).reshape(n, c.kv_heads, c.value_width)
        q, k = self.rotary.pair(q, k, positions)
        return q, k, v

    def compressed(self, hidden, positions):
        """Rotate the shared position component before writing the latent page."""
        c = self.config
        spec = c.latent
        n = len(hidden)
        if spec.query_rank is None:
            q = self._project("q_proj", hidden)
        else:
            low = self._norm("q_a_layernorm", self._project("q_a_proj", hidden))
            q = self._project("q_b_proj", low)
        q = q.reshape(n, c.heads, spec.key_width)
        kv = self._project("kv_a_proj_with_mqa", hidden)
        low = self._norm("kv_a_layernorm", kv[:, :spec.kv_rank])
        positional = kv[:, spec.kv_rank:].reshape(n, 1, spec.rotary_width)
        q, positional = self.rotary.pair(q, positional, positions, query_offset=spec.content_width)
        return q, low[:, None, :], positional

    def _latent(self, hidden, positions):
        """Expand low-rank KV for a numerical MLA reference before paging."""
        q, low, positional = self.compressed(hidden, positions)
        c = self.config
        spec = c.latent
        n = len(hidden)
        low = low[:, 0, :]
        kv = self._project("kv_b_proj", low)
        kv = kv.reshape(n, c.heads, spec.content_width + spec.value_width)
        content = kv[:, :, :spec.content_width]
        values = kv[:, :, spec.content_width:]
        shape = n, c.heads, spec.rotary_width
        keys = np.concatenate((content, np.broadcast_to(positional, shape)), axis=-1)
        return q, keys, values

    def project(self, hidden, positions):
        c = self.config
        shape = AttentionShape(len(hidden), c.heads, c.kv_heads, c.key_width, c.value_width)
        if c.latent is None:
            q, k, v = self._regular(hidden, positions)
        else:
            q, k, v = self._latent(hidden, positions)
        shape.validate(q, k, v)
        return q, k, v

    def __call__(self, hidden, batch):
        if self.projection is not None:
            q, low, position = self.compressed(hidden, batch.positions)
            batch.kv.write_batch(self.index, low, position)
            context, costs = self.backend.apply_latent(q, batch, self.projection, self.policy)
        else:
            q, k, v = self.project(hidden, batch.positions)
            batch.kv.write_batch(self.index, k, v)
            context, costs = self.backend.apply(q, batch, self.index, self.policy)
        shape = len(hidden), self.config.heads, self.config.value_width
        array(context, shape, "attention context", exact_dtype=np.float32)
        folded = context.reshape(len(hidden), self.config.attention_width)
        return self._project("o_proj", folded), costs


@dataclass(frozen=True, slots=True)
class LayerStats:
    index: int
    tokens: int
    attention: dict
    experts: object | None


class DecoderLayer:
    def __init__(self, weights, index, rotary, backend, *, expert_chunk, score_limit, latent_cache=False):
        self.index = index
        self.root = f"model.layers.{index}"
        self.attention = SelfAttention(weights, index, rotary, backend, latent_cache=latent_cache)
        self.ffn = FeedForward(weights, index, expert_chunk=expert_chunk, score_limit=score_limit)
        self.weights = weights

    def _norm(self, hidden, name):
        scale = self.weights.get(f"{self.root}.{name}.weight")
        return rms_norm(hidden, scale, self.weights.config.epsilon)

    def __call__(self, hidden, batch):
        normalized = self._norm(hidden, "input_layernorm")
        projected, attention = self.attention(normalized, batch)
        hidden = residual(hidden, projected)
        normalized = self._norm(hidden, "post_attention_layernorm")
        transformed, experts = self.ffn(normalized)
        result = residual(hidden, transformed)
        return result, LayerStats(self.index, len(result), attention, experts)
