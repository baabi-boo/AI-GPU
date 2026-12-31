# SPDX-License-Identifier: Apache-2.0
"""Serialize only the decoder settings understood by the local model runner."""

from __future__ import annotations

import math

from aigpu_serve.config import ModelConfig

from ..kernels.execution import check


def _experts(config):
    m = config.mixture
    if m is None:
        return {}
    fields = dict(moe_intermediate_size=m.width, num_experts_per_tok=m.selected,
                  norm_topk_prob=m.normalize, scoring_func=m.scoring,
                  topk_method=m.method, n_group=m.groups, topk_group=m.selected_groups,
                  routed_scaling_factor=m.scale)
    if m.shared_gate:
        # Sparse period one with explicit exclusions is canonical even
        # when the original checkpoint combined a period and exclusions.
        fields.update(num_experts=m.experts, shared_expert_intermediate_size=m.shared_width,
                      decoder_sparse_step=1, mlp_only_layers=[i for i, use in enumerate(m.layers) if not use])
    else:
        active = [i for i, use in enumerate(m.layers) if use]
        if len(active) > 1:
            period = active[1] - active[0]
        elif active:
            # A singleton can be at index zero or at an arbitrary multiple
            # of a period. Using that index gives the widest legal stride.
            period = active[0] or config.layers
        else:
            period = 1
        fields.update(n_routed_experts=m.experts, n_shared_experts=m.shared_width // m.width,
                      first_k_dense_replace=active[0] if active else config.layers, moe_layer_freq=period)
    return fields


def _rotary(config):
    r = config.rotary
    fields = dict(rope_type=r.kind, factor=r.factor, original_max_position_embeddings=r.original,
                  low_freq_factor=r.low_freq, high_freq_factor=r.high_freq, beta_fast=r.beta_fast,
                  beta_slow=r.beta_slow, mscale=r.mscale, mscale_all_dim=r.mscale_all_dim)
    if r.attention_factor is not None:
        fields["attention_factor"] = r.attention_factor
    return dict(rope_theta=r.base, rope_interleave=r.interleaved, rope_scaling=fields)


def _heads(config):
    latent = config.latent
    if latent is None:
        partial = config.rotary.width / config.key_width
        if int(config.key_width * partial) < config.rotary.width:
            partial = math.nextafter(partial, math.inf)
        return dict(head_dim=config.key_width, partial_rotary_factor=partial)
    return dict(q_lora_rank=latent.query_rank, kv_lora_rank=latent.kv_rank,
                qk_nope_head_dim=latent.content_width, qk_rope_head_dim=latent.rotary_width,
                v_head_dim=latent.value_width)


def checkpoint_config(config):
    """Reconstruct a data-only config.json without tokenizer or custom-code directives."""
    check(isinstance(config, ModelConfig), "expected a decoder model configuration")
    data = dict(model_type=config.family, num_hidden_layers=config.layers, vocab_size=config.vocab,
                hidden_size=config.hidden, num_attention_heads=config.heads,
                num_key_value_heads=config.kv_heads, max_position_embeddings=config.context,
                intermediate_size=config.intermediate, rms_norm_eps=config.epsilon,
                hidden_act=config.activation, tie_word_embeddings=config.tied,
                attention_bias=config.qkv_bias, mlp_bias=config.mlp_bias,
                final_logit_softcapping=config.logit_cap, attn_logit_softcapping=config.attention_cap,
                bos_token_id=config.bos, eos_token_id=list(config.eos), pad_token_id=config.pad,
                **_heads(config), **_rotary(config), **_experts(config))
    if any(window is not None for window in config.windows):
        data["sliding_window"] = next(w for w in config.windows if w is not None)
        data["use_sliding_window"] = True
        data["layer_types"] = ["full_attention" if w is None else "sliding_attention"
                               for w in config.windows]
    check(ModelConfig.from_dict(data) == config, "decoder configuration does not round trip")
    return data
