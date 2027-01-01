# SPDX-License-Identifier: Apache-2.0
"""Deterministic streaming safetensors export and resharding.

The byte limit applies to tensor data within a shard. Tensors stay intact,
and any tensor that cannot fit fails during planning before writing files.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import tempfile

from .extent import FileTensor
from .safetensors_io import DTYPE_SIZES, TensorData
from .weights import CheckpointError, WeightLimits, WeightStore, open_weights


Source = WeightStore | Mapping[str, TensorData | FileTensor]


@dataclass(frozen=True, slots=True)
class ExportTensor:
    name: str
    source: str
    dtype: str
    shape: tuple[int, ...]

    @property
    def nbytes(self):
        return math.prod(self.shape) * DTYPE_SIZES[self.dtype]


@dataclass(frozen=True, slots=True)
class ExportShard:
    filename: str
    tensors: tuple[ExportTensor, ...]

    @property
    def nbytes(self):
        return sum(t.nbytes for t in self.tensors)


@dataclass(frozen=True, slots=True)
class CheckpointReceipt:
    path: Path
    shards: tuple[ExportShard, ...]
    metadata: tuple[tuple[str, str], ...]
    digests: tuple[tuple[str, str], ...]

    def verify(self, *, limits: WeightLimits = WeightLimits()):
        """Reread all bytes and check each tensor's shard, type and SHA-256."""
        with open_weights(self.path, limits=limits) as store:
            expected = dict(self.digests)
            if set(store) != set(expected) or tuple(sorted(store.metadata.items())) != self.metadata:
                raise CheckpointError("checkpoint inventory or common metadata changed")
            if store.shards != tuple(s.filename for s in self.shards):
                raise CheckpointError("checkpoint shards changed")
            for shard in self.shards:
                for tensor in shard.tensors:
                    region = store.region(tensor.name)
                    if (region.shard != shard.filename or region.shape != tensor.shape
                            or region.dtype != tensor.dtype
                            or tuple(sorted(store.shard_metadata(tensor.name).items())) != self.metadata):
                        raise CheckpointError(f"tensor header changed for {tensor.name!r}")
                    if store.sha256(tensor.name) != expected[tensor.name]:
                        raise CheckpointError(f"tensor bytes changed for {tensor.name!r}")


def _validate_name(name):
    if type(name) is not str or not name or name == "__metadata__":
        raise CheckpointError(f"invalid tensor name {name!r}")
    try:
        name.encode("utf-8")
    except UnicodeError as exc:
        raise CheckpointError("tensor names must be valid UTF-8") from exc


def _describe(source: Source, name: str, original: str) -> ExportTensor:
    _validate_name(original)
    if original not in source:
        raise CheckpointError(f"missing source tensor {original!r}")
    if isinstance(source, WeightStore):
        value = source.info(original)
    else:
        value = source[original]
        if not isinstance(value, (TensorData, FileTensor)):
            raise CheckpointError(f"expected TensorData or FileTensor for {original!r}")
    return ExportTensor(name, original, value.dtype, value.shape)


def plan_shards(source: Source, *, max_shard_bytes: int = 2 << 30,
                names: Mapping[str, str] | None = None,
                limits: WeightLimits = WeightLimits()) -> tuple[ExportShard, ...]:
    """Select and optionally rename tensors via destination -> source names."""
    if type(max_shard_bytes) is not int or max_shard_bytes < 1:
        raise CheckpointError("max_shard_bytes must be a positive integer")
    if not isinstance(source, (Mapping, WeightStore)):
        raise TypeError("source must be a WeightStore or mapping of tensor payloads")
    if isinstance(source, WeightStore) and source.closed:
        raise CheckpointError("cannot export a closed checkpoint")
    if names is not None and not isinstance(names, Mapping):
        raise CheckpointError("names must map new names to source names")
    selected = source if names is None else names
    if not 0 < len(selected) <= limits.max_tensors:
        raise CheckpointError("checkpoint needs at least one tensor and at most max_tensors")
    for key in selected:
        _validate_name(key)
    tensors = (_describe(source, name, name if names is None else names[name]) for name in sorted(selected))
    return _partition(tensors, max_shard_bytes, limits)


