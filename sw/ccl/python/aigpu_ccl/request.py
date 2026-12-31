# SPDX-License-Identifier: Apache-2.0
"""Immutable tensor shapes and collective planning budgets."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass

import numpy as np

from . import _abi
from ._util import (ALGORITHMS, OPERATIONS, OVERFLOWS, REDUCTIONS, axis_index, choice,
                    integer, scalar_format, sequence)


def partition(values, name):
    return tuple(integer(n, "extent") for n in sequence(values, name, minimum=1))


def count_matrix(values):
    rows = sequence(values, "all-to-all rows", minimum=1)
    matrix = tuple(partition(row, "all-to-all columns") for row in rows)
    if any(len(row) != len(rows) for row in matrix):
        raise ValueError("all-to-all counts must form a square matrix")
    return matrix


@dataclass(frozen=True, slots=True)
class Request:
    """Describe a collective independently of the device topology.

    A gather or scatter uses the full tensor shape. An all-to-all uses
    zero as the exchange extent and a square source-by-destination matrix.
    """
    operation: str
    dtype: np.dtype
    shape: tuple[int, ...]
    axis: int = 0
    lengths: tuple[int, ...] | tuple[tuple[int, ...], ...] | None = None
    reduction: str = "sum"
    overflow: str = "saturate"
    root: int = 0
    destination: int = 0

    def __post_init__(self):
        choice(self.operation, OPERATIONS, "operation")
        choice(self.reduction, REDUCTIONS, "reduction")
        choice(self.overflow, OVERFLOWS, "overflow")
        shape = sequence(self.shape, "tensor shape", _abi.MAX_DIMENSIONS, 1)
        dtype = np.dtype(self.dtype)
        scalar_format(dtype)
        object.__setattr__(self, "dtype", dtype)
        object.__setattr__(self, "shape", tuple(integer(n, "extent") for n in shape))
        object.__setattr__(self, "axis", axis_index(self.axis, len(shape)))
        object.__setattr__(self, "root", integer(self.root, "root", _abi.MAX_RANKS - 1))
        dest = integer(self.destination, "destination", _abi.MAX_RANKS - 1)
        object.__setattr__(self, "destination", dest)
        if self.operation == "all_to_all":
            if self.shape[self.axis] or self.lengths is None:
                raise ValueError("all-to-all requires a zero axis placeholder and counts")
            object.__setattr__(self, "lengths", count_matrix(self.lengths))
        elif self.operation in ("all_gather", "reduce_scatter", "gather", "scatter"):
            if self.lengths is not None:
                sizes = partition(self.lengths, "axis partition")
                if sum(sizes) != self.shape[self.axis]:
                    raise ValueError("partition does not cover the tensor axis")
                object.__setattr__(self, "lengths", sizes)
        elif self.axis or self.lengths is not None:
            raise ValueError("whole tensor operations require axis zero and no lengths")

    def _native(self):
        result = _abi.Request()
        result.struct_size = ct.sizeof(result)
        result.operation = OPERATIONS.index(self.operation)
        result.type = scalar_format(self.dtype)
        result.reduction = REDUCTIONS.index(self.reduction)
        result.overflow = OVERFLOWS.index(self.overflow)
        result.root = self.root
        result.destination = self.destination
        result.dimensions = len(self.shape)
        result.axis = self.axis
        result.shape[:len(self.shape)] = self.shape
        if self.lengths is not None:
            values = self.lengths
            if self.operation == "all_to_all":
                values = tuple(n for row in values for n in row)
            result.length_count = len(values)
            result.lengths = (_abi.Size * len(values))(*values)
        return result


@dataclass(frozen=True, slots=True)
class Options:
    """Unset limits use the defaults of the selected C library."""

    algorithm: str = "automatic"
    packet_bytes: int | None = None
    segment_limit: int | None = None
    transfer_limit: int | None = None
    rank_bytes: int | None = None
    total_bytes: int | None = None

    def _native(self, api):
        result = api.query(_abi.Options, api.DefaultOptions)
        result.algorithm = choice(self.algorithm, ALGORITHMS, "algorithm")
        for name in ("packet_bytes", "segment_limit", "transfer_limit", "rank_bytes", "total_bytes"):
            value = getattr(self, name)
            if value is not None:
                setattr(result, name, integer(value, name))
        return result

    @classmethod
    def _from(cls, item):
        return cls(ALGORITHMS[item.algorithm], item.packet_bytes, item.segment_limit,
                   item.transfer_limit, item.rank_bytes, item.total_bytes)

    @classmethod
    def defaults(cls, *, library=None):
        return cls._from(cls()._native(_abi.library(library)))
