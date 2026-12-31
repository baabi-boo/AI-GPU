# SPDX-License-Identifier: Apache-2.0
"""Validate logical index layouts before crossing the B2 embedding ABI."""

from __future__ import annotations

from dataclasses import dataclass
import math

import torch

from ..kernels.execution import (
    FLOATS, check, dims, integer, scalar, select,
)
from ..nn.base import boolean
from ..precision import FORMATS, Plane, encoding

MODES = ("lookup", "sum", "mean", "max")


@dataclass(frozen=True, slots=True)
class Renorm:
    """Clip only referenced rows. A successful call returns replacements."""

    max_norm: float
    order: float = 2.0
    epsilon: float = 1e-7

    def __post_init__(self):
        bound = scalar(self.max_norm, "maximum norm", low=2. ** -149)
        eps = scalar(self.epsilon, "normalization epsilon", low=0.)
        if isinstance(self.order, float) and self.order == math.inf:
            order = math.inf
        else:
            order = scalar(self.order, "norm order", low=1.)
        object.__setattr__(self, "max_norm", bound)
        object.__setattr__(self, "order", order)
        object.__setattr__(self, "epsilon", eps)


def padding(value, rows):
    if value is None:
        return None
    return integer(value, "padding index", -rows, rows - 1) % rows


def _dense(t, name):
    check(type(t) in (torch.Tensor, torch.nn.Parameter) and t.layout == torch.strided
          and not t.is_nested, f"expected a dense tensor for {name}")
    check(t.device.type in ("cpu", "aigpu"), f"unsupported {name} device")
    return t


def _indices(t, name):
    _dense(t, name)
    check(t.dtype in (torch.int32, torch.int64), f"{name} must be int32 or int64")
    check(t.ndim <= 31, f"too many axes for {name}")
    for n in t.shape:
        integer(n, name, 0)
    integer(t.numel(), f"{name} elements", 0)


def _read(t):
    return t.detach().resolve_neg().to(device="cpu", dtype=torch.int64, copy=True,
                                        memory_format=torch.contiguous_format).view(-1)


def _floating(value, name, shape, device):
    _dense(value, name)
    check(value.device == device, f"{name} must be on {device}")
    check(value.dtype in FLOATS, f"{name} must be FP16, BF16 or FP32")
    check(tuple(value.shape) == shape, f"{name} must have shape {shape}")


@dataclass(frozen=True, slots=True)
class Table:
    rows: int
    width: int
    dtype: torch.dtype
    format: str | None
    columns: bool
    multiplier: float

    @classmethod
    def inspect(cls, value, device):
        if isinstance(value, Plane):
            value._validate()
            check(len(value.shape) == 2, "a packed table needs two dimensions")
            return cls(*value.shape, torch.float32, value.format, value.column_major, value.scale)
        _dense(value, "weight")
        shape = dims(value, "weight", minimum=2, maximum=2)
        _floating(value, "weight", shape, device)
        return cls(*shape, value.dtype, None, False, 0.)

    @property
    def shape(self):
        return self.rows, self.width

    @property
    def code(self):
        return 0 if self.format is None else FORMATS.index(self.format)

    @property
    def volumes(self):
        if self.format is None:
            return self.rows * self.width * 4, 0
        n, k = (self.width, self.rows) if self.columns else self.shape
        payload, scales = encoding(self.format).pitch(k)
        return payload * n, scales * n


