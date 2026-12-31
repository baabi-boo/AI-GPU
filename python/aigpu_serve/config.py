# SPDX-License-Identifier: Apache-2.0
"""Validated local Hugging Face decoder configurations for the serving stack."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path

from .errors import (InvalidModel, InvalidRequest, boolean, check, integer, number, tokens)
from .geometry import Geometry
from .masks import Policy
from .rotary import RotaryConfig


MODEL_TYPES = {
    "LlamaForCausalLM": "llama",
    "Qwen2ForCausalLM": "qwen2",
    "Qwen2MoeForCausalLM": "qwen2_moe",
    "DeepseekForCausalLM": "deepseek",
    "DeepseekV2ForCausalLM": "deepseek_v2",
    "DeepseekV3ForCausalLM": "deepseek_v3",
}


def _unique_names(pairs):
    record = {}
    for key, value in pairs:
        check(key not in record, f"duplicate JSON key {key!r}", InvalidModel)
        record[key] = value
    return record


def _invalid_number(token):
    raise InvalidModel(f"invalid JSON number {token}")


def read_object(path, *, limit=1 << 20):
    target = Path(path)
    limit = integer(limit, "document limit", 1)
    check(target.is_file(), f"missing regular file {target.name}", InvalidModel)
    try:
        with target.open("rb") as source:
            raw = source.read(limit + 1)
        check(len(raw) <= limit, f"file {target.name} too large", InvalidModel)
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_names,
                          parse_constant=_invalid_number)
    except (OSError, ValueError, RecursionError) as exc:
        raise InvalidModel(f"cannot read {target.name}: {exc}") from exc
    check(isinstance(data, dict), f"expected an object in {target.name}", InvalidModel)
    return data


def _type(data):
    name = data.get("model_type")
    classes = data.get("architectures")
    if classes is not None:
        check(isinstance(classes, list) and classes and all(isinstance(c, str) for c in classes),
              "invalid model architectures", InvalidModel)
        known = {MODEL_TYPES[cls] for cls in classes if cls in MODEL_TYPES}
        check(len(known) <= 1, "conflicting architectures", InvalidModel)
        if known:
            family = known.pop()
            check(name is None or name == family, "model type and architecture disagree", InvalidModel)
            name = family
    check(isinstance(name, str) and name in MODEL_TYPES.values(), "unsupported model type", InvalidModel)
    return name


def _flag(data, key, default=False):
    return boolean(data.get(key, default), key)


def _dim(data, key, default=None, *, minimum=1, maximum=1 << 24):
    return integer(data.get(key, default), key, minimum, maximum)


def _ids(raw, vocab, name):
    if raw is None:
        return ()
    items = raw if isinstance(raw, (list, tuple)) else (raw,)
    return tuple(dict.fromkeys(tokens(items, vocab, limit=256, empty=True, name=name)))


def _optional_token(data, name, vocab):
    token = data.get(name)
    return None if token is None else integer(token, name, 0, vocab - 1)


def _windows(data, layers):
    raw = data.get("layer_types")
    if raw is not None:
        check(isinstance(raw, list) and len(raw) == layers and
              all(mode in ("full_attention", "sliding_attention") for mode in raw),
              "invalid layer attention types", InvalidModel)
        if "sliding_attention" not in raw:
            return (None,) * layers
        size = _dim(data, "sliding_window", maximum=1 << 31)
        return tuple(size if mode == "sliding_attention" else None for mode in raw)
    if not _flag(data, "use_sliding_window", False):
        return (None,) * layers
    size = _dim(data, "sliding_window", maximum=1 << 31)
    start = _dim(data, "max_window_layers", 0, minimum=0)
    return tuple(size if layer >= start else None for layer in range(layers))


@dataclass(frozen=True, slots=True)
class Latent:
    query_rank: int | None
    kv_rank: int
    content_width: int
    rotary_width: int
    value_width: int

    @property
    def key_width(self):
        return self.content_width + self.rotary_width

    @classmethod
    def parse(cls, data):
        query_rank = data.get("q_lora_rank")
        if query_rank is not None:
            query_rank = _dim(data, "q_lora_rank")
        result = cls(query_rank, _dim(data, "kv_lora_rank"),
                     _dim(data, "qk_nope_head_dim", maximum=65536),
                     _dim(data, "qk_rope_head_dim", maximum=65536),
                     _dim(data, "v_head_dim", maximum=65536))
        check(result.key_width <= 65536, "latent key width too large")
        return result


@dataclass(frozen=True, slots=True)
class Mixture:
    experts: int
    width: int
    selected: int
    shared_width: int
    shared_gate: bool
    normalize: bool
    scoring: str
    method: str
    scale: float
    groups: int
    selected_groups: int
    layers: tuple[bool, ...]

    @property
    def correction(self):
        return self.method == "noaux_tc"

    @property
    def group_size(self):
        return self.experts // self.groups

    @classmethod
    def parse(cls, data, family, layers):
        qwen = family == "qwen2_moe"
        key = "num_experts" if qwen else "n_routed_experts"
        if data.get(key) is None and not qwen:
            return None
        check(qwen or family.startswith("deepseek"), "unexpected routed experts", InvalidModel)
        count = _dim(data, key, maximum=65536)
        width = _dim(data, "moe_intermediate_size")
        selected = _dim(data, "num_experts_per_tok", maximum=count)
        if qwen:
            shared_width = _dim(data, "shared_expert_intermediate_size")
            period = _dim(data, "decoder_sparse_step", 1, maximum=65536)
            skip = set(tokens(data.get("mlp_only_layers", []), layers, limit=layers, empty=True))
            use = tuple((i + 1) % period == 0 and i not in skip for i in range(layers))
        else:
            shared = data.get("n_shared_experts")
            shared_width = 0 if shared is None else integer(shared, "shared experts", 0, 65536) * width
            period = _dim(data, "moe_layer_freq", 1, maximum=65536)
            first = _dim(data, "first_k_dense_replace", 0, minimum=0, maximum=layers)
            use = tuple(i >= first and i % period == 0 for i in range(layers))
        v3 = family == "deepseek_v3"
        scoring = data.get("scoring_func", "sigmoid" if v3 else "softmax")
        method = data.get("topk_method", "noaux_tc" if v3 else "greedy")
        check(scoring in ("softmax", "sigmoid"), "unsupported gate scoring", InvalidModel)
        check(method in ("greedy", "group_limited_greedy", "noaux_tc"), "unsupported gate method",
              InvalidModel)
        groups = _dim(data, "n_group", 1, maximum=count) if method != "greedy" else 1
        group_k = _dim(data, "topk_group", groups, maximum=groups) if method != "greedy" else 1
        check(count % groups == 0, "expert count must be divisible by routing groups")
        check(selected <= group_k * (count // groups), "too few eligible experts in selected groups")
        if method == "noaux_tc":
            check(count // groups >= 2 and scoring == "sigmoid", "noaux_tc requires sigmoid expert pairs")
        check(shared_width <= 1 << 27, "too many shared expert channels")
        scale = number(data.get("routed_scaling_factor", 1.0), "routed scaling factor", 1e-8, 1e6)
        norm = _flag(data, "norm_topk_prob", v3)
        return cls(count, width, selected, shared_width, qwen, norm, scoring, method, scale,
                   groups, group_k, use)


@dataclass(frozen=True, slots=True)
class ModelConfig:
    family: str
    vocab: int
    hidden: int
    layers: int
    heads: int
    kv_heads: int
    key_width: int
    value_width: int
    intermediate: int
    context: int
    epsilon: float
    activation: str
    tied: bool
    qkv_bias: bool
    output_bias: bool
    mlp_bias: bool
    rotary: RotaryConfig
    windows: tuple[int | None, ...]
    latent: Latent | None
    mixture: Mixture | None
    bos: int | None
    eos: tuple[int, ...]
    pad: int | None
    logit_cap: float | None
    attention_cap: float | None

    def geometry(self, *, page_size=16, dtype="f16", latent_cache=False):
        if boolean(latent_cache, "latent cache"):
            check(self.latent is not None, "compressed KV requires latent attention")
            check(self.latent.kv_rank + self.latent.rotary_width <= 65536,
                  "combined latent and rotary key exceeds the attention width limit")
            # Store the normalized content in K and the shared rotated key
            # in V. There is no head replication or value projection yet.
            return Geometry(self.layers, 1, self.latent.kv_rank, self.latent.rotary_width,
                            page_size, dtype)
        return Geometry(self.layers, self.kv_heads, self.key_width, self.value_width, page_size, dtype)

    def policy(self, layer):
        layer = integer(layer, "layer", 0, self.layers - 1)
        scale = self.rotary.logit_multiplier / (self.key_width ** .5)
        return Policy(window=self.windows[layer], scale=scale, softcap=self.attention_cap)

    def uses_experts(self, layer):
        return self.mixture is not None and self.mixture.layers[layer]

    def as_record(self):
        return asdict(self)

    @property
    def attention_width(self):
        return self.heads * self.value_width

    @property
    def groups(self):
        return self.heads // self.kv_heads

    @classmethod
    def load(cls, path):
        target = Path(path)
        if target.is_dir():
            target = target / "config.json"
        return cls.from_dict(read_object(target))

    @classmethod
    def from_dict(cls, data):
        check(isinstance(data, dict), "expected a configuration object", InvalidModel)
        try:
            return cls._parse(data)
        except InvalidRequest as exc:
            raise InvalidModel(f"invalid decoder configuration: {exc}") from exc

    @classmethod
    def _parse(cls, data):
        family = _type(data)
        vocab = _dim(data, "vocab_size", maximum=1 << 24)
        hidden = _dim(data, "hidden_size")
        layers = _dim(data, "num_hidden_layers", maximum=4096)
        heads = _dim(data, "num_attention_heads", maximum=65536)
        intermediate = _dim(data, "intermediate_size")
        context = _dim(data, "max_position_embeddings", maximum=1 << 30)
        epsilon = number(data.get("rms_norm_eps", 1e-6), "RMS epsilon", 1e-20, 1.0)
        activation = data.get("hidden_act", "silu")
        check(activation in ("silu", "swish", "gelu", "gelu_new", "gelu_pytorch_tanh", "relu"),
              "unsupported MLP activation", InvalidModel)
        kv_heads = _dim(data, "num_key_value_heads", heads, maximum=heads)
        check(heads % kv_heads == 0, "query heads must be a multiple of KV heads")
        latent = None
        if family in ("deepseek_v2", "deepseek_v3"):
            latent = Latent.parse(data)
            key = latent.key_width
            value = latent.value_width
            rotary_width = latent.rotary_width
            check(kv_heads == heads, "expanded latent attention requires one KV head per query head")
        else:
            check("head_dim" in data or hidden % heads == 0, "hidden size and attention heads mismatch")
            key = value = _dim(data, "head_dim", hidden // heads, maximum=65536)
            partial = number(data.get("partial_rotary_factor", 1.0), "rotary fraction", 1e-8, 1.0)
            rotary_width = int(partial * key)
        interleaved = _flag(data, "rope_interleave", latent is not None)
        rotary = RotaryConfig.from_config(data, rotary_width, interleaved=interleaved)
        qwen = family in ("qwen2", "qwen2_moe")
        bias = _flag(data, "attention_bias", qwen)
        mixture = Mixture.parse(data, family, layers)
        check(mixture is None or sum(mixture.layers) * mixture.experts <= 250000,
              "expert inventory exceeds tensor limit")
        tied = _flag(data, "tie_word_embeddings")
        # The inventory requires gate, up and down biases together for
        # every dense, routed and shared feed-forward projection.
        mlp_bias = _flag(data, "mlp_bias")
        caps = []
        for name in ("final_logit_softcapping", "attn_logit_softcapping"):
            cap = data.get(name)
            caps.append(None if cap is None else number(cap, name, 1e-8, 1e8))
        return cls(family, vocab, hidden, layers, heads, kv_heads, key, value, intermediate,
                   context, epsilon, activation, tied, bias, bias and not qwen, mlp_bias,
                   rotary, _windows(data, layers), latent, mixture,
                   _optional_token(data, "bos_token_id", vocab), _ids(data.get("eos_token_id"), vocab, "EOS"),
                   _optional_token(data, "pad_token_id", vocab), *caps)

    @classmethod
    def micro(cls, metadata, *, context):
        """Adapter for the existing SDK's reproducible micro-Llama checkpoints."""
        check(metadata.get("architecture") == "llama_micro", "unknown micro-checkpoint", InvalidModel)
        cfg = {"model_type": "llama", "max_position_embeddings": context}
        try:
            for key in ("vocab_size", "hidden_size", "num_hidden_layers", "num_attention_heads",
                        "num_key_value_heads", "intermediate_size"):
                cfg[key] = int(metadata[key])
            cfg["rms_norm_eps"] = float(metadata["rms_norm_eps"])
        except (KeyError, ValueError, OverflowError, TypeError) as exc:
            raise InvalidModel("incomplete micro-Llama metadata") from exc
        return cls.from_dict(cfg)
