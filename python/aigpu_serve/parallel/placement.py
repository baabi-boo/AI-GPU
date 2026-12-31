# SPDX-License-Identifier: Apache-2.0
"""Reproducible decoder partitions, checkpoint slices and rank memory budgets."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from types import MappingProxyType

from ..config import ModelConfig
from ..errors import InvalidModel, ResourceLimit, boolean, check, integer, state
from ..geometry import Geometry
from ..inventory import EMBEDDINGS, HEAD, Inventory, Weight
from .mesh import (Interval, Mesh, balance_stages, bounded, distribute_experts,
                   explicit_stages, partition)


@dataclass(frozen=True, slots=True)
class Stage:
    index: int
    layers: Interval
    expanded_bytes: int
    kv_bytes: int
    estimated_cost: int

    @property
    def resident_bytes(self):
        return self.expanded_bytes + self.kv_bytes


@dataclass(frozen=True, slots=True)
class WeightSlice:
    name: str
    source: str
    rank: int
    shape: tuple[int, ...]
    axis: int | None
    extent: Interval | None

    def __post_init__(self):
        if self.axis is None:
            check(self.extent is None, "whole weights have no shard extent")
        else:
            check(isinstance(self.extent, Interval) and len(self.extent) > 0,
                  "invalid weight shard")
            check(0 <= self.axis < len(self.shape) and self.extent.stop <= self.shape[self.axis],
                  "shard escapes weight")

    @property
    def region(self):
        if self.axis is None:
            return (slice(None),) * len(self.shape)
        return tuple(self.extent.slice if axis == self.axis else slice(None)
                     for axis in range(len(self.shape)))

    @property
    def local_shape(self):
        return tuple(len(self.extent) if index == self.axis else dim
                     for index, dim in enumerate(self.shape))

    @property
    def elements(self):
        total = 1
        for size in self.local_shape:
            total *= size
        return total

    @property
    def expanded_bytes(self):
        return self.elements * 4


@dataclass(frozen=True, slots=True)
class Resident:
    rank: int
    stage: int
    owner: int
    lane: int
    weight_slices: int
    expanded_bytes: int
    kv_bytes: int

    @property
    def total_bytes(self):
        return self.expanded_bytes + self.kv_bytes

    def as_record(self):
        return {**asdict(self), "total_bytes": self.total_bytes}


def _axis(weight):
    name = weight.name
    reducing = name.endswith((".down_proj.weight", ".o_proj.weight"))
    if reducing:
        return 1
    if weight.kind == "norm" or name.endswith((".down_proj.bias", ".o_proj.bias")):
        return None
    if weight.kind == "router" or name.endswith("e_score_correction_bias"):
        return None
    return 0


def _owner_table(config, mesh, history):
    if history is not None:
        check(isinstance(history, dict), "expert history must map layer IDs to counts")
        for index in history:
            number = integer(index, "history layer", 0, config.layers - 1)
            check(config.uses_experts(number), "history for a dense layer")
    result = {}
    for layer in range(config.layers):
        if config.uses_experts(layer):
            count = config.mixture.experts
            if history is not None and layer in history:
                costs = bounded(history[layer], "expert counts", count, minimum=count)
            else:
                costs = (1,) * count
            result[layer] = distribute_experts(costs, mesh.expert)
    return MappingProxyType(result)


class Layout:
    """A single source of truth for layer placement and weight ownership.

    The first expert group for a stage executes attention and shared
    weights. Other expert owners hold their routed experts only. The
    serving cache is logically owned by each stage coordinator and stays
    in one host arena across the whole forward transaction.
    """

    def __init__(self, config, mesh, geometry, *, pages, stage_lengths=None,
                 layer_costs=None, history=None, inventory=None, per_rank_limit=None, latent_cache=False):
        check(isinstance(config, ModelConfig), "expected a model configuration")
        check(isinstance(mesh, Mesh), "expected a decoder mesh")
        check(isinstance(geometry, Geometry) and geometry.layers == config.layers,
              "KV geometry does not match layer count")
        self.config = config
        self.mesh = mesh.validate(config)
        self.geometry = geometry
        self.latent_cache = boolean(latent_cache, "latent cache")
        expected = config.geometry(page_size=geometry.page_size, dtype=geometry.dtype,
                                   latent_cache=self.latent_cache)
        check(geometry == expected, "KV shape does not match the selected attention format")
        self.pages = integer(pages, "physical pages", 1, 1 << 20)
        self.inventory = Inventory(config) if inventory is None else inventory
        check(isinstance(self.inventory, Inventory) and self.inventory.config == config,
              "wrong inventory for decoder layout", InvalidModel)
        self.owners = _owner_table(config, mesh, history)
        self.kv_per_layer = geometry.resident(self.pages) // config.layers
        self.stages = self._split(stage_lengths, layer_costs)
        self._layer_owner = tuple(stage.index for stage in self.stages for _ in range(len(stage.layers)))
        self._residency = self._assign()
        if per_rank_limit is not None:
            limit = integer(per_rank_limit, "rank memory capacity", 1)
            for record in self.residency:
                check(record.total_bytes <= limit,
                      f"rank {record.rank} needs {record.total_bytes} expanded resident bytes",
                      ResourceLimit)

    def _split(self, lengths, costs):
        check(lengths is None or costs is None, "set either stage lengths or layer costs")
        config = self.config
        sizes = [0] * config.layers
        for spec in self.inventory:
            if spec.layer is None:
                index = 0 if spec.name == EMBEDDINGS else config.layers - 1
                if spec.alias and self.mesh.pipeline == 1:
                    continue
            else:
                index = spec.layer
            sizes[index] += spec.expanded_bytes
        if costs is None:
            weights = tuple(size + self.kv_per_layer for size in sizes)
        else:
            counts = bounded(costs, "layer costs", config.layers, minimum=config.layers)
            weights = tuple(integer(cost, "layer cost") for cost in counts)
        if lengths is not None:
            spans = explicit_stages(lengths, config.layers, self.mesh.pipeline)
        else:
            spans = balance_stages(weights, self.mesh.pipeline)
        return tuple(Stage(index, span, sum(sizes[span.slice]), len(span) * self.kv_per_layer,
                           sum(weights[span.slice])) for index, span in enumerate(spans))

    def stage(self, layer):
        index = integer(layer, "layer", 0, self.config.layers - 1)
        return self._layer_owner[index]

    def group(self, spec):
        check(isinstance(spec, Weight) and self.inventory[spec.name] == spec, "foreign weight")
        if spec.layer is None:
            stage = 0 if spec.name == EMBEDDINGS else self.mesh.pipeline - 1
        else:
            stage = self.stage(spec.layer)
        owner = 0 if spec.expert is None else self.owners[spec.layer][spec.expert]
        return self.mesh.tensors(stage, owner)

    def slices(self, name):
        """Return ordered nonempty model fragments, including a tied LM head."""
        weight = self.inventory[name]
        group = self.group(weight)
        source = self.inventory.canonical(name)
        axis = _axis(weight)
        if self.latent_cache and name.endswith(".kv_b_proj.weight"):
            # The compressed backend consumes this projection inside the
            # paged operator on the stage coordinator.
            axis = None
        if axis is None:
            return (WeightSlice(name, source, group.world(0), weight.shape, None, None),)
        regions = partition(weight.shape[axis], len(group))
        return tuple(WeightSlice(name, source, rank, weight.shape, axis, span)
                     for rank, span in zip(group.ranks, regions) if span)

    def local(self, rank):
        """Iterate a single rank without retaining a world-size manifest."""
        index = integer(rank, "rank", 0, self.mesh.size - 1)
        position = self.mesh.locate(index)
        for spec in self.inventory:
            if self._shared(spec):
                continue
            if spec.layer is not None and self._layer_owner[spec.layer] != position.stage:
                continue
            if spec.expert is not None and self.owners[spec.layer][spec.expert] != position.owner:
                continue
            for shard in self.slices(spec.name):
                if shard.rank == index:
                    yield shard

    def _shared(self, spec):
        return spec.name == HEAD and spec.alias is not None and self.mesh.pipeline == 1

    def _assign(self):
        totals, slices, cache = Counter(), Counter(), Counter()
        for stage in self.stages:
            cache[self.mesh.rank(stage.index)] = stage.kv_bytes
        for spec in self.inventory:
            if self._shared(spec):
                continue
            count = 0
            for shard in self.slices(spec.name):
                totals[shard.rank] += shard.expanded_bytes
                slices[shard.rank] += 1
                count += shard.elements
            state(count == spec.elements, "weight slice inventory is incomplete")
        result = []
        for rank in range(self.mesh.size):
            coords = self.mesh.locate(rank)
            result.append(Resident(rank, coords.stage, coords.owner, coords.lane, slices[rank],
                                   totals[rank], cache[rank]))
        for stage in self.stages:
            amount = sum(item.total_bytes for item in result if item.stage == stage.index)
            state(amount == stage.resident_bytes, "rank and stage memory estimates disagree")
        return tuple(result)

    @property
    def residency(self):
        return self._residency

    @property
    def peak_bytes(self):
        return max(rank.total_bytes for rank in self.residency)

    def as_record(self, *, include_placement=False):
        result = {
            "mesh": self.mesh.as_record(),
            "kv_geometry": self.geometry.as_record(),
            "latent_cache": self.latent_cache,
            "pages": self.pages,
            "stages": [asdict(item) for item in self.stages],
            "ranks": [item.as_record() for item in self.residency],
            "largest_rank_bytes": self.peak_bytes,
            "total_weight_bytes": sum(rank.expanded_bytes for rank in self.residency),
            "total_kv_bytes": self.geometry.resident(self.pages),
            "tied_cross_stage_copy": self.config.tied and self.mesh.pipeline > 1,
            "expert_counts": {str(k): [v.count(r) for r in range(self.mesh.expert)]
                              for k, v in self.owners.items()},
        }
        if include_placement:
            result["expert_owners"] = {str(k): v for k, v in self.owners.items()}
        return result
