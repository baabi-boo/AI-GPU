# SPDX-License-Identifier: Apache-2.0
"""Immutable schedules and typed constexpr choices for a complete JIT kernel."""

from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from itertools import product
import math
from types import MappingProxyType
from typing import Mapping

from aigpu_cc import conv, flash, fold, moe, norm, rv64, scalar, scan, simt, tile, wgmma
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.ir.types import check_name, integer
from aigpu_cc.rv64.build import sha256
from aigpu_cc.rv64.experiment import MAX_VARIANTS
from aigpu_cc.rv64.plan import LANES, MAX_GRID, WARPS

from ..archive import REQUEST, Recipe
from ..contracts import Grid, require
from ..kernel import Compilation
from ..runtime import default_options
from ..signature import literal


def settings(record, kind, *, required=()):
    require(type(record) is dict, f"expected a {kind.__name__} object")
    allowed = {f.name for f in fields(kind) if f.init}
    extra = set(record) - allowed
    missing = set(required) - set(record)
    require(not extra, f"unexpected {kind.__name__} settings {sorted(map(str, extra))}")
    require(not missing, f"missing {kind.__name__} settings {sorted(missing)}")
    return dict(record)


def literal_map(values) -> dict:
    return Recipe(Grid(1), {}, values).describe()["constexpr"]


def parse_literals(record) -> dict:
    recipe = Recipe.parse({"format": REQUEST, "grid": [1], "buffers": {}, "constexpr": record})
    return dict(recipe.constexpr)


def check_axis(values, name):
    require(type(values) in (list, tuple) and 1 <= len(values) <= MAX_VARIANTS,
            f"expected a nonempty {name} sequence of at most {MAX_VARIANTS} choices")
    return tuple(values)


