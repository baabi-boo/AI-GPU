# SPDX-License-Identifier: Apache-2.0
"""Stream selected named model weights into paired, pinned U8 safetensors."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import tempfile

from aigpu_sdk.checkpoint import save_weights
from aigpu_sdk.extent import FileTensor
from aigpu_sdk.weights import WeightLimits, WeightStore, open_weights

from ..bundle import publish_new, read_file
from ..ir.tensor import Tensor
from ..ir.types import InvalidIR, MAX_ADDRESS, TensorType, integer
from .calibration import Report, calibrate
from .manifest import Budget, Catalog, Entry, Matrix, Plan, CATALOG, MAX_CATALOG
from .packing import Packed


def _destination(path):
    target = Path(path).absolute()
    if target.parent != target.parent.resolve(strict=True):
        raise InvalidIR("ambiguous destination path")
    if os.path.lexists(target):
        raise FileExistsError(target)
    return target


def _sdk(budget: Budget):
    return WeightLimits(max_payload=budget.max_bytes, max_read=budget.chunk_bytes)


class _Loss:
    """Bound report scratch even when a stream contains millions of one-row slabs."""

    def __init__(self, item: Matrix):
        self.maximum = item.search.metric == "max_abs"
        self.count = item.source.numel
        self.total = 0
        self.denominator = 1

    def add(self, mean: float, elements: int):
        if self.maximum:
            self.total = max(self.total, mean)
            return
        # Each FP64 mean has a power-of-two denominator. Combining the
        # numerators exactly preserves ordering between competing losses.
        term, denominator = mean.as_integer_ratio()
        common = max(self.denominator, denominator)
        self.total *= common // self.denominator
        self.total += term * elements * (common // denominator)
        self.denominator = common

    def result(self):
        return self.total if self.maximum else self.total / (self.count * self.denominator)


def _scan(source: WeightStore, item: Matrix, budget: Budget, *, streams=None):
    before, after = _Loss(item), _Loss(item)
    histogram = Counter()
    original = hashlib.sha256()
    values = hashlib.sha256()
    scales = hashlib.sha256()
    for rows, blocks in item.slabs(budget):
        spec = TensorType(blocks.shape, item.source.dtype)
        tensor = Tensor(spec, source.raw(item.name, rows=rows))
        original.update(tensor.data)
        calibrated = calibrate(tensor, blocks.format, blocks.axis, search=item.search,
                               max_work=budget.max_work)
        packed, report = calibrated.packed, calibrated.report
        if streams is not None:
            streams[0].write(packed.values.data)
            streams[1].write(packed.scales.data)
        values.update(packed.values.data)
        scales.update(packed.scales.data)
        histogram.update(dict(report.offsets))
        before.add(report.baseline, report.elements)
        after.add(report.loss, report.elements)
    elements = item.source.numel
    groups = item.blocks.scales.numel
    report = Report(item.search, elements, groups, groups-histogram[0],
                    before.result(), after.result(),
                    tuple(sorted(histogram.items())), None)
    return Entry(item, original.hexdigest(), values.hexdigest(), scales.hexdigest()), report


@dataclass(frozen=True, slots=True)
class Receipt:
    directory: Path
    catalog: Catalog
    reports: tuple[Report, ...]
    shards: tuple[str, ...]

    def describe(self):
        return {
            "directory": str(self.directory),
            "catalog_sha256": self.catalog.digest(),
            "packed_bytes": self.catalog.nbytes,
            "shards": self.shards,
            "calibration": {
                entry.matrix.name: report.describe()
                for entry, report in zip(self.catalog.entries, self.reports, strict=True)
            },
        }


def convert(source: WeightStore, path, requests, *, budget: Budget = Budget(),
            expected_catalog_sha256: str | None = None) -> Receipt:
    """Build, hash and verify the entire directory before a single publication rename."""
    plan = Plan.build(source, requests, budget=budget)
    destination = _destination(path)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        root = Path(tmp)
        stage = root / "checkpoint"
        files, entries, reports = {}, [], []
        for index, (item, expected) in enumerate(zip(plan.matrices, plan.source_digests, strict=True)):
            data, factors = root / f"v{index}", root / f"s{index}"
            with data.open("xb") as first, factors.open("xb") as second:
                entry, report = _scan(source, item, budget, streams=(first, second))
            if expected is not None and entry.source_sha256 != expected:
                raise InvalidIR(f"{item.name}: source digest mismatch")
            entries.append(entry)
            reports.append(report)
            files[item.keys.values] = FileTensor(data, "U8", item.blocks.values.shape,
                                                 expected_sha256=entry.values_sha256)
            files[item.keys.scales] = FileTensor(factors, "U8", item.blocks.scales.shape,
                                                 expected_sha256=entry.scales_sha256)
        catalog = Catalog(tuple(entries))
        if expected_catalog_sha256 is not None and catalog.digest() != expected_catalog_sha256:
            raise InvalidIR("repacked tensors differ from the expected catalog")
        receipt = save_weights(stage, files, metadata=catalog.metadata(),
                               max_shard_bytes=budget.shard_bytes, limits=_sdk(budget))
        publish_new(stage / CATALOG, catalog.encode())
        with Archive(stage, budget=budget, expected_sha256=catalog.digest()) as archive:
            archive.verify()
        _destination(destination)
        stage.rename(destination)
        return Receipt(destination, catalog, tuple(reports), tuple(s.filename for s in receipt.shards))


class Archive:
    """Open a metadata snapshot. Payload access rechecks shape, bit validity and digests."""

    def __init__(self, path, *, budget: Budget = Budget(), expected_sha256: str | None = None):
        if type(budget) is not Budget:
            raise InvalidIR("expected checkpoint resource bounds")
        self.directory = Path(path).absolute()
        self.budget = budget
        raw = read_file(self.directory / CATALOG, limit=MAX_CATALOG)
        self.catalog = Catalog.decode(raw, expected_sha256=expected_sha256)
        if self.catalog.nbytes > budget.max_bytes:
            raise InvalidIR("packed checkpoint exceeds max_bytes")
        self._store = open_weights(self.directory, limits=_sdk(budget))
        try:
            self._validate_headers()
        except BaseException:
            self.close()
            raise

    def _validate_headers(self):
        expected = self.catalog.metadata()
        count = 0
        for entry in self.catalog.entries:
            for name, spec in entry.matrix.planes:
                if name not in self._store:
                    raise InvalidIR(f"missing packed plane {name!r}")
                region = self._store.region(name)
                if region.shape != spec.shape or region.dtype != "U8":
                    raise InvalidIR(f"{name}: storage type or shape does not match catalog")
                if self._store.shard_metadata(name) != expected:
                    raise InvalidIR(f"{name}: checkpoint metadata differs from catalog digest")
                count += 1
        if count != len(self._store):
            raise InvalidIR("unexpected tensors in packed checkpoint")

    def _open(self):
        if self._store.closed:
            raise InvalidIR("packed checkpoint is closed")

    def close(self):
        self._store.close()

    def __enter__(self):
        self._open()
        return self

    def __exit__(self, *_):
        self.close()

    def _tiles(self, entry: Entry, *, unpack=False):
        # Keep the iterator private. No unverified prefix escapes to a caller.
        matrix = entry.matrix
        data = hashlib.sha256()
        factors = hashlib.sha256()
        for rows, blocks in matrix.slabs(self.budget, unpack=unpack):
            payload = self._store.raw(matrix.keys.values, rows=rows)
            scales = self._store.raw(matrix.keys.scales, rows=rows)
            data.update(payload)
            factors.update(scales)
            yield rows, Packed(blocks, Tensor(blocks.values, payload), Tensor(blocks.scales, scales))
        if data.hexdigest() != entry.values_sha256 or factors.hexdigest() != entry.scales_sha256:
            raise InvalidIR(f"{matrix.name}: packed payload digest mismatch")

    def load(self, name: str, *, max_bytes: int = 256 << 20) -> Packed:
        self._open()
        entry = self.catalog[name]
        blocks = entry.matrix.blocks
        if blocks.nbytes > integer(max_bytes, "read bytes", 1, MAX_ADDRESS):
            raise InvalidIR(f"{name}: packed tensor exceeds read budget")
        values = bytearray()
        factors = bytearray()
        for _, tile in self._tiles(entry):
            tile.check()
            values += tile.values.data
            factors += tile.scales.data
        return Packed(blocks, Tensor(blocks.values, bytes(values)), Tensor(blocks.scales, bytes(factors)))

    def verify(self, *, source: WeightStore | None = None):
        """Verify every byte. When provided, re-run scale search from the named source tensors."""
        self._open()
        entries = self.catalog.entries
        if source is not None:
            if source.closed:
                raise InvalidIR("cannot verify against a closed source")
            if sum(e.matrix.source.nbytes for e in entries) > self.budget.max_bytes:
                raise InvalidIR("verification source exceeds max_bytes")
            if sum(e.matrix.search.work(e.matrix.blocks) for e in entries) > self.budget.max_work:
                raise InvalidIR("verification exceeds max_work")
            for entry in entries:
                entry.matrix.verify_source(source)
        for entry in entries:
            entry.matrix.rows(self.budget)
        for entry in entries:
            item = entry.matrix
            original = hashlib.sha256()
            for rows, tile in self._tiles(entry):
                tile.check()
                if source is not None:
                    geometry = tile.blocks
                    tensor = Tensor(TensorType(geometry.shape, item.source.dtype), source.raw(item.name, rows=rows))
                    original.update(tensor.data)
                    converted = calibrate(tensor, geometry.format, geometry.axis, search=item.search,
                                          max_work=self.budget.max_work)
                    if converted.packed != tile:
                        raise InvalidIR(f"{item.name}: packed bytes differ from recomputation")
            if source is not None and original.hexdigest() != entry.source_sha256:
                raise InvalidIR(f"{item.name}: original source digest mismatch")
        return {
            "catalog_sha256": self.catalog.digest(),
            "verified_bytes": self.catalog.nbytes,
            "source_recomputed": source is not None,
            "tensors": len(entries),
        }

    def unpack(self, directory):
        """Write a new FP32 checkpoint preserving original tensor names and logical shapes."""
        self._open()
        destination = _destination(directory)
        items = self.catalog.entries
        if sum(e.matrix.decoded.nbytes for e in items) > self.budget.max_bytes:
            raise InvalidIR("decoded checkpoint exceeds max_bytes")
        for entry in items:
            if entry.matrix.decoded.nbytes > self.budget.shard_bytes:
                raise InvalidIR(f"{entry.matrix.name}: decoded tensor exceeds shard_bytes")
            entry.matrix.rows(self.budget, unpack=True)
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
            files = {}
            for i, entry in enumerate(items):
                path = Path(tmp) / f"fp32-{i}"
                digest = hashlib.sha256()
                with path.open("xb") as stream:
                    for _, tile in self._tiles(entry, unpack=True):
                        decoded = tile.unpack()
                        stream.write(decoded.data)
                        digest.update(decoded.data)
                files[entry.matrix.name] = FileTensor(path, "F32", entry.matrix.blocks.shape,
                                                      expected_sha256=digest.hexdigest())
            return save_weights(destination, files, limits=_sdk(self.budget),
                                metadata={"source_catalog_sha256": self.catalog.digest()},
                                max_shard_bytes=self.budget.shard_bytes)