def _partition(tensors, max_shard_bytes, limits):
    groups = []
    current = []
    used = total = 0
    for t in tensors:
        if t.nbytes > max_shard_bytes:
            raise CheckpointError(f"{t.name!r} requires {t.nbytes} bytes, exceeds max_shard_bytes")
        if used + t.nbytes > max_shard_bytes:
            groups.append(tuple(current))
            used = 0
            current = []
        current.append(t)
        used += t.nbytes
        total += t.nbytes
        if total > limits.max_payload:
            raise CheckpointError("export exceeds max_payload")
    groups.append(tuple(current))
    count = len(groups)
    if count > limits.max_shards:
        raise CheckpointError("export exceeds max_shards")
    if count == 1:
        return (ExportShard("model.safetensors", groups[0]),)
    width = max(5, len(str(count)))
    return tuple(
        ExportShard(f"model-{i:0{width}d}-of-{count:0{width}d}.safetensors", group)
        for i, group in enumerate(groups, start=1)
    )


def _json(record: dict) -> bytes:
    return json.dumps(record, allow_nan=False, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def _prefix(shard: ExportShard, metadata: dict[str, str], limit: int) -> bytes:
    records = {"__metadata__": metadata}
    cursor = 0
    for tensor in shard.tensors:
        end = cursor + tensor.nbytes
        records[tensor.name] = {
            "dtype": tensor.dtype,
            "shape": tensor.shape,
            "data_offsets": (cursor, end),
        }
        cursor = end
    header = _json(records)
    header += b" " * (-len(header) % 8)
    if len(header) > limit:
        raise CheckpointError("export exceeds per-file or aggregate header limit")
    return struct.pack("<Q", len(header)) + header


def _chunks(source: Source, tensor: ExportTensor, size: int) -> Iterator[bytes]:
    if isinstance(source, WeightStore):
        yield from source.chunks(tensor.source, chunk_bytes=size)
        return
    value = source[tensor.source]
    if (not isinstance(value, (TensorData, FileTensor))
            or value.dtype != tensor.dtype or value.shape != tensor.shape):
        raise CheckpointError(f"source changed after planning {tensor.name!r}")
    if isinstance(value, FileTensor):
        yield from value.chunks(size)
        return
    with memoryview(value.data) as view:
        for start in range(0, view.nbytes, size):
            yield bytes(view[start:start + size])


def _index(shards: tuple[ExportShard, ...], limits: WeightLimits) -> bytes:
    data = _json({
        "metadata": {"total_size": sum(s.nbytes for s in shards)},
        "weight_map": {t.name: s.filename for s in shards for t in s.tensors},
    }) + b"\n"
    if len(data) > limits.max_index_bytes:
        raise CheckpointError("export exceeds max_index_bytes")
    return data


@dataclass(frozen=True, slots=True)
class ExportLayout:
    """Dry-run metadata and byte counts, excluding filesystem allocation overhead."""

    shards: tuple[ExportShard, ...]
    headers: int
    index: int

    @property
    def payload(self):
        return sum(shard.nbytes for shard in self.shards)

    @property
    def total(self):
        return self.payload + self.headers + self.index


def _metadata(values):
    if not isinstance(values, Mapping) or not all(
            type(k) is str and type(v) is str for k, v in values.items()):
        raise CheckpointError("metadata must map strings to strings")
    return dict(values)


def _headers(shards, metadata, limits):
    used = 0
    for shard in shards:
        bound = min(limits.max_header_bytes, limits.max_headers_total - used - 8)
        header = _prefix(shard, metadata, bound)
        used += len(header)
        yield shard, header


def plan_exports(tensors: Iterable[ExportTensor], *, metadata: Mapping[str, str] | None = None,
                 max_shard_bytes: int = 2 << 30, limits: WeightLimits = WeightLimits()) -> ExportLayout:
    """Plan the exact export from metadata alone, before materializing any tensor."""
    if type(max_shard_bytes) is not int or max_shard_bytes < 1:
        raise CheckpointError("max_shard_bytes must be a positive integer")
    common = _metadata({} if metadata is None else metadata)
    records = {}
    for item in tensors:
        if len(records) >= limits.max_tensors:
            raise CheckpointError("too many export tensors")
        if not isinstance(item, ExportTensor):
            raise CheckpointError("expected export tensor metadata")
        _validate_name(item.name)
        _validate_name(item.source)
        if item.name in records:
            raise CheckpointError(f"duplicate export tensor {item.name!r}")
        if type(item.dtype) is not str or item.dtype not in DTYPE_SIZES:
            raise CheckpointError(f"unsupported export dtype for {item.name!r}")
        if type(item.shape) is not tuple or any(type(n) is not int or n < 0 for n in item.shape):
            raise CheckpointError(f"invalid export shape for {item.name!r}")
        records[item.name] = item
    if not records:
        raise CheckpointError("no tensors to export")
    shards = _partition((records[key] for key in sorted(records)), max_shard_bytes, limits)
    headers = sum(len(header) for _, header in _headers(shards, common, limits))
    index = len(_index(shards, limits)) if len(shards) > 1 else 0
    return ExportLayout(shards, headers, index)


def _write(directory: Path, source: Source, shards: tuple[ExportShard, ...],
           metadata: dict[str, str], chunk_bytes: int, limits: WeightLimits):
    digests = []
    for shard, header in _headers(shards, metadata, limits):
        with (directory / shard.filename).open("xb") as f:
            f.write(header)
            for tensor in shard.tensors:
                digest = hashlib.sha256()
                count = 0
                for chunk in _chunks(source, tensor, chunk_bytes):
                    count += len(chunk)
                    if count > tensor.nbytes:
                        raise CheckpointError(f"source length exceeds declared size of {tensor.name!r}")
                    f.write(chunk)
                    digest.update(chunk)
                if count != tensor.nbytes:
                    raise CheckpointError(f"short source for {tensor.name!r}")
                digests.append((tensor.name, digest.hexdigest()))
            f.flush()
            os.fsync(f.fileno())
    if len(shards) > 1:
        with (directory / "model.safetensors.index.json").open("xb") as f:
            f.write(_index(shards, limits))
            f.flush()
            os.fsync(f.fileno())
    return tuple(digests)


def save_weights(directory: str | os.PathLike[str], source: Source, *,
                 names: Mapping[str, str] | None = None,
                 metadata: Mapping[str, str] | None = None,
                 max_shard_bytes: int = 2 << 30, chunk_bytes: int = 1 << 20,
                 limits: WeightLimits = WeightLimits()) -> CheckpointReceipt:
    """Publish one new directory, retaining common metadata unless explicitly replaced.

    No intermediate checkpoint is visible at the destination. Per-shard metadata
    and extra index metadata are specific to the source layout and are omitted.
    """
    if type(chunk_bytes) is not int or chunk_bytes < 1:
        raise CheckpointError("chunk_bytes must be a positive integer")
    if metadata is None:
        metadata = source.metadata if isinstance(source, WeightStore) else {}
    metadata = _metadata(metadata)
    if isinstance(source, Mapping):
        source = dict(source)
    shards = plan_shards(source, names=names, max_shard_bytes=max_shard_bytes, limits=limits)
    target = Path(directory).absolute()
    if target.parent != target.parent.resolve(strict=True):
        raise CheckpointError("ambiguous destination directory")
    if os.path.lexists(target):
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp) / "checkpoint"
        stage.mkdir()
        digests = _write(stage, source, shards, metadata, min(chunk_bytes, limits.max_read), limits)
        with open_weights(stage, limits=limits) as check:
            if check.nbytes != sum(s.nbytes for s in shards):
                raise CheckpointError("inconsistent staged checkpoint")
        if os.path.lexists(target):
            raise FileExistsError(target)
        stage.rename(target)
    return CheckpointReceipt(target, shards, tuple(sorted(metadata.items())), digests)
