# SPDX-License-Identifier: Apache-2.0
"""Local safetensors weight access with an explicit decoded row cache."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from aigpu_sdk.safetensors_io import SafetensorsError
from aigpu_sdk.weights import WeightLimits, open_weights

from .config import ModelConfig, read_object
from .errors import (Closed, InvalidModel, NumericalError, ResourceLimit,
                     array, boolean, check, integer, readonly, state)
from .geometry import ceil_div
from .inventory import BlockScale, Inventory
from .lowbit import Packing, decode, resolve


@dataclass(frozen=True, slots=True)
class Storage:
    """Buffer budgets for a serialized host decoder."""

    cache_bytes: int = 1 << 28
    chunk_bytes: int = 8 << 20
    payload_limit: int = 1 << 40
    output_bytes: int = 1 << 28
    tensor_limit: int = 1_000_000
    strict: bool = True

    def __post_init__(self):
        for key in ("cache_bytes", "chunk_bytes", "payload_limit", "output_bytes", "tensor_limit"):
            lo = 0 if key == "cache_bytes" else 1
            object.__setattr__(self, key, integer(getattr(self, key), key, lo))
        boolean(self.strict, "strict")

    def limits(self):
        return WeightLimits(max_payload=self.payload_limit, max_read=self.chunk_bytes,
                            max_tensors=self.tensor_limit)


@dataclass(frozen=True, slots=True)
class WeightStats:
    reads: int
    encoded_bytes: int
    decoded_bytes: int
    hits: int
    evictions: int
    largest_read: int
    resident_bytes: int
    peak_bytes: int


class ParameterSource:
    """Adapter shared by on-disk and in-memory parameters."""

    def __init__(self, config, storage):
        check(isinstance(storage, Storage), "expected weight storage budgets")
        self.config = config
        self.inventory = Inventory(config)
        self.storage = storage
        self._closed = False
        self._reads = self._encoded = self._decoded = 0
        self._hits = self._evictions = self._largest = 0
        self._resident = self._peak = 0
        self._cache = OrderedDict()
        self.manifest = self.inventory.summarize()
        check(len(self.inventory) <= storage.tensor_limit, "tensor budget exceeded", ResourceLimit)
        check(self.manifest.largest_row <= storage.chunk_bytes, "one weight row exceeds read budget",
              ResourceLimit)
        for item in self.inventory:
            if len(item.shape) == 1:
                check(item.expanded_bytes <= storage.chunk_bytes,
                      f"vector {item.name} exceeds read budget", ResourceLimit)

    def _ensure(self):
        check(not self._closed, "parameter source closed", Closed)

    @property
    def closed(self):
        return self._closed

    def __contains__(self, name):
        return name in self.inventory.specs

    def for_rows(self, rows):
        """All rows share a projection unless the caller supplies a routed view."""
        return self

    def stats(self):
        return WeightStats(self._reads, self._encoded, self._decoded, self._hits, self._evictions,
                           self._largest, self._resident, self._peak)

    def _load(self, spec, start, stop):
        raise NotImplementedError

    def _read(self, spec, start, stop):
        self._ensure()
        key = spec.name, start, stop
        found = self._cache.get(key)
        if found is not None:
            self._hits += 1
            self._cache.move_to_end(key)
            return found
        size = (stop - start) * spec.row_bytes
        check(size <= self.storage.chunk_bytes, "decoded weight slice too large", ResourceLimit)
        if size <= self.storage.cache_bytes:
            while self._resident + size > self.storage.cache_bytes:
                _, victim = self._cache.popitem(last=False)
                self._resident -= victim.nbytes
                self._evictions += 1
        value = self._load(spec, start, stop)
        shape = (stop - start, *spec.shape[1:])
        array(value, shape, spec.name, exact_dtype=np.float32)
        value = readonly(value)
        self._reads += 1
        self._decoded += size
        self._largest = max(self._largest, size)
        if size <= self.storage.cache_bytes:
            self._cache[key] = value
            self._resident += size
            self._peak = max(self._peak, self._resident)
        return value

    def _spec(self, name):
        return self.inventory[self.inventory.canonical(name)]

    def get(self, name):
        """Borrow one contiguous tensor small enough for a single read."""
        spec = self._spec(name)
        return self._read(spec, 0, spec.shape[0])

    def tile_rows(self, name):
        spec = self._spec(name)
        return min(spec.shape[0], self.storage.chunk_bytes // spec.row_bytes)

    def tiles(self, name, start=0, stop=None):
        """Yield (row offset, values) for an exact half-open output range."""
        self._ensure()
        spec = self._spec(name)
        chunk = self.tile_rows(name)
        start = integer(start, "weight start", 0, spec.shape[0])
        stop = spec.shape[0] if stop is None else integer(stop, "weight stop", start, spec.shape[0])
        while start < stop:
            end = min(stop, start + chunk)
            yield start, self._read(spec, start, end)
            start = end

    def _allocate(self, rows, columns, purpose):
        size = rows * columns * 4
        check(size <= self.storage.output_bytes, f"{purpose} needs {size} bytes", ResourceLimit)
        return np.empty((rows, columns), dtype=np.float32)

    def gather(self, name, ids):
        """Look up embeddings, sorting by row tile without duplicating checkpoint reads."""
        self._ensure()
        spec = self._spec(name)
        check(len(spec.shape) == 2, "gather expects a matrix")
        keys = np.asarray(ids)
        check(keys.ndim == 1 and keys.dtype.kind in "iu" and
              np.all(keys >= 0) and np.all(keys < spec.shape[0]), "invalid embedding IDs")
        out = self._allocate(len(keys), spec.shape[1], "embeddings")
        if not len(keys):
            return out
        keys = keys.astype(np.int64, copy=False)
        chunk = self.tile_rows(name)
        order = np.argsort(keys, kind="stable")
        blocks = keys[order] // chunk
        for indices in np.split(order, np.flatnonzero(np.diff(blocks)) + 1):
            start = int(keys[indices[0]]) // chunk * chunk
            end = min(start + chunk, spec.shape[0])
            data = self._read(spec, start, end)
            out[indices] = data[keys[indices] - start]
        return out

    def linear(self, prefix, x, *, start=0, stop=None):
        """Apply an output-major affine projection in bounded weight tiles."""
        self._ensure()
        name = prefix + ".weight"
        spec = self._spec(name)
        check(len(spec.shape) == 2, f"expected linear weight at {prefix}", InvalidModel)
        check(isinstance(x, np.ndarray) and x.ndim == 2, "expected rank-two activations")
        array(x, (x.shape[0], spec.shape[1]), "linear activations", exact_dtype=np.float32)
        start = integer(start, "output channel", 0, spec.shape[0])
        stop = spec.shape[0] if stop is None else integer(stop, "output stop", start, spec.shape[0])
        result = self._allocate(len(x), stop - start, "linear output")
        if not len(x) or stop == start:
            return result
        bias_name = prefix + ".bias"
        bias = self.get(bias_name) if bias_name in self else None
        with np.errstate(over="ignore", invalid="ignore"):
            for offset, weight in self.tiles(name, start, stop):
                section = result[:, offset - start:offset - start + len(weight)]
                np.matmul(x, weight.T, out=section)
                if bias is not None:
                    section += bias[offset:offset + len(weight)]
                check(np.isfinite(section).all(), f"overflow in {prefix}", NumericalError)
        return result

    def audit(self, *, scan=False):
        self._ensure()
        if scan:
            for spec in self.inventory:
                if not spec.alias:
                    for _, data in self.tiles(spec.name):
                        state(not data.flags.writeable, "mutable weight tile")
        state(self._resident == sum(tile.nbytes for tile in self._cache.values()), "weight ledger mismatch")
        state(self._peak <= self.storage.cache_bytes, "weight cache over budget")
        return self.stats()

    def evict(self):
        self._cache.clear()
        self._resident = 0

    def close(self):
        self.evict()
        self._closed = True

    def __enter__(self):
        self._ensure()
        return self

    def __exit__(self, kind, exc, traceback):
        self.close()


class ArrayWeights(ParameterSource):
    """Snapshot an in-memory FP16/FP32 parameter map without framework dependencies."""

    def __init__(self, config, values, *, storage=Storage()):
        super().__init__(config, storage)
        self._arrays = {}
        if storage.strict:
            unexpected = set(values) - set(self.inventory.specs)
            check(not unexpected, "unexpected in-memory parameters", InvalidModel)
        check(self.manifest.expanded_bytes <= storage.payload_limit,
              "in-memory parameter budget exceeded", ResourceLimit)
        for spec in self.inventory:
            if spec.alias:
                if spec.name in values:
                    check(np.array_equal(values[spec.name], self._arrays[spec.alias]),
                          f"tied parameters differ: {spec.name}", InvalidModel)
                continue
            check(spec.name in values, f"missing in-memory parameter {spec.name}", InvalidModel)
            data = values[spec.name]
            check(isinstance(data, np.ndarray) and data.dtype in (np.float16, np.float32)
                  and data.shape == spec.shape, f"invalid parameter {spec.name}", InvalidModel)
            check(np.isfinite(data).all(), f"nonfinite weight {spec.name}", NumericalError)
            self._arrays[spec.name] = readonly(data.astype(np.float32, order="C", copy=True))

    def _load(self, spec, start, stop):
        return self._arrays[spec.name][start:stop]

    def close(self):
        super().close()
        self._arrays.clear()


class SafeWeights(ParameterSource):
    """Local safetensors with ordered HF shards, E4M3FN or packed affine projections."""

    def __init__(self, store, config, storage, scaling, packing=None):
        super().__init__(config, storage)
        self._store = store
        self.scaling = scaling
        self.packing = packing
        self._packed = resolve(self.inventory, store, packing)
        self.manifest = self.inventory.verify(store, scaling=scaling, strict=storage.strict, packed=self._packed)
        self._scaled = frozenset(self.manifest.scaled)
        for name, tied in self.inventory.aliases.items():
            if name in store:
                self._check_alias(name, tied)

    def _check_alias(self, name, target):
        spec = self.inventory[name]
        check(self._store.info(name).dtype == self._store.info(target).dtype,
              "tied weights have different dtypes", InvalidModel)
        step = self.tile_rows(name)
        for start in range(0, spec.shape[0], step):
            stop = min(spec.shape[0], start + step)
            a = self._store.raw(name, rows=(start, stop))
            b = self._store.raw(target, rows=(start, stop))
            check(a == b, "tied embedding and output head disagree", InvalidModel)

    @classmethod
    def open(cls, path, *, config=None, storage=Storage(), micro_context=None):
        """Read trusted local data only. Never import code from a checkpoint."""
        check(isinstance(storage, Storage), "expected storage configuration")
        directory = Path(path)
        if not directory.is_dir():
            directory = directory.parent
        try:
            store = open_weights(path, limits=storage.limits())
        except (OSError, SafetensorsError, ValueError) as exc:
            raise InvalidModel(f"cannot open checkpoint: {exc}") from exc
        try:
            scaling = None
            packing = None
            if config is None:
                if micro_context is not None:
                    config = ModelConfig.micro(store.metadata, context=micro_context)
                else:
                    config = read_object(directory / "config.json")
            if isinstance(config, dict):
                packing = Packing.parse(config)
                if packing is None:
                    scaling = BlockScale.parse(config)
                config = ModelConfig.from_dict(config)
            check(isinstance(config, ModelConfig), "invalid model configuration", InvalidModel)
            return cls(store, config, storage, scaling, packing)
        except (SafetensorsError, OSError) as exc:
            store.close()
            raise InvalidModel(f"checkpoint validation failed: {exc}") from exc
        except BaseException:
            store.close()
            raise

    @property
    def shards(self):
        return self._store.shards

    @property
    def metadata(self):
        return self._store.metadata

    @property
    def packed_names(self):
        return tuple(self._packed)

    @property
    def encoded_names(self):
        """Physical keys including dense aliases and optional rotary tables."""
        self._ensure()
        return self._store.keys()

    def encoded_info(self, name):
        self._ensure()
        return self._store.info(name)

    def encoded_chunks(self, name):
        """Copy the original representation without a floating-point round trip."""
        self._ensure()
        yield from self._store.chunks(name, chunk_bytes=self.storage.chunk_bytes)

    def _columns(self, name, start, stop):
        window = start, stop
        info = self._store.matrix_region(name, columns=window)
        value = self._store.matrix_array(name, columns=window)
        self._encoded += info.nbytes
        return value

    def _index_vector(self, name):
        value = self._store.array(name)
        self._encoded += self._store.info(name).nbytes
        return value

    def _decode(self, name, start, stop):
        try:
            region = self._store.region(name, rows=(start, stop))
            raw = self._store.array(name, rows=(start, stop))
        except (SafetensorsError, OSError) as exc:
            raise InvalidModel(f"reading tensor {name}: {exc}") from exc
        self._encoded += region.nbytes
        return raw.astype(np.float32, copy=False)

    def _scale(self, spec, data, start, stop):
        name = spec.name + "_scale_inv"
        height = self.scaling.rows
        width = self.scaling.columns
        group = start // height
        scales = self._decode(name, group, ceil_div(stop, height))
        check(np.isfinite(scales).all() and np.all(scales > 0), f"invalid FP8 scales for {name}", InvalidModel)
        with np.errstate(over="ignore", invalid="ignore"):
            for index, row in enumerate(scales):
                first = max(0, (group + index) * height - start)
                last = min(len(data), (group + index + 1) * height - start)
                for column, scale in enumerate(row):
                    lo = column * width
                    data[first:last, lo:lo + width] *= scale
        return data

    def _load(self, spec, start, stop):
        if spec.name in self._packed:
            try:
                return decode(self._packed[spec.name], start, stop,
                              matrix=self._columns, vector=self._index_vector)
            except (SafetensorsError, OSError) as exc:
                raise InvalidModel(f"reading packed tensor {spec.name}: {exc}") from exc
        data = self._decode(spec.name, start, stop)
        if spec.name in self._scaled:
            data = self._scale(spec, data, start, stop)
        return data

    def close(self):
        super().close()
        self._store.close()
