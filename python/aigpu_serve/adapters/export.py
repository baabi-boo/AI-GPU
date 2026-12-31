# SPDX-License-Identifier: Apache-2.0
"""Publish a local FP32 PEFT checkpoint after reloading every staged tensor."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

import numpy as np

from aigpu_sdk.checkpoint import save_weights
from aigpu_sdk.safetensors_io import TensorData
from aigpu_sdk.weights import WeightLimits

from ..errors import InvalidModel, check, integer
from ..inventory import EMBEDDINGS
from .factors import Adapter, AdapterLimits
from .peft import _Target, load_peft


def _document(adapter):
    common = next(iter(adapter.factors.values()))
    ranks = {}
    alphas = {}
    for name, pair in sorted(adapter.factors.items()):
        check(common.rank_stabilized == pair.rank_stabilized,
              "PEFT cannot mix rank stabilization modes in one file", InvalidModel)
        if pair.rank != common.rank:
            ranks[name] = pair.rank
        if pair.alpha != common.alpha:
            alphas[name] = pair.alpha
    return {
        "base_model_name_or_path": adapter.base_model or "",
        "inference_mode": True,
        "peft_type": "LORA",
        "task_type": "CAUSAL_LM",
        "bias": "none",
        "r": common.rank,
        "lora_alpha": common.alpha,
        "target_modules": sorted(adapter.factors),
        "rank_pattern": ranks,
        "alpha_pattern": alphas,
        "use_rslora": common.rank_stabilized,
        "lora_dropout": 0.,
    }


def _tensors(adapter):
    params = {}
    for name, pair in adapter.factors.items():
        module = _Target(name, pair.shape, pair.rank, pair.alpha, name + ".weight" == EMBEDDINGS)
        values = (pair.b.T, pair.a.T) if module.embedding else (pair.a, pair.b)
        for (key, shape), value in zip(module.layout(), values, strict=True):
            data = np.ascontiguousarray(value, dtype="<f4")
            params[key] = TensorData("F32", shape, memoryview(data).cast("B"))
    return params


def save_peft(directory, adapter, *, limits=AdapterLimits(), shard_bytes=None):
    """Write a new adapter directory, never updating existing weights in place.

    The single-file layout is compatible with standard PEFT. An optional
    smaller shard budget uses the SDK's indexed layout for local loading.
    The caller owns the parent directory and serializes publications to it.
    """
    check(isinstance(adapter, Adapter), "expected an adapter")
    check(isinstance(limits, AdapterLimits), "expected adapter limits")
    adapter.verify(adapter.config, limits=limits)
    if shard_bytes is None:
        shard_bytes = limits.max_bytes
    shard_bytes = integer(shard_bytes, "shard bytes", 1)
    target = Path(directory).absolute()
    check(target.parent.resolve(strict=True) == target.parent, "ambiguous adapter directory")
    if os.path.lexists(target):
        raise FileExistsError(target)
    config = _document(adapter)
    bounds = WeightLimits(max_read=limits.read_bytes, max_payload=limits.max_bytes,
                          max_tensors=limits.max_modules * 2)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp) / "weights"
        receipt = save_weights(stage, _tensors(adapter), max_shard_bytes=shard_bytes,
                               limits=bounds, metadata={"format": "pt"})
        if len(receipt.shards) == 1:
            name = "model.safetensors"
        else:
            name = "model.safetensors.index.json"
        (stage / name).rename(stage / ("adapter_" + name))
        with (stage / "adapter_config.json").open("x", encoding="utf-8") as output:
            json.dump(config, output, allow_nan=False, indent=2, sort_keys=True)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        result = load_peft(stage, adapter.config, base_model=adapter.base_model, limits=limits)
        check(adapter.fingerprint == result.fingerprint, "adapter round-trip mismatch", InvalidModel)
        if os.path.lexists(target):
            raise FileExistsError(target)
        stage.rename(target)
    return target