@dataclass(frozen=True, slots=True, eq=False)
class Config:
    """Tuned constexpr arguments and an RV64 CTA, grid and matrix lowering policy.

    Program blocks in the source are independent of the physical CTA. The
    physical block controls the number of 8-thread warps per CTA at every
    materialized stage. A bounded CTA grid loops over any remaining tiles.
    """

    kwargs: Mapping[str, object] = field(default_factory=dict)
    num_warps: int = 2
    max_blocks: int = 32
    backend: str = "scalar"
    num_stages: int = 1
    staging: str = "auto"
    producers: int = 0
    layout: str = "auto"
    traversal: str = "row"
    group_rows: int = 1
    schedule: str = "auto"
    min_resident: int = 1
    acc_registers: int | None = None
    a_source: str | None = None
    b_layout: str | None = None
    fixed_fprs: int | None = None
    kv_tile: int | None = None
    query_heads: int | None = None
    value_registers: int | None = None
    attention_fusion: bool | None = None
    norm_order: str | None = None
    row_warps: int | None = None
    norm_cache: str | None = None
    residual_fusion: bool | None = None
    quant_fusion: bool | None = None
    hidden_tile: int | None = None
    expert_columns: int | None = None
    cache_tokens: bool | None = None
    conv_order: str | None = None
    map_registers: int | None = None
    map_allocator: str | None = None
    map_order: str | None = None
    map_local_bytes: int | None = None
    map_min_ops: int | None = None
    map_max_ops: int | None = None
    map_max_inputs: int | None = None
    map_peephole: bool | None = None
    fold_warps: int | None = None
    fold_chunk: int | None = None
    fold_wide: bool | None = None
    fold_min_width: int | None = None
    fold_local_bytes: int | None = None
    scan_chunk: int | None = None
    scan_wide: bool | None = None
    scan_min_width: int | None = None

    def __post_init__(self):
        require(isinstance(self.kwargs, Mapping) and len(self.kwargs) <= 128,
                "expected a constexpr mapping")
        frozen = {check_name(k, "configuration parameter"): literal(v) for k, v in self.kwargs.items()}
        object.__setattr__(self, "kwargs", MappingProxyType(frozen))
        integer(self.num_warps, "warps per CTA", 1, WARPS)
        integer(self.max_blocks, "grid limit", 1, MAX_GRID)
        slot_limit = 4 if self.backend == "wgmma" else 3 if self.backend == "flash" else 2
        integer(self.num_stages, "buffer slots", 1, slot_limit)
        integer(self.min_resident, "resident CTAs", 1, WARPS)
        integer(self.producers, "producer warps", 0, self.num_warps - 1)
        integer(self.group_rows, "row grouping", 1, 256)
        for value in (self.backend, self.staging, self.layout, self.traversal, self.schedule):
            require(type(value) is str, "configuration mode names must be strings")
        require(self.backend in ("scalar", "map", "shared", "wmma", "mx", "sparse", "wgmma",
                                 "flash", "norm", "moe", "conv", "fold", "scan", "rows"),
                "unknown scheduling backend")
        require(self.schedule in ("auto", "source", "depth_first", "greedy"), "unknown scheduling policy")
        if self.backend != "shared":
            require(self.layout == "auto", "bank layout applies only to shared tiling")
        if self.backend != "wgmma":
            choices = self.acc_registers, self.a_source, self.b_layout, self.fixed_fprs
            require(all(v is None for v in choices), "register and descriptor choices require WGMMA")
        else:
            require(self.staging == "auto", "use a_source and b_layout for WGMMA")
            for value in self.a_source, self.b_layout:
                require(value is None or type(value) is str, "expected a WGMMA layout string")
        if self.backend == "flash":
            require(self.staging == "auto", "online attention stages both K and V")
        else:
            controls = self.kv_tile, self.query_heads, self.value_registers, self.attention_fusion
            require(all(v is None for v in controls), "attention controls require the flash backend")
        if self.backend == "moe":
            require(self.num_stages == 1 and self.traversal == "row" and self.group_rows == 1,
                    "expert contractions use one reusable hidden band and linear traversal")
        else:
            controls = self.hidden_tile, self.expert_columns, self.cache_tokens
            require(all(v is None for v in controls), "expert controls require the moe backend")
        if self.backend == "norm":
            require(self.num_stages == 1 and self.traversal == "row" and self.group_rows == 1,
                    "row normalization uses one reusable row cache and linear traversal")
            for choice in self.norm_order, self.norm_cache:
                require(choice is None or type(choice) is str, "expected a normalization policy string")
        else:
            controls = self.norm_order, self.row_warps, self.norm_cache, self.residual_fusion, self.quant_fusion
            require(all(v is None for v in controls), "row controls require the norm backend")
        if self.conv_order is not None:
            require(self.backend == "conv" and type(self.conv_order) is str
                    and self.conv_order in ("spatial", "outer"), "expected a convolution order for backend conv")
        if self.backend not in ("wmma", "mx", "sparse", "wgmma", "flash", "conv"):
            require(self.staging == "auto" and self.producers == 0,
                    "operand staging and producer warps require WMMA")
        if self.backend in ("scalar", "map", "fold", "scan", "rows"):
            require(self.num_stages == 1 and self.min_resident == 1,
                    "buffering and occupancy constraints require a matrix backend")
            require(self.traversal == "row" and self.group_rows == 1,
                    "tile traversal requires a matrix backend")
        self._options(rv64.Options())

    @property
    def block(self) -> int:
        return self.num_warps * LANES

    @property
    def maps(self):
        """Map-only lowering, or pointwise fusion alongside a specialized backend."""
        values = {
            "registers": self.map_registers, "algorithm": self.map_allocator, "order": self.map_order,
            "max_local_bytes": self.map_local_bytes, "min_ops": self.map_min_ops,
            "max_ops": self.map_max_ops, "max_inputs": self.map_max_inputs, "peephole": self.map_peephole,
        }
        specified = {key: value for key, value in values.items() if value is not None}
        if self.backend != "map" and not specified:
            return None
        require(self.backend != "scalar", "use the map backend for register fusion")
        if self.map_max_ops == 1 and self.map_min_ops is None:
            specified["min_ops"] = 1
        return scalar.Policy(**specified)

    @property
    def reductions(self):
        """One CTA row team per reduction, with optional local exchange."""
        knobs = {
            "warps": self.fold_warps, "chunk": self.fold_chunk,
            "wide": self.fold_wide, "min_width": self.fold_min_width,
            "local_bytes": self.fold_local_bytes,
        }
        chosen = {k: v for k, v in knobs.items() if v is not None}
        if self.backend not in ("fold", "rows"):
            require(not chosen, "reduction controls require fold or rows")
            return None
        result = fold.Policy(**chosen)
        result.choices(self.block)
        return result

    @property
    def scans(self):
        """One complete warp per prefix row, independent of reduction packet size."""
        knobs = {
            "chunk": self.scan_chunk, "wide": self.scan_wide, "min_width": self.scan_min_width,
        }
        chosen = {k: v for k, v in knobs.items() if v is not None}
        if self.backend not in ("scan", "rows"):
            require(not chosen, "prefix controls require scan or rows")
            return None
        return scan.Policy(**chosen)

    def _options(self, base: rv64.Options) -> rv64.Options:
        traversal = tile.Traversal(self.traversal, self.group_rows)
        shared = matrix = group = attention = rows = experts = convolution = None
        if self.backend == "shared":
            shared = tile.TilePolicy(traversal=traversal, layout=self.layout, slots=self.num_stages,
                                     min_resident=self.min_resident)
        elif self.backend in ("wmma", "mx", "sparse", "conv"):
            matrix = simt.WarpPolicy(traversal=traversal, staging=self.staging, slots=self.num_stages,
                                     producers=self.producers, min_resident=self.min_resident)
            if self.backend == "conv":
                convolution = conv.Policy(matrix, self.conv_order or "spatial")
        elif self.backend == "wgmma":
            group = wgmma.Policy(
                accumulators=self.acc_registers, left=self.a_source, right=self.b_layout,
                traversal=traversal, slots=self.num_stages, producers=self.producers,
                min_resident=self.min_resident,
                max_fixed_fprs=32 if self.fixed_fprs is None else self.fixed_fprs,
            )
        elif self.backend == "flash":
            attention = flash.Policy(
                keys=self.kv_tile, heads=self.query_heads, registers=self.value_registers,
                traversal=traversal, slots=self.num_stages, producers=self.producers,
                min_resident=self.min_resident,
                fusion=True if self.attention_fusion is None else self.attention_fusion,
            )
        elif self.backend == "moe":
            experts = moe.Policy(
                hidden_tile=32 if self.hidden_tile is None else self.hidden_tile,
                columns=2 if self.expert_columns is None else self.expert_columns,
                cache_tokens=self.cache_tokens, min_resident=self.min_resident,
            )
        elif self.backend == "norm":
            rows = norm.Policy(
                algorithm="ordered" if self.norm_order is None else self.norm_order,
                warps=1 if self.row_warps is None else self.row_warps,
                cache=self.norm_cache, min_resident=self.min_resident,
                residual=True if self.residual_fusion is None else self.residual_fusion,
                quantization=True if self.quant_fusion is None else self.quant_fusion,
            )
        schedules = base.schedules if self.schedule == "auto" else (self.schedule,)
        return replace(base, block=self.block, max_blocks=self.max_blocks, schedules=schedules,
                       tiling=shared, wmma=matrix if self.backend == "wmma" else None,
                       mx=matrix if self.backend == "mx" else None, wgmma=group, flash=attention,
                       norm=rows, moe=experts, sparse=matrix if self.backend == "sparse" else None,
                       conv=convolution, maps=self.maps, fold=self.reductions, scan=self.scans)

    def options(self, variant: Compilation) -> rv64.Options:
        require(type(variant) is Compilation, "a schedule must be applied to a JIT specialization")
        meta = literal_map(variant.signature.meta)
        actual = {name: meta[name] for name in self.kwargs if name in meta}
        require(encode_json(actual) == encode_json(literal_map(self.kwargs)),
                "tuned values differ from the specialization")
        return self._options(default_options(variant))

    def describe(self) -> dict:
        choices = {f.name: getattr(self, f.name) for f in fields(self)
                   if f.name != "kwargs" and getattr(self, f.name) is not None}
        return {"kwargs": literal_map(self.kwargs), **choices}

    @classmethod
    def parse(cls, record: dict) -> Config:
        data = settings(record, cls)
        if "kwargs" in data:
            data["kwargs"] = parse_literals(data["kwargs"])
        return cls(**data)

    def digest(self) -> str:
        return sha256(encode_json(self.describe()))

    def __eq__(self, other):
        # Python otherwise treats True, 1 and 1.0 as equal. The frontend
        # specializes those arguments differently, including signed zero.
        return type(other) is Config and encode_json(self.describe()) == encode_json(other.describe())

    def __hash__(self):
        return hash(encode_json(self.describe()))


