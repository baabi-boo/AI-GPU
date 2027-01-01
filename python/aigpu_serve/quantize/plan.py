# SPDX-License-Identifier: Apache-2.0
"""Predict physical tensor layouts and scratch requirements before writing data."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import gcd, prod

from aigpu_sdk.checkpoint import ExportLayout, ExportTensor, plan_exports
from aigpu_sdk.safetensors_io import DTYPE_SIZES
from aigpu_sdk.weights import CheckpointError

from ..errors import InvalidModel, InvalidRequest, ResourceLimit, boolean, check, integer, number, state
from ..parameters import SafeWeights
from .policy import Recipe


@dataclass(frozen=True, slots=True)
class Conversion:
    """Selection policy, per-projection error bounds and output shard limit."""

    only: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    include_head: bool = False
    allow_growth: bool = False
    max_shard_bytes: int = 2 << 30
    max_rms: float | None = None
    max_error: float | None = None

    def __post_init__(self):
        for field in ("only", "exclude"):
            items = getattr(self, field)
            check(isinstance(items, (list, tuple)) and all(isinstance(k, str) and k for k in items),
                  f"expected a list of projection names for {field}")
            check(len(set(items)) == len(items), f"repeated {field} projection")
            object.__setattr__(self, field, tuple(items))
        check(set(self.only).isdisjoint(self.exclude), "projection both required and excluded")
        boolean(self.include_head, "include head")
        boolean(self.allow_growth, "allow growth")
        size = integer(self.max_shard_bytes, "shard bytes", 1)
        object.__setattr__(self, "max_shard_bytes", size)
        for field in ("max_rms", "max_error"):
            limit = getattr(self, field)
            if limit is not None:
                object.__setattr__(self, field, number(limit, field, 0.))


@dataclass(frozen=True, slots=True)
class Component:
    """A contiguous region of the private, headerless checkpoint spool."""

    name: str
    dtype: str
    shape: tuple[int, ...]
    offset: int

    @property
    def size(self):
        return prod(self.shape) * DTYPE_SIZES[self.dtype]


@dataclass(frozen=True, slots=True)
class Selection:
    name: str
    tile_rows: int
    source_bytes: int
    output_bytes: int
    reason: str | None

    @property
    def selected(self):
        return self.reason is None


@dataclass(frozen=True, slots=True)
class Plan:
    recipe: Recipe
    options: Conversion
    selections: tuple[Selection, ...]
    components: tuple[Component, ...]
    source_bytes: int
    output_bytes: int
    export: ExportLayout

    @property
    def selected(self):
        return tuple(item for item in self.selections if item.selected)

    def describe(self):
        return {
            "recipe": self.recipe.describe(),
            "options": asdict(self.options),
            "source_bytes": self.source_bytes,
            "output_bytes": self.output_bytes,
            "saved_bytes": self.source_bytes - self.output_bytes,
            "scratch_and_output_bytes": self.output_bytes * 2,
            "physical_tensors": len(self.components),
            "shards": len(self.export.shards),
            "header_bytes": self.export.headers,
            "index_bytes": self.export.index,
            "checkpoint_bytes": self.export.total,
            "packed_projections": len(self.selected),
            "projections": [asdict(item) for item in self.selections],
        }


def _selection(source, spec, recipe, options, required, omitted):
    name = spec.name
    original = source.encoded_info(name).nbytes
    cause = None
    converted = original
    rows = 0
    if name in omitted or (required and name not in required):
        cause = "excluded by name"
    elif spec.kind == "head" and not options.include_head and name not in required:
        cause = "retained output head"
    else:
        cause = recipe.incompatible(*spec.shape)
        if not cause:
            byte_count = recipe.byte_count(*spec.shape)
            if byte_count >= original and not options.allow_growth:
                cause = "no byte saving"
            else:
                converted = byte_count
                rows = source.tile_rows(name)
                if rows < spec.shape[0]:
                    block = 32 // gcd(recipe.bits, 32)
                    if rows >= block:
                        rows -= rows % block
    if cause and name in required:
        raise InvalidRequest(f"cannot pack {name}: {cause}")
    return Selection(name, rows, original, converted, cause)


def decisions_for(source, recipe, options):
    """Validate the input inventory and identify every packable projection."""
    check(isinstance(source, SafeWeights) and not source.closed, "expected an open local checkpoint")
    check(isinstance(recipe, Recipe) and isinstance(options, Conversion), "invalid conversion policy")
    check(source.storage.strict, "conversion requires strict inventory validation")
    check(source.packing is None and source.scaling is None, "expected a dense checkpoint", InvalidModel)
    eligible = {spec.name: spec for spec in source.inventory if spec.quantizable and not spec.alias}
    required, omitted = set(options.only), set(options.exclude)
    invalid = (required | omitted) - eligible.keys()
    if invalid:
        raise InvalidRequest(f"unknown or ineligible projection {min(invalid)}")
    decisions = {name: _selection(source, spec, recipe, options, required, omitted)
                 for name, spec in eligible.items()}
    check(any(d.selected for d in decisions.values()), "no projections selected for packing")
    return decisions


def packed_shapes(recipe, name, shape):
    matrix = recipe.projection(*shape, prefix=name.removesuffix("weight"))
    for key, dimensions, allowed in matrix.components():
        dtype = "I32" if "I32" in allowed else recipe.scale_type
        yield key, dtype, dimensions


def export_layout(components, metadata, options, storage):
    records = (ExportTensor(item.name, item.name, item.dtype, item.shape) for item in components)
    try:
        return plan_exports(records, max_shard_bytes=options.max_shard_bytes,
                            metadata=metadata, limits=storage.limits())
    except CheckpointError as exc:
        raise ResourceLimit(f"checkpoint export infeasible: {exc}") from exc


def plan(source, recipe=Recipe(), options=Conversion()):
    """Plan a strict dense checkpoint. Payload sizes exclude file headers."""
    decisions = decisions_for(source, recipe, options)
    objects = []
    offset = 0
    source_bytes = 0
    used = set()

    def append(name, dtype, shape):
        nonlocal offset
        check(name not in used, f"duplicate output tensor {name}", InvalidModel)
        used.add(name)
        component = Component(name, dtype, shape, offset)
        check(component.size <= options.max_shard_bytes, f"{name} exceeds shard budget", ResourceLimit)
        objects.append(component)
        offset += component.size

    for name in source.encoded_names:
        original = source.encoded_info(name)
        source_bytes += original.nbytes
        decision = decisions.get(name)
        if decision is None or not decision.selected:
            append(name, original.dtype, original.shape)
            continue
        before = offset
        for part in packed_shapes(recipe, name, original.shape):
            append(*part)
        state(offset - before == decision.output_bytes, "inconsistent component size")
    check(len(objects) <= source.storage.tensor_limit, "output tensor count exceeds limit", ResourceLimit)
    check(offset <= source.storage.payload_limit, "output payload exceeds limit", ResourceLimit)
    export = export_layout(objects, source.metadata, options, source.storage)
    state(export.payload == offset, "inconsistent export size")
    return Plan(recipe, options, tuple(decisions.values()), tuple(objects), source_bytes, offset, export)
