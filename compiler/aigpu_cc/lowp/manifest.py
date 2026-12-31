# SPDX-License-Identifier: Apache-2.0
"""Canonical safetensors byte-pair catalog and preflight for streaming conversion."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import re

from ..ir.codec import decode_json, encode_json
from ..ir.types import DType, InvalidIR, MAX_ADDRESS, TensorType, integer
from .calibration import Search
from .formats import Format
from .geometry import Blocks


VERSION = "aigpu.microscale.v1"
CATALOG = "microscales.json"
MAX_CATALOG = 16 << 20
MAX_KEYS = 16_384
DTYPES = {"F32": DType.FP32, "F16": DType.FP16, "BF16": DType.BF16}


def _unique(names):
    if not 1 <= len(names) <= MAX_KEYS or len(set(names)) != len(names):
        raise InvalidIR(f"expected 1–{MAX_KEYS} distinct tensor names")


def _key(name):
    if type(name) is not str or not name or name == "__metadata__":
        raise InvalidIR("expected a nonempty tensor name")
    try:
        if len(name.encode("utf-8")) > 1024:
            raise InvalidIR("tensor name exceeds 1024 UTF-8 bytes")
    except UnicodeError as exc:
        raise InvalidIR("invalid UTF-8 tensor name") from exc


def _digest(code):
    if type(code) is not str or not re.fullmatch(r"[0-9a-f]{64}", code):
        raise InvalidIR("expected a SHA-256 digest")


@dataclass(frozen=True, slots=True)
class Budget:
    """Limit I/O windows separately from total payload, file size and scale-search work."""

    chunk_bytes: int = 16 << 20
    max_bytes: int = 1 << 40
    shard_bytes: int = 2 << 30
    max_work: int = 50_000_000_000

    def __post_init__(self):
        integer(self.chunk_bytes, "chunk bytes", 1, 2 << 30)
        integer(self.max_bytes, "total bytes", 1, MAX_ADDRESS)
        integer(self.shard_bytes, "shard bytes", 1, MAX_ADDRESS)
        integer(self.max_work, "max work", 1, (1 << 63)-1)


@dataclass(frozen=True, slots=True)
class Request:
    """Quantize one named tensor and optionally require its original little-endian digest."""

    name: str
    format: Format
    axis: int = -1
    search: Search = Search()
    source_sha256: str | None = None

    def __post_init__(self):
        _key(self.name)
        object.__setattr__(self, "format", Format.parse(self.format))
        integer(self.axis, "axis", -8, 7)
        if type(self.search) is not Search:
            raise InvalidIR("expected a scale search policy")
        if self.source_sha256 is not None:
            _digest(self.source_sha256)

    @classmethod
    def parse(cls, data: dict):
        fields = {"name", "format", "axis", "search", "source_sha256"}
        if type(data) is not dict or set(data)-fields or not {"name", "format"} <= set(data):
            raise InvalidIR("expected name, format and optional axis, search and source_sha256")
        search = data.get("search", {})
        if type(search) is not dict or set(search) - {"metric", "radius"}:
            raise InvalidIR("search accepts metric and radius")
        return cls(**{**data, "search": Search(**search)})


@dataclass(frozen=True, slots=True)
class PlaneNames:
    values: str
    scales: str


@dataclass(frozen=True, slots=True)
class Matrix:
    """One logical tensor and the two physical checkpoint entries encoding it."""

    name: str
    dtype: str
    blocks: Blocks
    search: Search

    def __post_init__(self):
        _key(self.name)
        if type(self.dtype) is not str or self.dtype not in DTYPES:
            raise InvalidIR(f"{self.name}: expected source dtype in {tuple(DTYPES)}")
        if type(self.blocks) is not Blocks or type(self.search) is not Search:
            raise InvalidIR("expected packing geometry and scale selection policy")

    @property
    def keys(self):
        return PlaneNames(f"{self.name}.packed", f"{self.name}.scales")

    @property
    def source(self):
        return TensorType(self.blocks.shape, DTYPES[self.dtype])

    @property
    def decoded(self):
        return self.source.cast(DType.FP32)

    @property
    def planes(self):
        return ((self.keys.values, self.blocks.values), (self.keys.scales, self.blocks.scales))

    def rows(self, budget: Budget, *, unpack: bool = False):
        """Only split the outermost dimension if a slab preserves complete microscale groups."""
        source = self.decoded if unpack else self.source
        largest = max(source.nbytes, self.blocks.values.nbytes, self.blocks.scales.nbytes)
        count = self.blocks.shape[0]
        if largest <= budget.chunk_bytes:
            return count
        minimum = largest // count if self.blocks.axis else largest
        if minimum > budget.chunk_bytes:
            raise InvalidIR(f"{self.name}: one group-preserving slab needs {minimum} bytes, exceeds chunk_bytes")
        return budget.chunk_bytes // minimum

    def slabs(self, budget: Budget, *, unpack: bool = False):
        count = self.blocks.shape[0]
        size = self.rows(budget, unpack=unpack)
        for first in range(0, count, size):
            last = min(count, first+size)
            shape = (last-first, *self.blocks.shape[1:])
            section = Blocks(shape, self.blocks.format, self.blocks.axis)
            # Packing axis zero changes the leading dimension of the
            # values, and scales omit that axis altogether.
            rows = (first, last) if self.blocks.axis != 0 else None
            yield rows, section

    def verify_source(self, store):
        if self.name not in store:
            raise InvalidIR(f"missing source tensor {self.name!r}")
        info = store.info(self.name)
        if info.dtype != self.dtype or info.shape != self.blocks.shape:
            raise InvalidIR(f"{self.name}: source type or shape differs from the catalog")

    def describe(self):
        return {
            "name": self.name,
            "source_dtype": self.dtype,
            "source_bytes": self.source.nbytes,
            "keys": asdict(self.keys),
            **self.blocks.describe(),
            "search": asdict(self.search),
        }


@dataclass(frozen=True, slots=True)
class Plan:
    matrices: tuple[Matrix, ...]
    source_digests: tuple[str | None, ...]
    budget: Budget

    def __post_init__(self):
        if (type(self.budget) is not Budget or type(self.matrices) is not tuple
                or type(self.source_digests) is not tuple or len(self.matrices) != len(self.source_digests)):
            raise InvalidIR("invalid checkpoint conversion plan")
        for item, digest in zip(self.matrices, self.source_digests, strict=True):
            if type(item) is not Matrix:
                raise InvalidIR("expected matrix descriptions")
            if digest is not None:
                _digest(digest)
            item.rows(self.budget)
            if any(spec.nbytes > self.budget.shard_bytes for _, spec in item.planes):
                raise InvalidIR(f"{item.name}: a packed tensor exceeds shard_bytes")
        _unique(tuple(m.name for m in self.matrices))
        if max(self.input_bytes, self.output_bytes) > self.budget.max_bytes:
            raise InvalidIR("conversion payload exceeds max_bytes")
        if self.work > self.budget.max_work:
            raise InvalidIR(f"calibration needs {self.work} candidate elements, exceeds max_work")

    @classmethod
    def build(cls, store, requests, *, budget: Budget = Budget()):
        if store.closed:
            raise InvalidIR("cannot plan a closed checkpoint")
        if type(requests) not in (tuple, list) or not all(type(r) is Request for r in requests):
            raise InvalidIR("expected a list of conversion requests")
        _unique(tuple(r.name for r in requests))
        matrices = []
        digests = []
        for request in sorted(requests, key=lambda r: r.name):
            if request.name not in store:
                raise InvalidIR(f"missing source tensor {request.name!r}")
            info = store.info(request.name)
            blocks = Blocks(info.shape, request.format, request.axis)
            matrices.append(Matrix(request.name, info.dtype, blocks, request.search))
            digests.append(request.source_sha256)
        return cls(tuple(matrices), tuple(digests), budget)

    @property
    def input_bytes(self):
        return sum(m.source.nbytes for m in self.matrices)

    @property
    def output_bytes(self):
        return sum(m.blocks.nbytes for m in self.matrices)

    @property
    def work(self):
        return sum(m.search.work(m.blocks) for m in self.matrices)

    def describe(self):
        return {
            "budget": asdict(self.budget),
            "candidate_elements": self.work,
            "input_bytes": self.input_bytes,
            "output_bytes": self.output_bytes,
            "matrices": [
                {**m.describe(), "rows_per_chunk": m.rows(self.budget), "source_sha256": code}
                for m, code in zip(self.matrices, self.source_digests, strict=True)
            ],
        }


@dataclass(frozen=True, slots=True)
class Entry:
    matrix: Matrix
    source_sha256: str
    values_sha256: str
    scales_sha256: str

    def __post_init__(self):
        if type(self.matrix) is not Matrix:
            raise InvalidIR("expected a matrix description")
        for code in (self.source_sha256, self.values_sha256, self.scales_sha256):
            _digest(code)

    def describe(self):
        return {
            **self.matrix.describe(),
            "source_sha256": self.source_sha256,
            "values_sha256": self.values_sha256,
            "scales_sha256": self.scales_sha256,
        }

    @classmethod
    def parse(cls, data):
        if type(data) is not dict or type(data.get("search")) is not dict:
            raise InvalidIR("invalid microscale catalog entry")
        try:
            search = Search(**data["search"])
            blocks = Blocks(data["shape"], data["format"], data["axis"])
            matrix = Matrix(data["name"], data["source_dtype"], blocks, search)
            return cls(matrix, data["source_sha256"], data["values_sha256"], data["scales_sha256"])
        except (KeyError, TypeError) as exc:
            raise InvalidIR("missing or invalid microscale catalog entry fields") from exc


@dataclass(frozen=True, slots=True)
class Catalog:
    entries: tuple[Entry, ...]

    def __post_init__(self):
        if type(self.entries) is not tuple or any(type(e) is not Entry for e in self.entries):
            raise InvalidIR("expected microscale catalog entries")
        names = tuple(e.matrix.name for e in self.entries)
        _unique(names)
        if names != tuple(sorted(names)):
            raise InvalidIR("expected sorted catalog entries")

    @property
    def nbytes(self):
        return sum(e.matrix.blocks.nbytes for e in self.entries)

    def __getitem__(self, name: str):
        _key(name)
        for entry in self.entries:
            if entry.matrix.name == name:
                return entry
        raise InvalidIR(f"missing packed tensor {name!r}")

    def describe(self):
        return {"format": VERSION, "bytes": self.nbytes, "entries": [e.describe() for e in self.entries]}

    def encode(self):
        raw = encode_json(self.describe())
        if len(raw) > MAX_CATALOG:
            raise InvalidIR("microscale catalog exceeds size limit")
        return raw

    def digest(self):
        return hashlib.sha256(self.encode()).hexdigest()

    def metadata(self):
        return {"format": VERSION, "catalog_sha256": self.digest()}

    @classmethod
    def decode(cls, raw: bytes, *, expected_sha256: str | None = None):
        if type(raw) is not bytes:
            raise InvalidIR("expected catalog bytes")
        if expected_sha256 is not None and hashlib.sha256(raw).hexdigest() != expected_sha256:
            raise InvalidIR("microscale catalog differs from the supplied digest")
        record = decode_json(raw, limit=MAX_CATALOG)
        if (type(record) is not dict or record.get("format") != VERSION
                or type(record.get("entries")) is not list or len(record["entries"]) > MAX_KEYS):
            raise InvalidIR("invalid microscale catalog")
        result = cls(tuple(Entry.parse(item) for item in record["entries"]))
        if raw != result.encode():
            raise InvalidIR("microscale catalog is inconsistent or noncanonical")
        return result
