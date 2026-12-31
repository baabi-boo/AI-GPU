# SPDX-License-Identifier: Apache-2.0
"""Bounded little-endian tensor descriptions for rank-local shape inference."""

from __future__ import annotations

from dataclasses import dataclass
import struct

import numpy as np

from . import _abi
from ._util import (OPERATIONS, OVERFLOWS, REDUCTIONS, array, axis_index, choice, integer,
                    scalar_format, sequence)
from .request import Request

_HEADER = struct.Struct("<4s5Bb3B")
_SCHEMA = b"CTN1"
_ABSENT = 255
_BFLOAT = 6
_SINGLE_SOURCE = {"broadcast", "scatter", "send_receive"}
_GATHER = {"all_gather", "gather"}
_WHOLE = {"all_reduce", "reduce", "broadcast", "send_receive"}


def _dtype(tag):
    builtin = {0: np.float32, 1: np.float16, 2: np.uint16, 5: np.int8}
    if tag in builtin:
        return np.dtype(builtin[tag])
    if tag not in (3, 4, _BFLOAT):
        raise ValueError("unknown rank tensor dtype")
    try:
        import ml_dtypes
    except ImportError as error:
        raise TypeError("install ml_dtypes on all workers using this rank dtype") from error
    optional = {3: ml_dtypes.float8_e4m3fn, 4: ml_dtypes.float8_e5m2, _BFLOAT: ml_dtypes.bfloat16}
    return np.dtype(optional[tag])


def _storage(dtype):
    tag = scalar_format(dtype)
    if tag == 2 and dtype != np.dtype(np.uint16):
        return _BFLOAT
    return tag


@dataclass(frozen=True, slots=True)
class Identity:
    operation: int
    reduction: int
    overflow: int
    root: int
    destination: int


@dataclass(frozen=True, slots=True)
class Description:
    identity: Identity
    axis: int
    scalar: int
    shape: tuple[int, ...]
    lengths: tuple[int, ...]

    def encode(self):
        item = self.identity
        prefix = _HEADER.pack(_SCHEMA, item.operation, item.reduction, item.overflow, item.root,
                              item.destination, self.axis, self.scalar, len(self.shape),
                              len(self.lengths))
        values = self.shape + self.lengths
        return prefix + struct.pack(f"<{len(values)}Q", *values)

    @classmethod
    def read(cls, data):
        if len(data) < _HEADER.size:
            raise ValueError("truncated rank tensor header")
        schema, op, reduction, overflow, root, dest, axis, tag, dims, parts = _HEADER.unpack_from(data)
        if schema != _SCHEMA or dims > _abi.MAX_DIMENSIONS or parts > _abi.MAX_RANKS:
            raise ValueError("invalid rank tensor header")
        count = dims + parts
        if len(data) != _HEADER.size + count * 8:
            raise ValueError("incorrect rank tensor record length")
        if bool(dims) != (tag != _ABSENT):
            raise ValueError("inconsistent rank input descriptor")
        values = struct.unpack_from(f"<{count}Q", data, _HEADER.size)
        return cls(Identity(op, reduction, overflow, root, dest), axis, tag,
                   values[:dims], values[dims:])


def describe(operation, rank, size, source, *, axis=0, root=0, destination=0, lengths=None,
             reduction="sum", overflow="saturate"):
    """Validate local inputs and serialize a bounded descriptor for the shape round."""
    identity = Identity(choice(operation, OPERATIONS, "operation"),
                        choice(reduction, REDUCTIONS, "reduction"),
                        choice(overflow, OVERFLOWS, "overflow"),
                        integer(root, "root", size - 1),
                        integer(destination, "destination", size - 1))
    axis = integer(axis, "axis", _abi.MAX_DIMENSIONS - 1, -_abi.MAX_DIMENSIONS)
    tag, shape = _ABSENT, ()
    if operation in _SINGLE_SOURCE and rank != identity.root:
        if source is not None:
            raise ValueError("non-source rank expects None")
    else:
        value = array(source, "rank input")
        integer(value.ndim, "tensor dimensions", _abi.MAX_DIMENSIONS, 1)
        tag, shape = _storage(value.dtype), value.shape
    parts = ()
    if lengths is not None:
        row = sequence(lengths, "axis lengths", size, size)
        parts = tuple(integer(length, "length") for length in row)
    if operation == "all_to_all" and not parts:
        raise ValueError("all-to-all requires a destination count row")
    return Description(identity, axis, tag, shape, parts)


def infer(local, records):
    """Infer the single global request all ranks must compile."""
    entries = tuple(Description.read(data) for data in records)
    identity = local.identity
    operation = OPERATIONS[identity.operation]
    if any(item.identity != identity for item in entries):
        raise ValueError("ranks disagree on collective operation, endpoints or arithmetic")
    base = entries[identity.root]
    if not base.shape:
        raise ValueError("missing root input")
    axis = axis_index(local.axis, len(base.shape))
    sizes = []
    for rank, item in enumerate(entries):
        if axis_index(item.axis, len(base.shape)) != axis:
            raise ValueError("ranks disagree on tensor axis")
        if operation != "all_to_all" and item.lengths != local.lengths:
            raise ValueError("ranks disagree on partition lengths")
        if operation in _SINGLE_SOURCE and rank != identity.root:
            if item.shape:
                raise ValueError("unexpected non-root rank input")
            continue
        if item.scalar != base.scalar or len(item.shape) != len(base.shape):
            raise ValueError("ranks disagree on tensor dtype or dimensionality")
        variable = operation in _GATHER or operation == "all_to_all"
        for i, (left, right) in enumerate(zip(base.shape, item.shape)):
            if left != right and not (variable and i == axis):
                raise ValueError(f"rank {rank} has incompatible tensor shape")
        sizes.append(item.shape[axis])
        if operation == "all_to_all":
            if len(item.lengths) != len(entries) or sum(item.lengths) != item.shape[axis]:
                raise ValueError(f"rank {rank} destination counts do not cover input axis")
    shape = list(base.shape)
    lengths = local.lengths or None
    if operation in _GATHER:
        shape[axis] = sum(sizes)
        lengths = tuple(sizes)
    elif operation == "all_to_all":
        shape[axis] = 0
        lengths = tuple(item.lengths for item in entries)
    elif operation in _WHOLE and (axis or lengths):
        raise ValueError("whole tensor operation cannot partition the input")
    return Request(operation, _dtype(base.scalar), shape, axis, lengths,
                   REDUCTIONS[identity.reduction], OVERFLOWS[identity.overflow],
                   identity.root, identity.destination)
