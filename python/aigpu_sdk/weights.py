# SPDX-License-Identifier: Apache-2.0
"""Selective reads from a single checkpoint or a Hugging Face shard index.

Opening a checkpoint validates every header, including the entire weight map.
Payload reads reopen one regular file and check its identity before and after
the read. The streaming iterator keeps one descriptor open until exhausted or closed.
NumPy is an optional dependency needed only by the array accessors.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import struct
from types import MappingProxyType
from typing import BinaryIO

from .safetensors_io import (
    DTYPE_SIZES,
    MAX_HEADER_BYTES,
    SafetensorsError,
    TensorInfo,
    _parse_and_validate_header,
    _reject_json_constant,
    _unique_json_object,
    unpack_f8_e4m3,
)


class CheckpointError(SafetensorsError):
    """An inconsistent index, changed shard or unsupported weight request."""


def _positive(name: str, value: int) -> int:
    if type(value) is not int or value <= 0:
        raise CheckpointError(f"{name} must be a positive integer")
    return value


@dataclass(frozen=True, slots=True)
class WeightLimits:
    """Independent limits for manifest parsing, on-disk and in-memory bytes."""

    max_index_bytes: int = 32 << 20
    max_header_bytes: int = MAX_HEADER_BYTES
    max_headers_total: int = 256 << 20
    max_tensors: int = 1_000_000
    max_shards: int = 4096
    max_payload: int = 1 << 40
    max_read: int = 2 << 30

    def __post_init__(self):
        for name in self.__slots__:
            _positive(name, getattr(self, name))
        if self.max_header_bytes > MAX_HEADER_BYTES:
            raise CheckpointError(f"header limit exceeds {MAX_HEADER_BYTES}")


@dataclass(frozen=True, slots=True)
class _Identity:
    device: int
    inode: int
    size: int
    modified_ns: int
    changed_ns: int

    @classmethod
    def read(cls, f: BinaryIO):
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise CheckpointError("expected a regular file")
        return cls(st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


@contextmanager
def _readable(path: Path, identity: _Identity | None = None):
    def opener(filename, flags):
        return os.open(filename, flags | os.O_NOFOLLOW | os.O_NONBLOCK)

    with open(path, "rb", opener=opener) as f:
        observed = _Identity.read(f)
        if identity is not None and observed != identity:
            raise CheckpointError(f"file changed after header validation: {path}")
        yield f, observed
        if observed != _Identity.read(f):
            raise CheckpointError(f"file changed during read: {path}")


def _read_exact(f: BinaryIO, size: int) -> bytes:
    data = f.read(size)
    if len(data) != size:
        raise CheckpointError(f"short read from {f.name}: requested {size}, got {len(data)}")
    return data


@dataclass(frozen=True, slots=True)
class _Shard:
    path: Path
    identity: _Identity
    metadata: Mapping[str, str]
    offset: int

    @property
    def payload(self) -> int:
        return self.identity.size - self.offset


def _header(path: Path, limit: int) -> tuple[_Shard, dict[str, TensorInfo]]:
    with _readable(path) as (f, identity):
        prefix = _read_exact(f, 8)
        length, = struct.unpack("<Q", prefix)
        if length > limit or length > identity.size - 8:
            raise CheckpointError(f"{path.name} header length {length} exceeds file or header limit")
        with memoryview(prefix + _read_exact(f, length)) as view:
            start, infos, meta = _parse_and_validate_header(
                view, identity.size, max_header_bytes=limit,
            )
    return _Shard(path, identity, MappingProxyType(meta), start), infos


def _resolve_checkpoint(path: Path) -> Path:
    if path.is_dir():
        choices = [path / "model.safetensors.index.json", path / "model.safetensors"]
        existing = [p for p in choices if p.is_file()]
        if len(existing) != 1:
            raise CheckpointError("expected exactly one model.safetensors or model.safetensors.index.json")
        path = existing[0]
    return path.parent.resolve(strict=True) / path.name


def _index(path: Path, limits: WeightLimits) -> tuple[dict, dict[str, set[str]]]:
    with _readable(path) as (f, identity):
        if identity.size > limits.max_index_bytes:
            raise CheckpointError("model index exceeds max_index_bytes")
        data = _read_exact(f, identity.size)
    try:
        record = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_json_object,
                            parse_constant=_reject_json_constant)
    except (ValueError, RecursionError) as exc:
        raise CheckpointError(f"invalid model index: {exc}") from exc
    if type(record) is not dict or set(record) - {"metadata", "weight_map"}:
        raise CheckpointError("model index requires weight_map and optional metadata")
    metadata = record.get("metadata", {})
    if type(metadata) is not dict:
        raise CheckpointError("index metadata must be an object")
    for key, value in metadata.items():
        if type(value) in (list, dict) or type(value) is float and not math.isfinite(value):
            raise CheckpointError(f"index metadata {key!r} must be a finite JSON scalar")
    if "total_size" in metadata:
        size = metadata["total_size"]
        if type(size) is not int or size < 0:
            raise CheckpointError("index total_size must be a nonnegative integer")
    weight_map = record.get("weight_map")
    if type(weight_map) is not dict or not weight_map:
        raise CheckpointError("weight_map must be a nonempty object")
    if len(weight_map) > limits.max_tensors:
        raise CheckpointError("weight_map exceeds max_tensors")
    by_shard = defaultdict(set)
    for name, filename in weight_map.items():
        if not name or name == "__metadata__":
            raise CheckpointError(f"invalid index tensor name {name!r}")
        if (type(filename) is not str or not filename.endswith(".safetensors")
                or any(c in filename for c in ("/", "\\", "\0", ":"))):
            raise CheckpointError(f"invalid shard filename for {name!r}: {filename!r}")
        by_shard[filename].add(name)
        if len(by_shard) > limits.max_shards:
            raise CheckpointError("model index exceeds max_shards")
    return metadata, dict(by_shard)


@dataclass(frozen=True, slots=True)
class WeightRegion:
    """A contiguous byte interval in a named shard, including its header offset."""

    name: str
    shard: str
    dtype: str
    shape: tuple[int, ...]
    offset: int
    nbytes: int

    @property
    def array_bytes(self) -> int:
        if self.dtype in ("BF16", "F8_E4M3"):
            return 4 * math.prod(self.shape)
        return self.nbytes


@dataclass(frozen=True, slots=True)
class MatrixRegion:
    """Rectangular tensor selection. Row starts are stride bytes apart on disk."""

    name: str
    shard: str
    dtype: str
    shape: tuple[int, int]
    offset: int
    stride: int

    @property
    def row_bytes(self) -> int:
        return self.shape[1] * DTYPE_SIZES[self.dtype]

    @property
    def nbytes(self) -> int:
        """Encoded size of the packed result, excluding gaps between rows."""
        return self.shape[0] * self.row_bytes

    @property
    def array_bytes(self) -> int:
        if self.dtype in ("BF16", "F8_E4M3"):
            return 4 * math.prod(self.shape)
        return self.nbytes

    @property
    def contiguous(self) -> bool:
        return not self.nbytes or self.shape[0] == 1 or self.stride == self.row_bytes

    def spans(self) -> Iterator[tuple[int, int]]:
        """Yield absolute offset and encoded byte count for each nonempty span."""
        if not self.nbytes:
            return
        if self.contiguous:
            yield self.offset, self.nbytes
            return
        width = self.row_bytes
        for i in range(self.shape[0]):
            yield self.offset + i * self.stride, width


def _to_array(region: WeightRegion | MatrixRegion, data: bytes | bytearray):
    import numpy as np

    if region.dtype == "BF16":
        words = np.frombuffer(data, dtype="<u2").astype("<u4")
        words <<= 16
        result = words.view("<f4")
    elif region.dtype == "F8_E4M3":
        # Decode the 256 possible codes once per array rather than one Python float per element.
        table = np.asarray(unpack_f8_e4m3(bytes(range(256))), dtype="<f4")
        result = table[np.frombuffer(data, dtype="u1")]
    else:
        if region.dtype == "BOOL" and data.translate(None, b"\x00\x01"):
            raise CheckpointError("invalid BOOL payload")
        dtype = {"F32": "<f4", "F16": "<f2", "I8": "i1", "U8": "u1",
                 "I32": "<i4", "BOOL": "?"}[region.dtype]
        result = np.frombuffer(data, dtype=dtype).copy()
    try:
        return result.reshape(region.shape)
    except (ValueError, OverflowError) as exc:
        raise CheckpointError(f"cannot represent {region.name!r} shape {region.shape} in NumPy") from exc


class WeightStore:
    """Validated metadata snapshot with optional bounded reads from individual shards.

    The metadata property contains only entries shared by every shard. Use
    shard_metadata(name) for a tensor's complete file-level metadata and
    index_metadata for the independent model.safetensors.index.json metadata.
    """

    def __init__(self, path: str | os.PathLike[str], *, limits: WeightLimits = WeightLimits()):
        if not isinstance(limits, WeightLimits):
            raise TypeError("limits must be a WeightLimits object")
        self._limits = limits
        self._path = _resolve_checkpoint(Path(path))
        self._closed = False
        self._shards: dict[str, _Shard] = {}
        self._by_tensor: dict[str, _Shard] = {}
        self._infos: dict[str, TensorInfo] = {}
        if self._path.name.endswith(".index.json"):
            metadata, names = _index(self._path, limits)
        else:
            metadata, names = {}, {self._path.name: None}
        common = None
        headers = 0
        payload = 0
        for filename, expected in sorted(names.items()):
            bound = min(limits.max_header_bytes, limits.max_headers_total - headers - 8)
            shard, entries = _header(self._path.parent / filename, bound)
            if expected is not None and expected != entries.keys():
                extra = min(entries.keys() - expected, default=None)
                missing = min(expected - entries.keys(), default=None)
                raise CheckpointError(f"{filename} differs from weight_map: extra={extra!r}, missing={missing!r}")
            payload += shard.payload
            headers += shard.offset
            if payload > limits.max_payload:
                raise CheckpointError("checkpoint exceeds max_payload")
            if len(self._infos) + len(entries) > limits.max_tensors:
                raise CheckpointError("checkpoint exceeds max_tensors")
            self._shards[filename] = shard
            self._by_tensor.update(dict.fromkeys(entries, shard))
            self._infos.update(entries)
            if common is None:
                common = dict(shard.metadata)
            else:
                common = {k: v for k, v in common.items() if shard.metadata.get(k) == v}
        if metadata.get("total_size", payload) != payload:
            raise CheckpointError("index total_size differs from the sum of tensor sizes")
        self._metadata = MappingProxyType(common or {})
        self._index_metadata = MappingProxyType(metadata)
        self._payload = payload
        self._keys = tuple(sorted(self._infos))

    @property
    def path(self) -> Path:
        return self._path

    @property
    def nbytes(self) -> int:
        return self._payload

    @property
    def metadata(self) -> Mapping[str, str]:
        return self._metadata

    @property
    def index_metadata(self) -> Mapping:
        return self._index_metadata

    @property
    def shards(self) -> tuple[str, ...]:
        return tuple(self._shards)

    def shard_metadata(self, name: str) -> Mapping[str, str]:
        return self._by_tensor[name].metadata

    def keys(self) -> tuple[str, ...]:
        return self._keys

    def __iter__(self):
        return iter(self._keys)

    def __len__(self) -> int:
        return len(self._infos)

    def __contains__(self, name: object) -> bool:
        return name in self._infos

    def info(self, name: str) -> TensorInfo:
        return self._infos[name]

    def region(self, name: str, *, rows: tuple[int, int] | None = None) -> WeightRegion:
        """Describe a tensor or a half-open range of its first logical axis."""
        info = self._infos[name]
        shard = self._by_tensor[name]
        offset = shard.offset + info.data_offsets[0]
        shape = info.shape
        nbytes = info.nbytes
        if rows is not None:
            if (not shape or type(rows) is not tuple or len(rows) != 2
                    or any(type(i) is not int for i in rows) or not 0 <= rows[0] <= rows[1] <= shape[0]):
                raise CheckpointError(f"invalid rows {rows!r} for {name!r} with shape {shape}")
            stride = math.prod(shape[1:]) * DTYPE_SIZES[info.dtype]
            offset += rows[0] * stride
            shape = (rows[1] - rows[0],) + shape[1:]
            nbytes = shape[0] * stride
        return WeightRegion(name, shard.path.name, info.dtype, shape, offset, nbytes)

    def matrix_region(self, name: str, *, rows: tuple[int, int] | None = None,
                      columns: tuple[int, int] | None = None) -> MatrixRegion:
        """Describe half-open ranges along both axes of a rank-two tensor."""
        base = self.region(name, rows=rows)
        if len(base.shape) != 2:
            raise CheckpointError(f"expected a matrix for {name!r}")
        height, width = base.shape
        if columns is None:
            columns = (0, width)
        if (type(columns) is not tuple or len(columns) != 2
                or any(type(i) is not int for i in columns)
                or not 0 <= columns[0] <= columns[1] <= width):
            raise CheckpointError(f"invalid columns {columns!r} for {name!r} of width {width}")
        itemsize = DTYPE_SIZES[base.dtype]
        start, end = columns
        # Empty row ranges at the end of the tensor already point to
        # its first byte past the payload, regardless of column start.
        offset = base.offset + (start * itemsize if height else 0)
        return MatrixRegion(name, base.shard, base.dtype, (height, end - start),
                            offset, width * itemsize)

    @property
    def closed(self) -> bool:
        return self._closed

    def _ensure_open(self):
        if self.closed:
            raise CheckpointError("weight store is closed")

    def __enter__(self):
        self._ensure_open()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def close(self):
        self._closed = True

    def _payload_bytes(self, region: WeightRegion) -> bytes:
        self._ensure_open()
        if region.nbytes > self._limits.max_read:
            raise CheckpointError(f"raw tensor {region.name!r} exceeds max_read")
        shard = self._shards[region.shard]
        with _readable(shard.path, shard.identity) as (f, _):
            f.seek(region.offset)
            return _read_exact(f, region.nbytes)

    def raw(self, name: str, *, rows: tuple[int, int] | None = None) -> bytes:
        """Owned row-major little-endian storage, preserving all payload bits."""
        return self._payload_bytes(self.region(name, rows=rows))

    def _matrix_payload(self, region: MatrixRegion) -> bytes | bytearray:
        self._ensure_open()
        size = region.nbytes
        if size > self._limits.max_read:
            raise CheckpointError(f"raw matrix selection {region.name!r} exceeds max_read")
        shard = self._shards[region.shard]
        with _readable(shard.path, shard.identity) as (stream, _):
            if not size:
                return b""
            if region.contiguous:
                stream.seek(region.offset)
                return _read_exact(stream, size)
            data = bytearray(size)
            with memoryview(data) as target:
                cursor = 0
                for offset, length in region.spans():
                    stream.seek(offset)
                    end = cursor + length
                    if stream.readinto(target[cursor:end]) != length:
                        raise CheckpointError(f"short matrix read from {region.shard!r}")
                    cursor = end
            return data

    def matrix_raw(self, name: str, *, rows: tuple[int, int] | None = None,
                   columns: tuple[int, int] | None = None) -> bytes:
        """Pack the selected rectangle into exact row-major storage bytes."""
        region = self.matrix_region(name, rows=rows, columns=columns)
        return bytes(self._matrix_payload(region))

    def matrix_array(self, name: str, *, rows: tuple[int, int] | None = None,
                     columns: tuple[int, int] | None = None):
        """Decode a rectangle without materializing unselected columns or rows."""
        region = self.matrix_region(name, rows=rows, columns=columns)
        if region.array_bytes > self._limits.max_read:
            raise CheckpointError(f"decoded matrix selection {name!r} exceeds max_read")
        return _to_array(region, self._matrix_payload(region))

    def array(self, name: str, *, rows: tuple[int, int] | None = None):
        """Independent mutable NumPy array. BF16 and E4M3FN widen to FP32."""
        region = self.region(name, rows=rows)
        if region.array_bytes > self._limits.max_read:
            raise CheckpointError(f"decoded tensor {name!r} exceeds max_read")
        return _to_array(region, self._payload_bytes(region))

    def arrays(self, names: Iterable[str] | None = None) -> dict:
        """Read a set of arrays after checking their combined decoded byte count."""
        self._ensure_open()
        if isinstance(names, (str, bytes)):
            raise CheckpointError("names must be an iterable of tensor names")
        wanted = self.keys() if names is None else tuple(names)
        if len(set(wanted)) != len(wanted):
            raise CheckpointError("duplicate tensor names")
        if sum(self.region(name).array_bytes for name in wanted) > self._limits.max_read:
            raise CheckpointError("combined decoded arrays exceed max_read")
        return {name: self.array(name) for name in wanted}

    def chunks(self, name: str, *, chunk_bytes: int = 1 << 20) -> Iterator[bytes]:
        """Stream the exact on-disk tensor bytes with bounded working space."""
        self._ensure_open()
        chunk_bytes = min(_positive("chunk_bytes", chunk_bytes), self._limits.max_read)
        region = self.region(name)
        shard = self._shards[region.shard]
        with _readable(shard.path, shard.identity) as (f, _):
            f.seek(region.offset)
            remaining = region.nbytes
            while remaining:
                self._ensure_open()
                data = _read_exact(f, min(chunk_bytes, remaining))
                remaining -= len(data)
                yield data

    def sha256(self, name: str) -> str:
        digest = hashlib.sha256()
        for data in self.chunks(name):
            digest.update(data)
        return digest.hexdigest()


def open_weights(path: str | os.PathLike[str], *, limits: WeightLimits = WeightLimits()) -> WeightStore:
    """Open a safetensors file, shard index, or directory with one standard checkpoint."""
    return WeightStore(path, limits=limits)
