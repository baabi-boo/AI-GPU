# SPDX-License-Identifier: Apache-2.0
"""Bounded-memory packing, magnitude pruning and bit-preserving expansion."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

import numpy as np

from ..ir import ArithmeticFault, DType, InvalidIR, Layout, Tensor
from .geometry import Geometry, PATTERNS, alternatives, positions


class Mode(str, Enum):
    EXACT = "exact"
    MAGNITUDE = "magnitude"
    WEIGHTED = "weighted"


def raw(tensor: Tensor):
    """Logical strided view of raw storage, including BF16 and signed bytes."""
    spec = tensor.type
    words = np.frombuffer(tensor.data, dtype=f"<u{spec.dtype.bytes}")
    return words.reshape(spec.physical_shape).transpose(spec.storage_order)


def numeric(words, kind: DType):
    if kind is DType.BF16:
        return (words.astype("<u4") << 16).view("<f4")
    if kind is DType.FP16:
        return words.view("<f2")
    if kind is DType.I8:
        return words.view("i1")
    return words


def _tensor(values, spec):
    return Tensor(spec, values.transpose(spec.storage_order).tobytes())


def _windows(g):
    """Yield up to 16K groups, without requiring physically contiguous rows."""
    size = 16384
    common = g.groups - (g.final < 4)
    for start in range(0, g.rows*common, size):
        indices = np.arange(start, min(start+size, g.rows*common))
        rows, groups = np.divmod(indices, common)
        yield np.unravel_index(rows, g.prefix), groups, 4
    if g.final < 4:
        for start in range(0, g.rows, size):
            rows = np.arange(start, min(g.rows, start+size))
            yield np.unravel_index(rows, g.prefix), np.full_like(rows, common), g.final


def _check_masks(masks: Tensor, g: Geometry):
    if (type(masks) is not Tensor or masks.type.shape != g.masks.shape
            or masks.type.dtype != DType.U8):
        raise InvalidIR("invalid mask tensor for sparse geometry")
    data = raw(masks)
    valid = {}
    for rows, groups, width in _windows(g):
        if width not in valid:
            table = np.zeros(256, dtype=np.bool_)
            table[list(alternatives(width))] = True
            valid[width] = table
        words = data[(*rows, groups)]
        bad = np.flatnonzero(~valid[width][words])
        if len(bad):
            i = bad[0]
            point = tuple(int(index[i]) for index in (*rows, groups))
            raise ArithmeticFault(f"illegal 2:4 mask {int(words[i]):#04x} at {point}, width {width}")


def _lookup():
    table = np.zeros((16, 2), dtype=np.uint8)
    for mask in PATTERNS:
        table[mask] = positions(mask)
    table.setflags(write=False)
    return table


_OFFSETS = _lookup()


def _pairs(masks, geometry):
    for rows, groups, width in _windows(geometry):
        selected = _OFFSETS[masks[(*rows, groups)]]
        for rank in range(min(width, 2)):
            yield (*rows, 4*groups + selected[:, rank]), (*rows, 2*groups + rank)


@dataclass(frozen=True, slots=True)
class Packed:
    """Two typed tensors and their contracted length. Validate every selector on construction."""

    values: Tensor
    masks: Tensor
    length: int
    geometry: Geometry = field(init=False)

    def __post_init__(self):
        if type(self.values) is not Tensor or type(self.masks) is not Tensor:
            raise InvalidIR("expected sparse values and mask tensors")
        g = Geometry.checked(self.values.type, self.masks.type, self.length)
        _check_masks(self.masks, g)
        object.__setattr__(self, "geometry", g)

    def unpack(self, *, layout: Layout | None = None):
        spec = self.geometry.source
        if layout is not None:
            spec = spec.relayout(layout)
        stored = raw(self.values)
        dense = np.zeros(spec.shape, dtype=stored.dtype)
        for target, source in _pairs(raw(self.masks), self.geometry):
            dense[target] = stored[source]
        return _tensor(dense, spec)

    def locate(self, point: tuple[int, ...]):
        g = self.geometry
        g.source.byte_offset(point)
        index = (*point[:-1], point[-1]//4)
        address = self.masks.type.byte_offset(index)
        mask = self.masks.data[address]
        slot = g.compressed_index(point[-1], mask)
        offset = None if slot is None else self.values.type.byte_offset((*point[:-1], slot))
        return {
            "coordinates": point, "mask_byte": address, "mask": mask, "bit": point[-1]%4,
            "selected": g.selected(index[-1], mask), "slot": slot, "value_byte": offset,
        }

    def describe(self):
        counts = np.zeros(16, dtype=np.int64)
        data = raw(self.masks)
        for rows, groups, _ in _windows(self.geometry):
            counts += np.bincount(data[(*rows, groups)], minlength=16)
        return {
            **self.geometry.describe(), "value_sha256": self.values.digest(),
            "mask_sha256": self.masks.digest(), "mask_layout": self.masks.type.layout.value,
            "mask_counts": {f"{k:04b}": int(counts[k]) for k in PATTERNS},
        }


def select(source: Tensor, masks: Tensor, *, layout: Layout | None = None):
    """Gather from an arbitrary dense matrix using an existing pattern."""
    if type(source) is not Tensor:
        raise InvalidIR("expected a dense matrix")
    geometry = Geometry(source.type)
    _check_masks(masks, geometry)
    target = geometry.values if layout is None else geometry.values.relayout(layout)
    values = raw(source)
    dense = np.empty(target.shape, dtype=values.dtype)
    for origin, destination in _pairs(raw(masks), geometry):
        dense[destination] = values[origin]
    return Packed(_tensor(dense, target), masks, geometry.length)


def _scores(block, kind, mode, importance, cols):
    if mode is Mode.EXACT:
        # Signed zero and NaN payloads count as stored values for bit-exact packing.
        return (block != 0).astype(np.float64)
    numbers = numeric(block, kind).astype(np.float64)
    if not np.isfinite(numbers).all():
        raise ArithmeticFault("magnitude pruning requires finite source elements")
    if importance is None:
        return np.abs(numbers)
    return np.abs(numbers)*importance[cols]


def pack(source: Tensor, *, mode: str | Mode = Mode.EXACT, importance: Tensor | None = None,
         layout: Layout | None = None) -> Packed:
    """Retain at most two coordinates in each consecutive group along K.

    Exact mode succeeds only if every omitted value has an all-zero bit
    representation. Approximate modes preserve the retained bits and break
    equal scores toward the lower column. Weighted scores use one positive
    FP32 multiplier per feature, shared by every output row.
    """
    if type(source) is not Tensor:
        raise InvalidIR("expected a matrix to pack")
    try:
        mode = Mode(mode)
    except (TypeError, ValueError) as exc:
        raise InvalidIR("expected exact, magnitude or weighted pruning") from exc
    geometry = Geometry(source.type)
    if mode is Mode.WEIGHTED:
        if (type(importance) is not Tensor or importance.type.dtype is not DType.FP32
                or importance.type.shape != (geometry.length,)):
            raise InvalidIR("weighted packing requires one FP32 multiplier per K")
        importance = importance.array()
        for start in range(0, geometry.length, 65536):
            part = importance[start:start+65536]
            if not np.all(np.isfinite(part) & (part > 0)):
                raise InvalidIR("importance multipliers must be finite and positive")
    elif importance is not None:
        raise InvalidIR("importance multipliers require weighted pruning")
    values = raw(source)
    spec = geometry.values if layout is None else geometry.values.relayout(layout)
    packed = np.empty(spec.shape, dtype=values.dtype)
    masks = np.empty(geometry.masks.shape, dtype=np.uint8)
    for rows, groups, width in _windows(geometry):
        cols = 4*groups[:, None]+np.arange(width)
        block = values[(*[r[:, None] for r in rows], cols)]
        scores = _scores(block, source.type.dtype, mode, importance, cols)
        if mode is Mode.EXACT and width > 2:
            bad = np.flatnonzero(np.count_nonzero(scores, axis=1) > 2)
            if len(bad):
                i = bad[0]
                point = tuple(int(index[i]) for index in (*rows, groups))
                raise ArithmeticFault(f"group {point} has more than two occupied 2:4 positions")
        if width <= 2:
            masks[(*rows, groups)] = 3
            for j in range(width):
                packed[(*rows, 2*groups+j)] = block[:, j]
            continue
        selected = np.sort(np.argsort(-scores, axis=1, kind="stable")[:, :2], axis=1)
        masks[(*rows, groups)] = (1 << selected[:, 0]) | (1 << selected[:, 1])
        for j in range(2):
            packed[(*rows, 2*groups+j)] = block[np.arange(len(groups)), selected[:, j]]
    return Packed(_tensor(packed, spec), _tensor(masks, geometry.masks), geometry.length)
