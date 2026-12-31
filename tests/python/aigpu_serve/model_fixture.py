# SPDX-License-Identifier: Apache-2.0
"""Local micro-checkpoints and untiled decoder oracle."""

import json

import numpy as np

from aigpu_sdk.checkpoint import save_weights
from aigpu_sdk.safetensors_io import TensorData, encode_tensor_bytes
from aigpu_serve.config import ModelConfig
from aigpu_serve.inventory import Inventory


def base(family="llama", **overrides):
    result = dict(model_type=family, num_hidden_layers=2, num_attention_heads=3,
                  num_key_value_heads=1, hidden_size=12, intermediate_size=16,
                  vocab_size=23, max_position_embeddings=32, rms_norm_eps=1e-5,
                  eos_token_id=2, bos_token_id=1, pad_token_id=0, hidden_act="silu")
    if family.startswith("deepseek"):
        result.update(n_routed_experts=4, n_shared_experts=1, num_experts_per_tok=2,
                      moe_intermediate_size=8, first_k_dense_replace=1, n_group=2, topk_group=1)
    if family in ("deepseek_v2", "deepseek_v3"):
        result.update(num_key_value_heads=3, qk_nope_head_dim=3, qk_rope_head_dim=4,
                      v_head_dim=2, kv_lora_rank=6, q_lora_rank=5)
    if family == "qwen2_moe":
        result.update(num_experts=4, num_experts_per_tok=2, moe_intermediate_size=7,
                      shared_expert_intermediate_size=11, decoder_sparse_step=2)
    result.update(overrides)
    return result


def arrays(config, seed=100):
    rng = np.random.default_rng(seed)
    values = {}
    for spec in Inventory(config):
        if spec.alias:
            continue
        offset = 1 if spec.kind == "norm" else 0
        values[spec.name] = rng.normal(offset, .15, spec.shape).astype(np.float32)
    return values


def export(path, data, *, precision="F32", seed=100, max_shard_bytes=1550):
    config = ModelConfig.from_dict(data)
    values = arrays(config, seed)
    params = {}
    for name, value in values.items():
        raw = encode_tensor_bytes(precision, value.ravel().tolist())
        params[name] = TensorData(precision, value.shape, raw)
    receipt = save_weights(path, params, max_shard_bytes=max_shard_bytes)
    (path / "config.json").write_text(json.dumps(data))
    return receipt, values


def untiled(weights, ids, heads, epsilon):
    """Independent dense float64 GQA, causal triangular masks and SiLU."""
    table = {k: np.asarray(v, np.float64) for k, v in weights.items()}
    hidden = table["model.embed_tokens.weight"][list(ids)]
    n, channels = hidden.shape
    width = channels // heads

    def normalize(x, name):
        value = np.mean(np.square(x), axis=-1, keepdims=True)
        return x / np.sqrt(value + epsilon) * table[name + ".weight"]

    def linear(x, name):
        return x @ table[name + ".weight"].T + table.get(name + ".bias", 0.)

    def rotate(x):
        t = np.arange(n)[:, None, None]
        phase = t * 10000. ** (-np.arange(0, width, 2)[None, None, :] / width)
        q = x[..., :width//2] + 1j * x[..., width//2:]
        z = q * np.exp(1j * phase)
        return np.concatenate([z.real, z.imag], axis=2)

    layer = 0
    while f"model.layers.{layer}.input_layernorm.weight" in table:
        name = f"model.layers.{layer}."
        x = normalize(hidden, name + "input_layernorm")
        q, k, v = [linear(x, f"{name}self_attn.{proj}_proj").reshape(n, -1, width)
                   for proj in ("q", "k", "v")]
        q, k = rotate(q), rotate(k)
        repeat = heads // k.shape[1]
        scores = np.einsum("ihd,jhd->hij", q, np.repeat(k, repeat, axis=1)) / np.sqrt(width)
        future = np.triu(np.ones((n, n), dtype=bool), k=1)
        scores[:, future] = -np.inf
        scores -= scores.max(axis=-1, keepdims=True)
        probs = np.exp(scores)
        probs /= probs.sum(axis=-1, keepdims=True)
        attended = np.einsum("hij,jhd->ihd", probs, np.repeat(v, repeat, axis=1))
        hidden += linear(attended.reshape(n, channels), name + "self_attn.o_proj")
        y = normalize(hidden, name + "post_attention_layernorm")
        g = linear(y, name + "mlp.gate_proj")
        b = linear(y, name + "mlp.up_proj")
        hidden += linear(g * b / (1 + np.exp(-g)), name + "mlp.down_proj")
        layer += 1
    result = normalize(hidden, "model.norm")
    return result @ table.get("lm_head.weight", table["model.embed_tokens.weight"]).T
