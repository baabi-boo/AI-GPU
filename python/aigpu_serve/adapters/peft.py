# SPDX-License-Identifier: Apache-2.0
"""Load inference-time LoRA checkpoints without importing model or adapter code."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

import numpy as np

from aigpu_sdk.safetensors_io import SafetensorsError
from aigpu_sdk.weights import WeightLimits, open_weights

from ..config import ModelConfig, read_object
from ..errors import (InvalidModel, InvalidRequest, ResourceLimit, boolean, check,
                      identifier, integer, number)
from ..inventory import EMBEDDINGS, FLOAT_TYPES, Inventory
from .factors import Adapter, AdapterLimits, Factors


_PREFIX = "base_model.model."
# PEFT writes both inference settings and training-time provenance. Reject
# unknown extensions so a future variant cannot silently run as ordinary LoRA.
_TRAINING = frozenset((
    "auto_mapping", "corda_config", "eva_config", "inference_mode", "init_lora_weights",
    "loftq_config", "lora_dropout", "megatron_core", "peft_version", "qalora_group_size",
    "revision",
))
_DISABLED = frozenset((
    "alora_invocation_tokens", "arrow_config", "ensure_weight_tying", "fan_in_fan_out",
    "layer_replication", "lora_bias", "megatron_config", "modules_to_save",
    "target_parameters", "trainable_token_indices", "use_dora", "use_qalora",
))
_SUPPORTED = frozenset((
    "alpha_pattern", "base_model_name_or_path", "bias", "exclude_modules", "layers_pattern",
    "layers_to_transform", "lora_alpha", "peft_type", "r", "rank_pattern", "target_modules",
    "task_type", "use_rslora",
))


def _rank(value):
    return integer(value, "adapter rank", 1, 1 << 16)


def _alpha(value):
    return number(value, "adapter alpha", 0., 1e12)


def _name(value):
    check(isinstance(value, str) and len(value) <= 256 and
          re.fullmatch(r"\w+(?:\.\w+)*", value, re.ASCII),
          "expected literal PEFT module suffix", InvalidModel)
    return value


def _names(value, name):
    check(isinstance(value, list) and value, f"{name} must be a nonempty list", InvalidModel)
    names = {_name(s) for s in value}
    check(len(names) == len(value), f"duplicate {name} entry", InvalidModel)
    return names


def _suffixes(name):
    parts = name.split(".")
    return {".".join(parts[i:]) for i in range(len(parts))}


def _options(data):
    unknown = data.keys() - _SUPPORTED - _TRAINING - _DISABLED
    check(not unknown, f"unsupported PEFT option {min(unknown, default='')!r}", InvalidModel)
    for key in _DISABLED:
        value = data.get(key)
        check(value is None or value is False or value == [],
              f"unsupported PEFT option {key}", InvalidModel)
    check(data.get("peft_type") == "LORA", "expected a LoRA adapter", InvalidModel)
    check(data.get("task_type") in (None, "CAUSAL_LM"), "expected causal LM adapter", InvalidModel)
    check(data.get("bias", "none") == "none", "unsupported adapter bias", InvalidModel)
    if "lora_dropout" in data:
        number(data["lora_dropout"], "LoRA dropout", 0., 1.)
    name = data.get("base_model_name_or_path")
    if name in (None, ""):
        return None
    return identifier(name, "base model", 2048)


def _layers(config, data):
    layer_ids = data.get("layers_to_transform")
    pattern = data.get("layers_pattern")
    check(pattern in (None, "layers", ["layers"]), "unsupported PEFT layer pattern", InvalidModel)
    if layer_ids is None:
        return None
    if not isinstance(layer_ids, list):
        layer_ids = [layer_ids]
    selected = {integer(layer, "adapter layer", 0, config.layers - 1) for layer in layer_ids}
    check(selected and len(selected) == len(layer_ids), "invalid PEFT layer selection", InvalidModel)
    return selected


class _Overrides:
    """Literal suffix patterns with explicit ambiguity and coverage checks."""

    def __init__(self, config, key, parse, fallback):
        self.key = key
        self.default = parse(config.get(fallback))
        patterns = config.get(key, {})
        check(isinstance(patterns, dict), f"invalid {key}", InvalidModel)
        self.entries = {_name(k): parse(v) for k, v in patterns.items()}
        self.missing = set(self.entries)

    def resolve(self, suffixes):
        matches = self.entries.keys() & suffixes
        check(len(matches) <= 1, f"ambiguous {self.key} suffix", InvalidModel)
        if not matches:
            return self.default
        name = matches.pop()
        self.missing.discard(name)
        return self.entries[name]

    def audit(self):
        check(not self.missing, f"unmatched {self.key} entries", InvalidModel)


@dataclass(frozen=True, slots=True)
class _Target:
    module: str
    shape: tuple[int, int]
    rank: int
    alpha: float
    embedding: bool

    def layout(self):
        rows, cols = self.shape
        prefix = _PREFIX + self.module
        if self.embedding:
            # PEFT adapts the transposed embedding matrix, then gathers.
            return ((prefix + ".lora_embedding_A", (self.rank, rows)),
                    (prefix + ".lora_embedding_B", (cols, self.rank)))
        return ((prefix + ".lora_A.weight", (self.rank, cols)),
                (prefix + ".lora_B.weight", (rows, self.rank)))


def _selection(data, config, limits):
    raw = data.get("target_modules")
    wanted = None if raw == "all-linear" else _names(raw, "target modules")
    exclusions = data.get("exclude_modules")
    excluded = set() if exclusions in (None, []) else _names(exclusions, "excluded modules")
    layers = _layers(config, data)
    rank = _Overrides(data, "rank_pattern", _rank, "r")
    alpha = _Overrides(data, "alpha_pattern", _alpha, "lora_alpha")
    selected = []
    used = set()
    total = 0
    for spec in Inventory(config):
        if len(spec.shape) != 2 or (layers is not None and spec.layer not in layers):
            continue
        module = spec.name.removesuffix(".weight")
        suffixes = _suffixes(module)
        if excluded & suffixes:
            continue
        if wanted is None:
            if spec.kind in ("embedding", "head"):
                continue
        else:
            matched = wanted & suffixes
            if not matched:
                continue
            used.update(matched)
        dim = rank.resolve(suffixes)
        total += dim * sum(spec.shape) * 4
        limits.validate(modules=len(selected) + 1, rank=dim, nbytes=total)
        selected.append(_Target(module, spec.shape, dim, alpha.resolve(suffixes),
                                spec.name == EMBEDDINGS))
    check(selected, "no matching adapter modules", InvalidModel)
    check(wanted is None or used == wanted, "unmatched adapter targets", InvalidModel)
    rank.audit()
    alpha.audit()
    return selected


def _validate_tensors(store, targets, limits):
    names = set()
    for target in targets:
        for name, shape in target.layout():
            check(name in store, f"missing adapter tensor {name}", InvalidModel)
            spec = store.info(name)
            check(spec.dtype in FLOAT_TYPES, f"unsupported adapter dtype for {name}", InvalidModel)
            check(spec.shape == shape, f"wrong adapter shape for {name}", InvalidModel)
            check(4 * shape[1] <= limits.read_bytes, f"row too large at {name}", ResourceLimit)
            names.add(name)
    check(len(store) == len(names), "unexpected tensors in adapter checkpoint", InvalidModel)


def _matrix(store, name, limits):
    rows, cols = store.info(name).shape
    height = limits.read_bytes // (4 * cols)
    result = np.empty((rows, cols), dtype=np.float32)
    for first in range(0, rows, height):
        stop = min(rows, first + height)
        result[first:stop] = store.array(name, rows=(first, stop))
    return result


def _read(store, config, targets, stabilized, base_model, limits):
    _validate_tensors(store, targets, limits)
    factors = {}
    for target in targets:
        a, b = (_matrix(store, name, limits) for name, _ in target.layout())
        if target.embedding:
            a, b = b.T, a.T
        factors[target.module] = Factors(a, b, target.alpha, stabilized)
    return Adapter(config, factors, base_model=base_model, limits=limits)


def load_peft(directory, config, *, base_model=None, limits=AdapterLimits()):
    """Read adapter_config.json and a local safetensors file or shard index.

    An optional base model identifier must match the name stored at export.
    A missing name does not count as a match. No tokenizer or base weights
    are read and no embedding rows can be added at load time.
    """
    check(isinstance(config, ModelConfig), "expected model configuration")
    check(isinstance(limits, AdapterLimits), "expected adapter limits")
    path = Path(directory)
    data = read_object(path / "adapter_config.json")
    try:
        original = _options(data)
        if base_model is not None:
            identifier(base_model, "expected base model", 2048)
            check(base_model == original, "adapter base model mismatch", InvalidModel)
        stabilized = boolean(data.get("use_rslora", False), "rank stabilization")
        targets = _selection(data, config, limits)
        choices = [path / "adapter_model.safetensors", path / "adapter_model.safetensors.index.json"]
        present = [p for p in choices if p.is_file()]
        check(len(present) == 1, "expected one adapter file or shard index", InvalidModel)
        bounds = WeightLimits(max_read=limits.read_bytes, max_payload=limits.max_bytes,
                              max_tensors=2 * limits.max_modules)
        with open_weights(present[0], limits=bounds) as store:
            return _read(store, config, targets, stabilized, original, limits)
    except (InvalidRequest, OSError, SafetensorsError) as exc:
        raise InvalidModel(f"invalid PEFT checkpoint: {exc}") from exc
