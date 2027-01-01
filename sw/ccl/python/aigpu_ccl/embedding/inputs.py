# SPDX-License-Identifier: Apache-2.0
"""Checked index and offsets arrays, repeated-index coalescing and routing maps."""

from __future__ import annotations

from dataclasses import dataclass
from math import prod

import numpy as np

from .._util import integer


def immutable(values):
    """Keep private bytes behind ndarray views, so neither input aliases nor writes survive."""
    return np.frombuffer(values.tobytes(order="C"), dtype=values.dtype).reshape(values.shape)


def _array(value, label, max_rank=8):
    if type(value) is not np.ndarray or not value.flags.c_contiguous:
        raise TypeError(f"{label} must be a plain C-contiguous NumPy array")
    dtype = value.dtype
    if not dtype.isnative or dtype.metadata is not None or dtype.fields or dtype.subdtype:
        raise TypeError(f"{label} requires a native, plain scalar dtype")
    if value.ndim > max_rank or any(axis > (1 << 31) - 1 for axis in value.shape):
        raise ValueError(f"unsupported {label} shape")
    return value


def numeric(value, shape, label):
    # Unpooled upstream appends the feature dimension to up to
    # eight ID dimensions. The exact shape check remains mandatory.
    result = _array(value, label, max_rank=9)
    if result.shape != shape or result.dtype != np.dtype("f4"):
        raise ValueError(f"{label} must be FP32 with shape {shape}")
    # An idle owner can have room for the gathered query matrix
    # without a second mask of its shape. Both extrema propagate
    # NaNs and together expose infinities of either sign.
    if result.size and (not np.isfinite(result.min()) or not np.isfinite(result.max())):
        raise ValueError(f"{label} contains a nonfinite element")
    return result


def indices(value, name, maximum):
    result = _array(value, name)
    if result.dtype.kind not in ("i", "u") or result.dtype.itemsize not in (4, 8):
        raise TypeError(f"{name} must be 32- or 64-bit integers")
    if result.size and (int(result.min()) < 0 or int(result.max()) > maximum):
        raise ValueError(f"{name} is outside [0, {maximum}]")
    return result


@dataclass(frozen=True, slots=True)
class Shape:
    """The worker's index shape and proposed output layout."""

    indices: tuple[int, ...]
    bags: int | None
    width: int

    @property
    def tokens(self):
        return prod(self.indices)

    @property
    def rows(self):
        return self.tokens if self.bags is None else self.bags

    @property
    def output(self):
        if self.bags is None:
            return self.indices + (self.width,)
        return self.bags, self.width

    @property
    def routing_bytes(self):
        """Admission charge covering offsets, ID sorting, permutations and multiplicities."""
        return 144 * self.tokens + 32 * (self.rows + 1)


def _shape(options, ids, offsets, limits):
    data = _array(ids, "indices")
    integer(data.size, "token count", limits.tokens)
    if options.pool == "none":
        if offsets is not None:
            raise ValueError("unpooled lookups do not take offsets")
        return Shape(data.shape, None, options.table.width)
    if data.ndim != 1:
        raise ValueError("pooling requires a flat index array")
    offsets = _array(offsets, "offsets")
    if offsets.ndim != 1:
        raise ValueError("offsets must be a vector")
    count = integer(offsets.size - 1, "bag count", limits.bags)
    return Shape(data.shape, count, options.table.width)


def _bags(shape, offsets, active):
    if shape.bags is None:
        return active, None
    boundaries = indices(offsets, "offsets", shape.tokens)
    if int(boundaries[0]) or int(boundaries[-1]) != shape.tokens:
        raise ValueError("offsets must start at zero and include the final token count")
    if np.any(boundaries[1:] < boundaries[:-1]):
        raise ValueError("offsets must be nondecreasing")
    # A token at an equal boundary belongs to the first later bag
    # whose terminal offset strictly exceeds its position.
    rows = np.searchsorted(boundaries[1:], active, side="right")
    count = np.bincount(rows, minlength=shape.bags)
    return immutable(rows), immutable(count)


@dataclass(frozen=True, slots=True, eq=False)
class Batch:
    """Only unpadded positions are routed. Maintain original order for ties and pullbacks."""

    shape: Shape
    active: np.ndarray
    output_rows: np.ndarray
    lengths: np.ndarray | None
    weights: np.ndarray | None
    identifiers: np.ndarray

    @classmethod
    def prepare(cls, options, ids, offsets, weights, limits, budget):
        shape = _shape(options, ids, offsets, limits)
        budget.admit(shape.routing_bytes)
        raw = indices(ids, "indices", options.table.rows - 1).reshape(-1)
        if options.padding is None:
            active = np.arange(raw.size, dtype=np.intp)
        else:
            active = np.flatnonzero(raw != options.padding)
        active = immutable(active)
        rows, lengths = _bags(shape, offsets, active)
        if options.weighted:
            data = numeric(weights, shape.indices, "sample weights")
            weights = immutable(data.reshape(-1)[active])
        elif weights is not None:
            raise ValueError("unweighted lookups do not take sample weights")
        selected = immutable(raw[active].astype(np.uint32))
        return cls(shape, active, rows, lengths, weights, selected)


@dataclass(frozen=True, slots=True, eq=False)
class Outbound:
    """One wire request per distinct ID on this source, ordered by destination then ID."""

    identifiers: np.ndarray
    frequencies: np.ndarray
    positions: np.ndarray
    counts: tuple[int, ...]

    @classmethod
    def build(cls, batch, table, limits):
        ids, assignment, frequencies = np.unique(batch.identifiers, return_inverse=True,
                                                  return_counts=True)
        integer(ids.size, "outgoing requests", limits.requests)
        destinations = table._destinations(ids)
        counts = np.bincount(destinations, minlength=table.size)
        order = np.argsort(destinations, kind="stable")
        inverse = np.empty_like(order)
        inverse[order] = np.arange(order.size)
        positions = inverse[assignment.reshape(-1)]
        return cls(immutable(ids[order]), immutable(frequencies[order].astype(np.uint32)),
                   immutable(positions), tuple(map(int, counts)))

    def packets(self):
        result = np.empty((self.identifiers.size, 2), dtype="<u4")
        result[:, 0] = self.identifiers
        result[:, 1] = self.frequencies
        return result.view(np.int8)
