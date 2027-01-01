# SPDX-License-Identifier: Apache-2.0
"""Construct activation-aware GEMM fixtures directly from logical dense arrays."""

import numpy as np

from aigpu_serve import ModelConfig
from aigpu_serve.inventory import Inventory

from model_fixture import arrays, base
from packed_fixture import pack_codes, tensor


def pack(values):
    # Group the four even output channels before the four odd ones.
    blocks = values.reshape(len(values), -1, 4, 2)
    return pack_codes(blocks.swapaxes(-1, -2).reshape(values.shape), 4)


def awq_data(family="llama", *, group=8, seed=732, scale_type="F16", only=None, **kwargs):
    sizes = dict(hidden_size=16, num_attention_heads=2, intermediate_size=24, vocab_size=32)
    if family == "qwen2_moe":
        sizes.update(moe_intermediate_size=8, shared_expert_intermediate_size=16)
    if family.startswith("deepseek"):
        sizes.update(num_key_value_heads=2, qk_nope_head_dim=4, qk_rope_head_dim=4,
                     v_head_dim=4, kv_lora_rank=4, q_lora_rank=8)
    raw = base(family, **{**sizes, **kwargs})
    raw["quantization_config"] = dict(quant_method="awq", bits=4, group_size=group,
                                      zero_point=True, version="gemm", backend="autoawq")
    config = ModelConfig.from_dict(raw)
    dense = arrays(config, seed)
    packed = {}
    rng = np.random.default_rng(seed ^ 0xAA)
    for spec in Inventory(config):
        if spec.alias:
            continue
        name = spec.name
        if (not spec.quantizable or spec.shape[0] % 8 or
                (group > 0 and spec.shape[1] % group) or (only and name not in only)):
            packed[name] = tensor(dense[name])
            continue
        n, k = spec.shape
        width = group if group > 0 else k
        groups = k // width
        prefix = name.removesuffix("weight")
        codes = rng.integers(16, size=(k, n), dtype=np.int32)
        zeros = rng.integers(16, size=(groups, n), dtype=np.int32)
        scales = rng.integers(1, 8, size=(groups, n)).astype(np.float32) / 256
        packed[prefix + "qweight"] = tensor(pack(codes))
        packed[prefix + "qzeros"] = tensor(pack(zeros))
        packed[prefix + "scales"] = tensor(scales, scale_type)
        value = codes.reshape(groups, width, n) - zeros[:, None]
        dense[name] = (value * scales[:, None]).reshape(k, n).T.astype(np.float32)
    return raw, packed, dense