@dataclass(frozen=True, slots=True)
class Layout:
    mode: str
    device: torch.device
    table: Table
    index_shape: tuple[int, ...]
    bags: int
    explicit_end: bool
    pad: int | None
    sample_dtype: torch.dtype | None
    renorm: Renorm | None

    @classmethod
    def infer(cls, weight, indices, offsets, samples, *, mode, padding_idx,
              include_last_offset, renorm):
        select(mode, MODES, "embedding mode")
        boolean(include_last_offset, "include_last_offset")
        check(renorm is None or isinstance(renorm, Renorm), "expected a Renorm configuration")
        _indices(indices, "indices")
        device = indices.device
        table = Table.inspect(weight, device)
        if mode == "lookup":
            check(offsets is None and not include_last_offset, "lookup does not use offsets")
            bags = 0
        elif indices.ndim == 2:
            check(offsets is None and not include_last_offset, "fixed-size bags do not use offsets")
            bags = integer(indices.size(0), "fixed-size bag count")
        else:
            check(indices.ndim == 1, "expected a token vector or a matrix of fixed-size bags")
            _indices(offsets, "offsets")
            check(offsets.device == device and offsets.ndim == 1,
                  "offsets must be a vector on the index device")
            bags = integer(offsets.numel() - int(include_last_offset), "bag count")
        if samples is not None:
            check(mode == "sum", "sample weights require sum mode")
            _floating(samples, "sample weights", tuple(indices.shape), device)
        return cls(mode, device, table, tuple(indices.shape), bags, include_last_offset,
                   padding(padding_idx, table.rows), None if samples is None else samples.dtype,
                   renorm)

    @property
    def tokens(self):
        return math.prod(self.index_shape)

    @property
    def capacity(self):
        return min(self.tokens, self.table.rows)

    @property
    def output_shape(self):
        if self.mode == "lookup":
            return (*self.index_shape, self.table.width)
        return self.bags, self.table.width

    @property
    def volume(self):
        return math.prod(self.output_shape)

    @property
    def offset_count(self):
        return self.bags + 1 if self.bags else 0

    def verify(self, weight, indices, offsets, samples, upstream):
        actual = type(self).infer(weight, indices, offsets, samples, mode=self.mode,
                                  padding_idx=self.pad, include_last_offset=self.explicit_end,
                                  renorm=self.renorm)
        check(self == actual, "embedding input metadata changed")
        if upstream is not None:
            _floating(upstream, "upstream", self.output_shape, self.device)

    def routes(self, indices, offsets):
        ids = _read(indices)
        if ids.numel():
            lo, hi = torch.aminmax(ids)
            if lo.item() < 0 or hi.item() >= self.table.rows:
                raise IndexError(f"embedding index outside [0, {self.table.rows})")
        if self.mode == "lookup":
            return ids.to(torch.uint32), None
        if offsets is None:
            edges = torch.arange(self.offset_count, device="cpu", dtype=torch.int64)
            edges.mul_(self.index_shape[1])
        else:
            edges = _read(offsets)
            if not self.explicit_end:
                edges = torch.cat((edges, edges.new_tensor([self.tokens])))
            check(edges[0].item() == 0 and edges[-1].item() == self.tokens,
                  "offsets must start at zero and cover every token")
            check(not bool((edges[1:] < edges[:-1]).any()), "offsets must be nondecreasing")
        return ids.to(torch.uint32), edges.to(torch.uint32)


@dataclass(frozen=True, slots=True)
class Derivatives:
    table: bool = False
    samples: bool = False
    sparse: bool = False
    by_frequency: bool = False

    def __post_init__(self):
        for key in ("table", "samples", "sparse", "by_frequency"):
            boolean(getattr(self, key), key)
        check(self.table or not (self.sparse or self.by_frequency),
              "sparse and frequency options require a table derivative")

    @property
    def names(self):
        return tuple(key for key in ("table", "samples") if getattr(self, key))

    def validate(self, layout):
        check(not self.samples or layout.sample_dtype is not None, "no sample weights to differentiate")
        return self

    def counts(self, layout, winners):
        shape = layout.table
        dtable = (layout.capacity if self.sparse else shape.rows) * shape.width if self.table else 0
        row_ids = layout.capacity if self.sparse or layout.renorm is not None else 0
        updated = layout.capacity * shape.width if layout.renorm is not None else 0
        result = (layout.volume, dtable, layout.tokens if self.samples else 0, row_ids, updated,
                  layout.volume if winners else 0)
        check(all(n <= ((1 << 63) - 1) // 4 for n in result), "embedding result too large")
        return result
