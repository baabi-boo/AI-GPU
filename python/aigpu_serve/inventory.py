# SPDX-License-Identifier: Apache-2.0
"""Exact tensor inventory and local checkpoint compatibility reports."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import prod

from .config import ModelConfig
from .errors import InvalidModel, check, integer
from .geometry import ceil_div


EMBEDDINGS = "model.embed_tokens.weight"
HEAD = "lm_head.weight"
NORM = "model.norm.weight"
FLOAT_TYPES = frozenset(("F16", "BF16", "F32"))


@dataclass(frozen=True, slots=True)
class Weight:
    name: str
    shape: tuple[int, ...]
    kind: str
    layer: int | None = None
    expert: int | None = None
    alias: str | None = None

    @property
    def elements(self):
        return prod(self.shape)

    @property
    def row_bytes(self):
        return 4 * prod(self.shape[1:])

    @property
    def expanded_bytes(self):
        return 4 * self.elements

    @property
    def quantizable(self):
        return len(self.shape) == 2 and self.kind in ("projection", "expert", "shared", "mlp", "head")


def _linear(name, out_dim, in_dim, layer, *, bias=False, kind="projection", expert=None):
    yield Weight(name + ".weight", (out_dim, in_dim), kind, layer, expert)
    if bias:
        yield Weight(name + ".bias", (out_dim,), "bias", layer, expert)


def _mlp(config, name, width, layer, *, kind="mlp", expert=None):
    for projection in ("gate_proj", "up_proj", "down_proj"):
        rows, cols = (config.hidden, width) if projection == "down_proj" else (width, config.hidden)
        yield from _linear(f"{name}.{projection}", rows, cols, layer, bias=config.mlp_bias,
                           kind=kind, expert=expert)


def _feed_forward(config, layer, root):
    if not config.uses_experts(layer):
        yield from _mlp(config, root, config.intermediate, layer)
        return
    spec = config.mixture
    yield Weight(root + ".gate.weight", (spec.experts, config.hidden), "router", layer)
    if spec.correction:
        yield Weight(root + ".gate.e_score_correction_bias", (spec.experts,), "bias", layer)
    if spec.shared_width:
        shared = "shared_expert" if spec.shared_gate else "shared_experts"
        yield from _mlp(config, f"{root}.{shared}", spec.shared_width, layer, kind="shared")
        if spec.shared_gate:
            yield Weight(root + ".shared_expert_gate.weight", (1, config.hidden), "router", layer)
    for index in range(spec.experts):
        yield from _mlp(config, f"{root}.experts.{index}", spec.width, layer, kind="expert", expert=index)


def _attention(config, layer, root):
    hidden = config.hidden
    latent = config.latent
    q_rows = config.heads * config.key_width
    if latent is None:
        for proj, rows in (("q_proj", q_rows), ("k_proj", config.kv_heads * config.key_width),
                           ("v_proj", config.kv_heads * config.value_width)):
            yield from _linear(f"{root}.{proj}", rows, hidden, layer, bias=config.qkv_bias)
    else:
        if latent.query_rank is None:
            yield from _linear(root + ".q_proj", q_rows, hidden, layer)
        else:
            rank = latent.query_rank
            yield from _linear(root + ".q_a_proj", rank, hidden, layer, bias=config.qkv_bias)
            yield Weight(root + ".q_a_layernorm.weight", (rank,), "norm", layer)
            yield from _linear(root + ".q_b_proj", q_rows, rank, layer)
        kv_rank = latent.kv_rank
        yield from _linear(root + ".kv_a_proj_with_mqa", kv_rank + latent.rotary_width,
                           hidden, layer, bias=config.qkv_bias)
        yield Weight(root + ".kv_a_layernorm.weight", (kv_rank,), "norm", layer)
        channels = config.heads * (latent.content_width + latent.value_width)
        yield from _linear(root + ".kv_b_proj", channels, kv_rank, layer)
    yield from _linear(root + ".o_proj", hidden, config.attention_width, layer, bias=config.output_bias)


def weights(config):
    check(isinstance(config, ModelConfig), "expected decoder config", InvalidModel)
    yield Weight(EMBEDDINGS, (config.vocab, config.hidden), "embedding")
    for layer in range(config.layers):
        root = f"model.layers.{layer}"
        for name in ("input_layernorm", "post_attention_layernorm"):
            yield Weight(f"{root}.{name}.weight", (config.hidden,), "norm", layer)
        yield from _attention(config, layer, root + ".self_attn")
        yield from _feed_forward(config, layer, root + ".mlp")
    yield Weight(NORM, (config.hidden,), "norm")
    yield Weight(HEAD, (config.vocab, config.hidden), "head", alias=EMBEDDINGS if config.tied else None)


@dataclass(frozen=True, slots=True)
class BlockScale:
    rows: int
    columns: int

    def __post_init__(self):
        integer(self.rows, "FP8 block rows", 1, 65536)
        integer(self.columns, "FP8 block columns", 1, 65536)

    def shape(self, weight):
        check(weight.quantizable, f"cannot quantize {weight.name}", InvalidModel)
        return ceil_div(weight.shape[0], self.rows), ceil_div(weight.shape[1], self.columns)

    @classmethod
    def parse(cls, data):
        q = data.get("quantization_config")
        if q is None:
            return None
        check(isinstance(q, dict) and q.get("quant_method") == "fp8",
              "unsupported checkpoint quantization method", InvalidModel)
        check(q.get("fmt", "e4m3") in ("e4m3", "e4m3fn"), "expected E4M3FN weights", InvalidModel)
        dims = q.get("weight_block_size")
        check(isinstance(dims, list) and len(dims) == 2, "invalid FP8 weight_block_size", InvalidModel)
        return cls(*dims)


@dataclass(frozen=True, slots=True)
class Manifest:
    parameters: int
    expanded_bytes: int
    encoded_bytes: int
    largest_tensor: int
    largest_row: int
    layer_bytes: tuple[int, ...]
    kinds: dict
    types: dict
    aliases: dict
    scaled: tuple[str, ...]
    unused: tuple[str, ...]

    def as_record(self):
        return asdict(self)


class Inventory:
    """An architecture manifest. Tensor payloads need not be resident."""

    def __init__(self, config):
        self.config = config
        self.specs = {entry.name: entry for entry in weights(config)}
        self.aliases = {entry.name: entry.alias for entry in self.specs.values() if entry.alias}

    def __iter__(self):
        return iter(self.specs.values())

    def __len__(self):
        return len(self.specs)

    def __getitem__(self, name):
        if name not in self.specs:
            raise InvalidModel(f"unknown weight {name}")
        return self.specs[name]

    def canonical(self, name):
        return self.aliases.get(name, name)

    def layer(self, layer):
        layer = integer(layer, "layer", 0, self.config.layers - 1)
        return tuple(entry for entry in self if entry.layer == layer)

    def summarize(self, *, encoded_bytes=0, types=None, scaled=(), unused=()):
        total = 0
        largest = row = 0
        kinds = {}
        layer_bytes = [0] * self.config.layers
        for spec in self:
            if spec.alias:
                continue
            size = spec.expanded_bytes
            largest = max(largest, size)
            row = max(row, spec.row_bytes)
            total += spec.elements
            kinds[spec.kind] = kinds.get(spec.kind, 0) + spec.elements
            if spec.layer is not None:
                layer_bytes[spec.layer] += size
        return Manifest(total, total * 4, encoded_bytes, largest, row, tuple(layer_bytes), kinds,
                        types or {}, self.aliases.copy(), tuple(sorted(scaled)), tuple(sorted(unused)))

    @staticmethod
    def _check_weight(store, name, shape, allowed):
        check(name in store, f"missing checkpoint tensor {name}", InvalidModel)
        info = store.info(name)
        check(tuple(info.shape) == shape, f"shape mismatch {name}: expected {shape}, got {info.shape}",
              InvalidModel)
        check(info.dtype in allowed, f"unsupported dtype for {name}: {info.dtype}", InvalidModel)
        return info

    def verify(self, store, *, scaling=None, strict=True, packed=None):
        """Check all names/shapes/dtypes before a single weight is read."""
        used = set()
        scaled = []
        types = {}
        check(not (scaling and packed), "incompatible quantization metadata", InvalidModel)
        for spec in self:
            if spec.alias and spec.name not in store:
                continue
            if packed and spec.name in packed:
                plan = packed[spec.name]
                for name, shape, allowed in plan.components():
                    self._check_weight(store, name, shape, allowed)
                    used.add(name)
                label = plan.packing.label
                types[label] = types.get(label, 0) + spec.elements
                continue
            allowed = FLOAT_TYPES
            if scaling and spec.quantizable and not spec.alias:
                allowed = FLOAT_TYPES | {"F8_E4M3"}
            info = self._check_weight(store, spec.name, spec.shape, allowed)
            used.add(spec.name)
            types[info.dtype] = types.get(info.dtype, 0) + spec.elements
            if info.dtype == "F8_E4M3":
                name = spec.name + "_scale_inv"
                self._check_weight(store, name, scaling.shape(spec), FLOAT_TYPES)
                used.add(name)
                scaled.append(spec.name)
        unused = set(store.keys()).difference(used)
        if strict:
            # Older exports sometimes retain precomputed rotary buffers.
            for name in sorted(unused):
                known = (name == "model.rotary_emb.inv_freq" or
                         name.startswith("model.layers.") and name.endswith(".self_attn.rotary_emb.inv_freq"))
                check(known, f"unexpected checkpoint tensor {name}", InvalidModel)
                self._check_weight(store, name, (self.config.rotary.width // 2,), FLOAT_TYPES)
        return self.summarize(encoded_bytes=store.nbytes, types=types, scaled=scaled, unused=unused)
