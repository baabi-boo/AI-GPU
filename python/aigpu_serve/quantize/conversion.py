# SPDX-License-Identifier: Apache-2.0
"""Plan, stage, verify and publish a new packed checkpoint directory."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from aigpu_sdk.checkpoint import CheckpointReceipt, save_weights

from ..config import read_object
from ..errors import InvalidModel, ResourceLimit, check, state
from ..parameters import SafeWeights, Storage
from .calibration import Calibration
from .plan import Conversion, Plan, plan
from .policy import Recipe
from .spool import FitReport, spool


def _json(record):
    return (json.dumps(record, indent=2, sort_keys=True, allow_nan=False, ensure_ascii=True) + "\n").encode("utf-8")


def _document(directory):
    raw = read_object(directory / "config.json")
    check(raw.get("quantization_config") is None, "only dense checkpoint inputs can be converted", InvalidModel)
    return raw


def _storage(storage):
    check(isinstance(storage, Storage) and storage.strict, "expected strict storage policy")
    return replace(storage, cache_bytes=0)


def preview(source, recipe=Recipe(), *, options=Conversion(), storage=Storage()):
    """Inspect sizes and names without quantizing or allocating a spool."""
    directory = Path(source)
    raw = _document(directory)
    with SafeWeights.open(directory, config=raw, storage=_storage(storage)) as weights:
        return plan(weights, recipe, options)


def _check_energy(layout, values):
    expected = {item.name for item in layout.selected}
    if values is None:
        values = {}
    check(isinstance(values, Mapping), "expected a name-to-energy mapping")
    check(all(isinstance(key, str) and key in expected for key in values),
          "energy supplied for an unselected projection")
    if layout.recipe.reorder:
        check(set(values) == expected, "reordering requires energy for every selected projection")
    check(all(isinstance(value, np.ndarray) for value in values.values()), "invalid calibration value")
    return values


def _decoded_hash(weights, name):
    digest = hashlib.sha256()
    for _, data in weights.tiles(name):
        digest.update(data.astype("<f4", copy=False).tobytes())
    return digest.hexdigest()


@dataclass(frozen=True, slots=True)
class Published:
    layout: Plan
    weights: CheckpointReceipt
    storage: Storage
    config_sha256: str
    reports: tuple[FitReport, ...]

    def describe(self):
        return {
            "layout": self.layout.describe(),
            "config_sha256": self.config_sha256,
            "shards": len(self.weights.shards),
            "tensors": len(self.weights.digests),
            "fits": [item.describe() for item in self.reports],
        }

    def verify(self):
        """Reread physical data, then reconstruct every fitted matrix independently."""
        directory = self.weights.path
        self.weights.verify(limits=self.storage.limits())
        with (directory / "config.json").open("rb") as file:
            content = file.read((1 << 20) + 1)
        check(hashlib.sha256(content).hexdigest() == self.config_sha256, "changed model configuration", InvalidModel)
        with SafeWeights.open(directory, storage=self.storage) as decoded:
            check(decoded.packing == self.layout.recipe.packing and
                  set(decoded.packed_names) == {item.name for item in self.reports},
                  "packed checkpoint inventory changed", InvalidModel)
            expected = {item.name: item.decoded_sha256 for item in self.reports}
            for spec in decoded.inventory:
                if spec.alias:
                    continue
                if spec.name in expected:
                    check(_decoded_hash(decoded, spec.name) == expected[spec.name],
                          f"decoded bytes differ for {spec.name}", InvalidModel)
                else:
                    for _ in decoded.tiles(spec.name):
                        pass
            return decoded.stats()


def _new_destination(destination):
    if os.path.lexists(destination):
        raise FileExistsError(destination)
    check(destination.parent.is_dir() and destination.parent.resolve(strict=True) == destination.parent,
          "expected an unambiguous destination parent")


def convert(source, destination, recipe=Recipe(), *, options=Conversion(), storage=Storage(), energy=None,
            calibration=None, missing="error"):
    """Convert strict dense storage into a new, verified directory on the same filesystem.

    The destination must be new. Use a private, trusted parent directory,
    with no concurrent writers to either path. The source, staged payload
    and destination may each be larger than resident memory.
    """
    return _convert(source, destination, recipe, options=options, storage=storage, energy=energy,
                    calibration=calibration, missing=missing)


def _convert(source, destination, recipe, *, options, storage, calibration, missing, energy=None,
             assignment=None):
    origin = Path(source)
    target = Path(destination).absolute()
    _new_destination(target)
    storage = _storage(storage)
    raw = _document(origin)
    with SafeWeights.open(origin, config=raw, storage=storage) as weights:
        layout = plan(weights, recipe, options)
        if calibration is not None:
            check(isinstance(calibration, Calibration) and energy is None,
                  "supply a calibration profile or explicit energy, not both")
            energy = calibration.energies(weights, layout, missing=missing)
        else:
            check(missing == "error", "inactive projection policy requires a calibration profile")
        if assignment is not None:
            assignment.check_input(weights, layout)
        energies = _check_energy(layout, energy)
        config = _json({**raw, "quantization_config": recipe.metadata()})
        check(len(config) <= 1 << 20, "converted configuration exceeds size limit", ResourceLimit)
        with TemporaryDirectory(dir=target.parent, prefix=".aigpu-pack-") as scratch:
            root = Path(scratch)
            tensors, reports = spool(weights, layout, energies, root / "data")
            if calibration is not None and missing == "uniform":
                table = calibration.projections
                reports = tuple(replace(item, calibrated=table[item.name].seen) for item in reports)
            if assignment is not None:
                assignment.check_reports(reports)
            staged = root / "model"
            receipt = save_weights(staged, tensors, metadata=weights.metadata,
                                   max_shard_bytes=options.max_shard_bytes,
                                   chunk_bytes=storage.chunk_bytes, limits=storage.limits())
            state(receipt.shards == layout.export.shards, "exported shards differ from the conversion plan")
            (staged / "config.json").write_bytes(config)
            result = Published(layout, receipt, storage, hashlib.sha256(config).hexdigest(), reports)
            result.verify()
            check(_document(origin) == raw, "source configuration changed during conversion", InvalidModel)
            _new_destination(target)
            staged.rename(target)
            return replace(result, weights=replace(receipt, path=target))