def expand(axes: Mapping[str, tuple] | None = None, *, base: Config = Config(),
           **schedules) -> tuple[Config, ...]:
    """Cartesian product of constexpr and schedule axes in declaration order.

    Use separate expansions when combining policies with different valid
    domains, for example direct WMMA and double-buffered staged WMMA.
    """
    if axes is None:
        axes = {}
    require(type(base) is Config and isinstance(axes, Mapping), "expected a configuration and axis map")
    allowed = {f.name for f in fields(Config)} - {"kwargs"}
    require(set(schedules) <= allowed, f"unknown schedule axes {sorted(set(schedules) - allowed)}")
    require(len(axes) <= 128, "too many constexpr axes")
    names = tuple(check_name(k, "axis") for k in axes)
    choices = [check_axis(axes[k], k) for k in names]
    choices.extend(check_axis(v, k) for k, v in schedules.items())
    size = math.prod(len(values) for values in choices)
    require(size <= MAX_VARIANTS, f"search product exceeds {MAX_VARIANTS} candidates")
    configs = []
    for values in product(*choices):
        overrides = dict(zip(names, values[:len(names)], strict=True))
        options = dict(zip(schedules, values[len(names):], strict=True))
        configs.append(replace(base, kwargs={**base.kwargs, **overrides}, **options))
    require(len(set(configs)) == len(configs), "duplicate search configuration")
    return tuple(configs)


def expansion(record: dict) -> tuple[Config, ...]:
    """Decode an optional Cartesian product in a JSON search request."""
    require(type(record) is dict and set(record) <= {"base", "axes", "schedule_axes"},
            "invalid configuration product")
    base = Config.parse(record.get("base", {}))
    axes = record.get("axes", {})
    schedules = record.get("schedule_axes", {})
    require(type(axes) is dict and type(schedules) is dict, "expected axis objects")
    require(not set(schedules) & {"axes", "base"}, "reserved axis name")
    decoded = {}
    for key, values in axes.items():
        choices = check_axis(values, key)
        decoded[key] = tuple(parse_literals({key: value})[key] for value in choices)
    return expand(decoded, base=base, **schedules)
