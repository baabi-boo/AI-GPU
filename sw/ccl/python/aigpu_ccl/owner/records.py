# SPDX-License-Identifier: Apache-2.0
"""Immutable owner admission records and execution receipts."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass

import numpy as np

from .._util import TYPES, array, choice, instance, integer, scalar_format
from . import _native


@dataclass(frozen=True, slots=True)
class Limits:
    """Logical host/device array storage and worst-case dot product coordinates."""

    host_bytes: int = 1 << 28
    device_bytes: int = 1 << 28
    products: int = 1 << 26

    def __post_init__(self):
        for name in ("host_bytes", "device_bytes", "products"):
            maximum = 1 << (40 if name == "products" else 32)
            minimum = 0 if name == "device_bytes" else 1
            object.__setattr__(self, name, integer(getattr(self, name), name, maximum, minimum))


@dataclass(frozen=True, slots=True)
class Encoding:
    """Independent, unscaled CCL scalar encodings for query and owner matrices."""

    queries: str = "f32"
    table: str = "f32"

    def __post_init__(self):
        choice(self.queries, TYPES, "query scalar")
        choice(self.table, TYPES, "table scalar")

    @classmethod
    def from_dtypes(cls, queries, table):
        """Use NumPy or ml_dtypes scalars. Native uint16 denotes raw BF16."""
        return cls(TYPES[scalar_format(queries)], TYPES[scalar_format(table)])

    @property
    def codes(self):
        return TYPES.index(self.queries), TYPES.index(self.table)

    @property
    def compact(self):
        return self.queries != "f32" or self.table != "f32"

    @staticmethod
    def _size(kind):
        if kind == "f32":
            return 4
        return 2 if kind in ("f16", "bf16") else 1

    @property
    def query_bytes(self):
        return self._size(self.queries)

    @property
    def table_bytes(self):
        return self._size(self.table)

    @staticmethod
    def _operand(value, name, expected, shape=None):
        array(value, name, shape=shape)
        if TYPES[scalar_format(value.dtype)] != expected:
            raise TypeError(f"{name} requires {expected}, got {value.dtype}")

    def check_queries(self, values, shape):
        self._operand(values, "queries", self.queries, shape)

    def check_table(self, values, shape=None):
        self._operand(values, "table", self.table, shape)


@dataclass(frozen=True, slots=True)
class Shape:
    """One owner's global half-open row interval, query batch and tile limit."""

    rows: int
    first: int
    owned: int
    width: int
    queries: int
    k: int
    tile: int
    metric: str = "dot"
    padding: int | None = None
    exclusions: int = 0
    encoding: Encoding = Encoding()

    def __post_init__(self):
        choice(self.metric, _native.METRICS, "metric")
        instance(self.encoding, Encoding, "encoding")
        for name, limit, lower in (("rows", 0x7fffffff, 1), ("width", 0x7fffffff, 1),
                                   ("queries", 1 << 24, 0), ("tile", 1 << 20, 1),
                                   ("exclusions", 1 << 27, 0)):
            object.__setattr__(self, name, integer(getattr(self, name), name, limit, lower))
        object.__setattr__(self, "first", integer(self.first, "first", self.rows))
        object.__setattr__(self, "owned", integer(self.owned, "owned", self.rows - self.first))
        object.__setattr__(self, "k", integer(self.k, "k", min(65536, self.rows), 1))
        if self.padding is not None:
            object.__setattr__(self, "padding", integer(self.padding, "padding", self.rows - 1))
        if self.exclusions > self.queries * (self.rows - (self.padding is not None)):
            raise ValueError("impossible exclusion count")

    def _pack(self):
        metric = _native.METRICS.index(self.metric) + 1
        padding = 0xffffffff if self.padding is None else self.padding
        return _native.Shape(ct.sizeof(_native.Shape), metric, self.rows, self.first, self.owned,
                             self.width, self.queries, self.k, padding, self.tile, self.exclusions, 0)


@dataclass(frozen=True, slots=True)
class Plan:
    """Exact sizes for the current ABI, excluding caller arrays and runtime overhead."""

    capacity: int
    scan_rows: int
    maximum_tile: int
    minimum_pushes: int
    products: int
    pairs: int
    host_bytes: int
    device_bytes: int
    upload_bytes: int
    download_bytes: int

    @classmethod
    def _read(cls, fields):
        return cls(**{name: getattr(fields, name) for name, _ in fields._fields_})


@dataclass(frozen=True, slots=True)
class Progress:
    """Current global row cursor, unprocessed rows and successful pushes."""

    next: int
    remaining: int
    pushes: int
    aborted: bool


@dataclass(frozen=True, slots=True)
class Receipt:
    """Per-scan operation counts and wall time spent processing submitted tiles."""

    backend: str
    pushes: int
    launches: int
    block_threads: int
    products: int
    norm_products: int
    filtered: int
    considered: int
    replacements: int
    selected: int
    sentinels: int
    upload_bytes: int
    download_bytes: int
    issued_threads: int
    execution_ns: int

    @classmethod
    def _read(cls, raw):
        name = {_native.HOST: "host", _native.SIMX: "simx"}[raw.backend]
        return cls(name, **{k: getattr(raw, k) for k, _ in raw._fields_ if k != "backend"})


@dataclass(frozen=True, slots=True, eq=False)
class Result:
    """Query-major NumPy records with signed row and double score fields."""

    entries: np.ndarray
    receipt: Receipt

    @property
    def rows(self):
        return self.entries["row"]

    @property
    def scores(self):
        return self.entries["score"]
