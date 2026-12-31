# SPDX-License-Identifier: Apache-2.0
"""KV cache geometry, memory accounting and deterministic sizing."""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from .errors import ResourceLimit, check, integer

MAX_PAGES = 1 << 20
MAX_CONTEXT = 1 << 30
CACHE_DTYPES = {"f32": np.dtype("<f4"), "f16": np.dtype("<f2"),
                "bf16": np.dtype("<u2"), "i8": np.dtype("i1")}


def ceil_div(n, d):
    return (n + d - 1) // d


@dataclass(frozen=True, slots=True)
class Geometry:
    layers: int
    heads: int
    key_width: int
    value_width: int
    page_size: int = 16
    dtype: str = "f16"

    def __post_init__(self):
        integer(self.layers, "layers", 1, 4096)
        integer(self.heads, "kv heads", 1, 65536)
        integer(self.key_width, "key width", 1, 65536)
        integer(self.value_width, "value width", 1, 65536)
        integer(self.page_size, "page size", 1, 4096)
        check(isinstance(self.dtype, str) and self.dtype in CACHE_DTYPES, "unsupported cache dtype")
        for field in ("layers", "heads", "key_width", "value_width", "page_size"):
            object.__setattr__(self, field, int(getattr(self, field)))

    @property
    def storage_type(self):
        return CACHE_DTYPES[self.dtype]

    @property
    def token_bytes(self):
        vectors = self.layers * self.heads
        data = (self.key_width + self.value_width) * self.storage_type.itemsize
        return vectors * (data + (8 if self.dtype == "i8" else 0))

    @property
    def page_bytes(self):
        return self.token_bytes * self.page_size

    def pages_for(self, length):
        return ceil_div(integer(length, "token count"), self.page_size)

    def resident(self, pages):
        return integer(pages, "page count") * self.page_bytes

    def fit(self, budget):
        return integer(budget, "cache budget") // self.page_bytes

    def vector_shape(self, count, *, value=False):
        channels = self.value_width if value else self.key_width
        return integer(count, "token count"), self.heads, channels

    def storage_shape(self, pages, *, value=False):
        return (integer(pages, "page count"), self.layers, *self.vector_shape(self.page_size, value=value))

    def as_record(self):
        return {**asdict(self), "bytes_per_token": self.token_bytes, "bytes_per_page": self.page_bytes}


@dataclass(frozen=True, slots=True)
class Capacity:
    geometry: Geometry
    pages: int
    resident_bytes: int
    slack_bytes: int
    guard_bytes: int
    max_context: int
    max_sequences: int

    @classmethod
    def plan(cls, geometry, budget, max_context, *, guard_bytes=0, requested=None):
        check(isinstance(geometry, Geometry), "cache geometry required")
        total = integer(budget, "budget", 1)
        guard = integer(guard_bytes, "guard bytes", 0, total)
        context = integer(max_context, "max context", 1, MAX_CONTEXT)
        available = total - guard
        pages = min(geometry.fit(available), MAX_PAGES)
        if requested is not None:
            requested = integer(requested, "requested pages", 1, MAX_PAGES)
            check(requested <= pages, "requested pages exceed budget", ResourceLimit)
            pages = requested
        per_sequence = geometry.pages_for(context)
        check(pages >= per_sequence,
              f"one {context}-token sequence requires {geometry.resident(per_sequence)} bytes",
              ResourceLimit)
        size = geometry.resident(pages)
        return cls(geometry, pages, size, available - size, guard, context, pages // per_sequence)

    def batch_pages(self, lengths):
        return sum(self.geometry.pages_for(n) for n in lengths)

    def fragmentation(self, lengths):
        lengths = tuple(integer(x, "sequence length") for x in lengths)
        reserved = self.batch_pages(lengths) * self.geometry.page_size
        wasted = reserved - sum(lengths)
        return {"reserved_tokens": reserved, "unused_tokens": wasted,
                "unused_bytes": wasted * self.geometry.token_bytes,
                "fraction": wasted / reserved if reserved else 0.0}


def encode_bf16(values):
    with np.errstate(over="ignore", invalid="ignore"):
        f32 = np.ascontiguousarray(values, dtype="<f4")
    check(np.isfinite(f32).all(), "non-finite bfloat16 input")
    bits = f32.view("<u4")
    upper = (bits + np.uint32(0x7fff) + ((bits >> 16) & 1)) >> 16
    check(not np.any((upper & 0x7f80) == 0x7f80), "bfloat16 overflow")
    return upper.astype("<u2")


def decode_bf16(words):
    check(words.dtype == np.dtype("<u2"), "invalid bfloat16 storage")
    return (words.astype("<u4") << 16).view("<f4")


def encode_symmetric(values):
    """Independent power-preserving vector scales. Zero rows use a unit scale."""
    with np.errstate(over="ignore"):
        f32 = np.asarray(values, dtype=np.float32)
    check(np.isfinite(f32).all(), "non-finite int8 input")
    peaks = np.max(np.abs(f32), axis=-1, keepdims=True)
    scales = np.where(peaks == 0, np.float32(1),
                      np.maximum(peaks / np.float32(127), np.finfo(np.float32).smallest_subnormal))
    # max_float / 127 rounds upward in binary32. Reconstructing the
    # largest code with that scale would turn a finite input into infinity.
    ceiling = np.nextafter(np.finfo(np.float32).max / np.float32(127), np.float32(0))
    scales = np.minimum(scales, ceiling)
    encoded = np.rint(f32 / scales).clip(-127, 127).astype(np.int8)
    return encoded, scales
