# SPDX-License-Identifier: Apache-2.0
"""Small local checkpoint fixtures and a Python integer packing oracle."""

from __future__ import annotations

import json
import numpy as np

from aigpu_sdk.checkpoint import save_weights
from aigpu_sdk.safetensors_io import TensorData, encode_tensor_bytes
from aigpu_serve import ModelConfig
from aigpu_serve.inventory import Inventory

from model_fixture import arrays, base


def tensor(value, label=None):
    dtype = label or {"int32": "I32", "float32": "F32", "float16": "F16"}[str(value.dtype)]
    return TensorData(dtype, value.shape, encode_tensor_bytes(dtype, value.ravel().tolist()))


def pack_codes(codes, bits):
    nwords = (codes.shape[1] * bits + 31) // 32
    chunks = []
    for row in codes:
        value = sum(int(x) << (i * bits) for i, x in enumerate(row))
        chunks.append(value.to_bytes(nwords * 4, "little"))
    return np.frombuffer(b"".join(chunks), dtype="<i4").reshape(len(codes), nwords).copy()


def write(path, data, payload, *, shard=2048):
    save_weights(path, payload, max_shard_bytes=shard)
    (path / "config.json").write_text(json.dumps(data), encoding="utf-8")


def data_for(family="llama", *, bits=3, group=5, legacy=False, index=True, seed=172,
             scale_type="F32", head=True, only=None, **kwargs):
    raw = base(family, **kwargs)
    raw["quantization_config"] = dict(quant_method="gptq", bits=bits, group_size=group, desc_act=index,
                                      checkpoint_format="gptq" if legacy else "gptq_v2")
    config = ModelConfig.from_dict(raw)
    dense = arrays(config, seed)
    payload = {}
    rng = np.random.default_rng(seed)
    for spec in Inventory(config):
        if spec.alias:
            continue
        key = spec.name
        if not spec.quantizable or (spec.kind == "head" and not head) or (only and key not in only):
            payload[key] = tensor(dense[key])
            continue
        prefix = key.removesuffix("weight")
        n, k = spec.shape
        width = group if group > 0 else k
        groups = (k + width - 1) // width
        indices = np.arange(k, dtype=np.int32) // width
        if index:
            rng.shuffle(indices)
            payload[prefix + "g_idx"] = tensor(indices)
        weights = rng.integers(0, 1 << bits, size=(n, k))
        zeros = rng.integers(int(legacy), 1 << bits, size=(groups, n))
        scale = rng.integers(1, 10, size=(groups, n)).astype(np.float32) / (1 << (bits + 4))
        payload[prefix + "qweight"] = tensor(pack_codes(weights, bits).T)
        payload[prefix + "qzeros"] = tensor(pack_codes(zeros - int(legacy), bits))
        payload[prefix + "scales"] = tensor(scale, scale_type)
        dense[key] = ((weights - zeros[indices].T) * scale[indices].T).astype(np.float32)
    return raw, payload, dense
