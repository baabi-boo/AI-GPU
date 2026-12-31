# SPDX-License-Identifier: Apache-2.0
"""Measure eligible projections and choose a checkpoint under a tensor payload cap."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

from ..errors import InvalidModel, ResourceLimit, check, integer, state
from ..parameters import SafeWeights, Storage
from .calibration import Calibration, fingerprint
from .conversion import _convert, _document, _storage
from .frontier import Frontier, Option, SearchLimits, frontier
from .plan import Component, Conversion, decisions_for, export_layout, packed_shapes
from .policy import Recipe
from .spool import FitReport, fit_projection, rejected


@dataclass(frozen=True, slots=True)
class Estimate:
    name: str
    dense_bytes: int
    packed_bytes: int
    required: bool
    penalty: float | None
    retained: str | None
    measurement: FitReport | None

    def describe(self):
        return {"name": self.name, "dense_bytes": self.dense_bytes, "packed_bytes": self.packed_bytes,
                "required": self.required, "penalty": self.penalty, "retained": self.retained,
                "fit": self.measurement.describe() if self.measurement else None}


@dataclass(frozen=True, slots=True)
class Allocation:
    """One mixed dense/packed layout with a replay check before publication."""

    source_sha256: str
    recipe: Recipe
    options: Conversion
    storage: Storage
    source_bytes: int
    budget: int
    output_bytes: int
    shards: int
    penalty: float
    measurements: tuple[FitReport, ...]
    calibration: Calibration | None = field(repr=False)
    missing: str

    def describe(self):
        return {
            "source_sha256": self.source_sha256,
            "source_bytes": self.source_bytes,
            "target_bytes": self.budget,
            "output_bytes": self.output_bytes,
            "shards": self.shards,
            "unused_bytes": self.budget - self.output_bytes,
            "saved_bytes": self.source_bytes - self.output_bytes,
            "penalty": self.penalty,
            "recipe": self.recipe.describe(),
            "projections": self.options.only,
            "calibrated": self.calibration is not None,
            "missing": self.missing,
        }

    def check_input(self, source, layout):
        # Calibration.energies has already verified the payload identity
        # when a profile supplied the weights used for this fit.
        identity = self.calibration.model if self.calibration is not None else fingerprint(source)
        check(identity == self.source_sha256, "allocation belongs to another checkpoint", InvalidModel)
        check(layout.source_bytes == self.source_bytes and layout.output_bytes == self.output_bytes
              and len(layout.export.shards) == self.shards
              and layout.output_bytes <= self.budget, "allocation payload mismatch", InvalidModel)
        expected = {fit.name for fit in self.measurements}
        check(len(expected) == len(self.measurements) and expected == {item.name for item in layout.selected},
              "allocation projection mismatch", InvalidModel)

    def check_reports(self, reports):
        expected = {fit.name: fit for fit in self.measurements}
        check(len(reports) == len(expected) and all(fit == expected.get(fit.name) for fit in reports),
              "allocation fit changed during publication", InvalidModel)

    def publish(self, source, destination):
        """Repeat only selected fits and verify before exposing the new directory."""
        return _convert(source, destination, self.recipe, options=self.options, storage=self.storage,
                        calibration=self.calibration, missing=self.missing, assignment=self)


@dataclass(frozen=True, slots=True)
class _Inventory:
    total: int
    capacity: int
    metadata: tuple[tuple[str, str], ...]
    entries: tuple[tuple[Component, tuple[Component, ...]], ...]

    def selected(self, names):
        for original, alternatives in self.entries:
            if original.name in names:
                yield from alternatives
            else:
                yield original


@dataclass(frozen=True, slots=True)
class Survey:
    source_sha256: str
    recipe: Recipe
    options: Conversion
    storage: Storage
    source_bytes: int
    estimates: tuple[Estimate, ...]
    curve: Frontier
    _inventory: _Inventory = field(repr=False)
    calibration: Calibration | None = field(repr=False)
    missing: str

    @property
    def minimum_bytes(self):
        return self.source_bytes - self.curve.max_savings

    def describe(self, *, details=False):
        result = {
            "source_sha256": self.source_sha256,
            "recipe": self.recipe.describe(),
            "source_bytes": self.source_bytes,
            "minimum_bytes": self.minimum_bytes,
            "eligible": len(self.curve.options),
            "retained": len(self.estimates) - len(self.curve.options),
            "mandatory": sum(item.required for item in self.curve.options),
            "maximum_count": self.curve.max_count,
            "configurations": len(self.curve),
            "peak_states": self.curve.peak_states,
            "transitions": self.curve.transitions,
        }
        if details:
            result["estimates"] = [item.describe() for item in self.estimates]
        return result

    def allocate(self, budget):
        """Select one byte-saving configuration from the measured frontier."""
        budget = integer(budget, "target bytes", 1)
        check(budget < self.source_bytes, "target must be smaller than the dense payload")
        capacity = self.options.max_shard_bytes * self.storage.limits().max_shards
        choice = self.curve.choose(self.source_bytes - min(capacity, budget))
        keys = set(choice.names)
        export = export_layout(self._inventory.selected(keys), dict(self._inventory.metadata),
                               self.options, self.storage)
        state(export.payload == self.source_bytes - choice.saved_bytes, "allocated payload mismatch")
        measurements = tuple(estimate.measurement for estimate in self.estimates if estimate.name in keys)
        state(all(fit is not None for fit in measurements), "selected projection lacks a measurement")
        return Allocation(self.source_sha256, self.recipe, replace(self.options, only=choice.names),
                          self.storage, self.source_bytes, budget, export.payload, len(export.shards),
                          choice.penalty, measurements, self.calibration, self.missing)


def _inventory(source, recipe, options, decisions):
    """Check shard feasibility and count physical names before any matrix fit."""
    names = tuple(source.encoded_names)
    total = extra = 0
    entries = []
    for name in names:
        original = source.encoded_info(name)
        dense = Component(name, original.dtype, original.shape, 0)
        total += original.nbytes
        selection = decisions.get(name)
        if selection is None or not selection.selected:
            check(original.nbytes <= options.max_shard_bytes, f"retained {name} exceeds shard budget", ResourceLimit)
            entries.append((dense, ()))
            continue
        parts = tuple(Component(*part, 0) for part in packed_shapes(recipe, name, original.shape))
        entries.append((dense, parts))
        check(all(part.size <= options.max_shard_bytes for part in parts),
              f"packed {name} exceeds shard budget", ResourceLimit)
        state(not extra or extra == len(parts) - 1, "nonuniform packed component count")
        extra = len(parts) - 1
    state(extra > 0, "no physical components for packing")
    return _Inventory(total, (source.storage.tensor_limit - len(names)) // extra,
                      tuple(sorted(source.metadata.items())), tuple(entries))


def _estimate(source, recipe, policy, selection, energy, observed):
    name = selection.name
    original, packed = selection.source_bytes, selection.output_bytes
    required = original > policy.max_shard_bytes
    if not selection.selected:
        return Estimate(name, original, packed, False, None, selection.reason, None)
    fit = fit_projection(source, selection, recipe, energy)
    if not observed and energy is not None:
        fit = replace(fit, calibrated=False)
    reason = rejected(fit, policy)
    if reason is not None:
        check(not required, f"cannot retain oversized projection: {reason}", ResourceLimit)
        return Estimate(name, original, packed, False, None, reason, fit)
    # Error.weighted is measured against energy normalized by its peak.
    # Undo that normalization so penalties are comparable across layers.
    penalty = fit.error.squared if energy is None else fit.error.weighted * float(energy.max())
    return Estimate(name, original, packed, required, penalty, None, fit)


def survey(source, recipe=Recipe(), *, options=Conversion(), storage=Storage(),
           calibration=None, missing="error", max_count=None, limits=SearchLimits()):
    """Fit all eligible projections without writing converted data.

    Each option packs a complete logical matrix with the common recipe.
    A per-projection error limit can rule out a packed alternative. In that
    case the original matrix stays dense if the shard limit permits it.
    """
    check(isinstance(recipe, Recipe), "expected a compression recipe")
    check(isinstance(options, Conversion) and not options.only and not options.allow_growth,
          "byte allocation cannot use explicit --only or --allow-growth")
    check(isinstance(limits, SearchLimits), "expected search limits")
    check(calibration is None or isinstance(calibration, Calibration), "invalid calibration profile")
    check(calibration is not None or (not recipe.reorder and missing == "error"),
          "reordering and missing-channel options require a calibration profile")
    storage = _storage(storage)
    root = Path(source)
    with SafeWeights.open(root, config=_document(root), storage=storage) as weights:
        decisions = decisions_for(weights, recipe, options)
        selected = [item for item in decisions.values() if item.selected]
        check(len(selected) <= limits.items, "too many projections to survey", ResourceLimit)
        inventory = _inventory(weights, recipe, options, decisions)
        total, capacity = inventory.total, inventory.capacity
        if max_count is not None:
            capacity = min(capacity, integer(max_count, "maximum packed matrices"))
        check(capacity > 0, "no room for packed components", ResourceLimit)
        if calibration is None:
            identity = fingerprint(weights)
            values = {}
            profile = {}
        else:
            values = calibration.values_for(weights, selected, missing=missing)
            identity = calibration.model
            profile = calibration.projections
        estimates = []
        choices = []
        for item in decisions.values():
            key = item.name
            estimate = _estimate(weights, recipe, options, item, values.get(key),
                                 key in profile and profile[key].seen)
            estimates.append(estimate)
            if estimate.penalty is not None:
                choices.append(Option(key, item.source_bytes - item.output_bytes,
                                      estimate.penalty, estimate.required))
        curve = frontier(choices, max_count=capacity, limits=limits)
        smallest = curve.choose(curve.max_savings)
        export_layout(inventory.selected(set(smallest.names)), weights.metadata, options, storage)
        return Survey(identity, recipe, options, storage, total, tuple(estimates), curve,
                      inventory, calibration, missing)
