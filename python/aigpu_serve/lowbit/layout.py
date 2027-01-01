# SPDX-License-Identifier: Apache-2.0
"""Map packed affine checkpoint tensors onto logical model projections."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..errors import InvalidModel, InvalidRequest, boolean, check, integer
from ..geometry import ceil_div
from ..inventory import FLOAT_TYPES


def words(count, bits):
    return ceil_div(count * bits, 32)


@dataclass(frozen=True, slots=True)
class Packing:
    """The stored zero convention is a file-format property, not inferred from data."""

    method: str
    format: str
    bits: int
    group_size: int
    desc_act: bool
    symmetric: bool | None

    def __post_init__(self):
        try:
            bits = integer(self.bits, "packed width")
            group = integer(self.group_size, "group size", -1, 1 << 31)
            check(group != 0, "group size cannot be zero", InvalidModel)
            boolean(self.desc_act, "activation order")
            if self.symmetric is not None:
                boolean(self.symmetric, "symmetric quantization")
            if self.method == "awq":
                check(self.format == "awq_gemm" and bits == 4 and self.symmetric is False and not self.desc_act,
                      "expected four-bit AWQ GEMM with explicit zero points", InvalidModel)
            else:
                check(self.method == "gptq" and self.format in ("gptq", "gptq_v2"),
                      "unsupported packed weight layout", InvalidModel)
                check(bits in (2, 3, 4, 8), "unsupported GPTQ width", InvalidModel)
        except InvalidRequest as exc:
            raise InvalidModel(str(exc)) from exc

    @classmethod
    def parse(cls, data):
        raw = data.get("quantization_config")
        if not isinstance(raw, dict) or raw.get("quant_method") not in ("gptq", "awq"):
            return None
        check("bits" in raw and "group_size" in raw, "missing packed weight dimensions", InvalidModel)
        check(raw.get("pack_dtype", "int32") in ("int32", "torch.int32"),
              "expected signed 32-bit checkpoint words", InvalidModel)
        check(raw.get("dynamic") in (None, {}), "per-module quantizer overrides are unsupported", InvalidModel)
        check(raw.get("use_marlin", False) is False, "Marlin permutations are unsupported", InvalidModel)
        if raw["quant_method"] == "awq":
            return cls._awq(raw)
        layout = raw.get("checkpoint_format", raw.get("format", "gptq"))
        check(raw.get("format", layout) == layout, "conflicting packed weight formats", InvalidModel)
        return cls(raw["quant_method"], layout, raw["bits"], raw["group_size"],
                   raw.get("desc_act", False), raw.get("sym"))

    @classmethod
    def _awq(cls, raw):
        check(raw.get("backend", "autoawq") == "autoawq", "unsupported AWQ backend", InvalidModel)
        for field in ("version", "checkpoint_format", "format"):
            if field == "version" or field in raw:
                value = raw.get(field)
                check(isinstance(value, str) and value.lower() == "gemm",
                      f"unsupported AWQ {field}", InvalidModel)
        check(raw.get("zero_point") is True and raw.get("sym", False) is False,
              "AWQ requires asymmetric zero points", InvalidModel)
        return cls("awq", "awq_gemm", raw["bits"], raw["group_size"], raw.get("desc_act", False), False)

    @property
    def label(self):
        return f"{self.format.upper()}_{self.bits}"

    @property
    def legacy(self):
        return self.format == "gptq"

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Projection:
    packing: Packing
    prefix: str
    outputs: int
    inputs: int
    indexed: bool

    def __post_init__(self):
        if self.packing.method == "awq":
            check(not self.indexed, f"unexpected group index for {self.prefix}weight", InvalidModel)
            check(self.outputs % 8 == 0, f"expected a multiple of eight outputs for {self.prefix}weight", InvalidModel)
            size = self.packing.group_size
            check(size == -1 or self.inputs % size == 0,
                  f"incomplete AWQ group for {self.prefix}weight", InvalidModel)

    @property
    def group(self):
        size = self.packing.group_size
        return self.inputs if size < 0 else min(size, self.inputs)

    @property
    def groups(self):
        return ceil_div(self.inputs, self.group)

    @property
    def bits(self):
        return self.packing.bits

    @property
    def weight_shape(self):
        if self.packing.method == "awq":
            return self.inputs, self.outputs // 8
        return words(self.inputs, self.bits), self.outputs

    @property
    def zero_shape(self):
        return self.groups, words(self.outputs, self.bits)

    def components(self):
        yield self.prefix + "qweight", self.weight_shape, {"I32"}
        yield self.prefix + "qzeros", self.zero_shape, {"I32"}
        yield self.prefix + "scales", (self.groups, self.outputs), FLOAT_TYPES
        if self.indexed:
            yield self.prefix + "g_idx", (self.inputs,), {"I32"}


def resolve(inventory, store, packing):
    """Allow a mix of dense and packed layers. Reject ambiguous representations."""
    if packing is None:
        return {}
    check(isinstance(packing, Packing), "invalid packed weight options", InvalidModel)
    mapped = {}
    for spec in inventory:
        if not spec.name.endswith(".weight"):
            continue
        prefix = spec.name.removesuffix("weight")
        names = {key for key in ("qweight", "qzeros", "scales", "g_idx") if prefix + key in store}
        if not names:
            continue
        check(spec.quantizable and not spec.alias, f"cannot pack {spec.name}", InvalidModel)
        check(spec.name not in store, f"both packed and dense weights for {spec.name}", InvalidModel)
        check({"qweight", "qzeros", "scales"} <= names, f"incomplete packing for {spec.name}", InvalidModel)
        indexed = "g_idx" in names
        check(indexed or not packing.desc_act, f"missing group index for {spec.name}", InvalidModel)
        mapped[spec.name] = Projection(packing, prefix, *spec.shape, indexed)
    check(mapped, "quantization metadata without any packed projections", InvalidModel)
    return mapped
