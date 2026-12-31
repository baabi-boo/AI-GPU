# SPDX-License-Identifier: Apache-2.0
"""Validate host values before narrowing to ABI types."""

from __future__ import annotations

from itertools import islice
import operator

import numpy as np

from . import _abi

ALGORITHMS = ("automatic", "ring", "double_tree", "hierarchical", "pairwise")
REDUCTIONS = ("sum", "product", "minimum", "maximum", "mean")
OVERFLOWS = ("saturate", "reject")
OPERATIONS = ("all_reduce", "reduce", "broadcast", "reduce_scatter", "all_gather",
              "all_to_all", "scatter", "gather", "send_receive")
FABRICS = ("local", "d2d", "pcie", "network")
TYPES = ("f32", "f16", "bf16", "e4m3fn", "e5m2", "i8")


def integer(value, name, upper=_abi.MAX_SIZE, lower=0):
    if isinstance(value, (bool, np.bool_)):
        raise TypeError(f"{name} must be an integer, got bool")
    try:
        number = operator.index(value)
    except TypeError as exc:
        raise TypeError(f"{name} must be an integer") from exc
    if not lower <= number <= upper:
        raise ValueError(f"{name} must be in [{lower}, {upper}], got {number}")
    return number


def axis_index(axis, dimensions):
    return integer(axis, "axis", dimensions - 1, -dimensions) % dimensions


def sequence(values, name, maximum=_abi.MAX_RANKS, minimum=0):
    if isinstance(values, (str, bytes, bytearray, dict, set, frozenset)):
        raise TypeError(f"expected an ordered sequence for {name}")
    try:
        items = tuple(islice(values, maximum + 1))
    except TypeError as exc:
        raise TypeError(f"expected a sequence for {name}") from exc
    if not minimum <= len(items) <= maximum:
        if minimum == maximum:
            raise ValueError(f"{name} requires {maximum} entries")
        raise ValueError(f"{name} requires {minimum} to {maximum} entries")
    return items


def choice(value, choices, name):
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f"{name} must be one of {', '.join(choices)}")
    return choices.index(value)


def instance(value, kind, name):
    if not isinstance(value, kind):
        raise TypeError(f"{name} must be {kind.__name__}")
    return value


def scalar_format(dtype):
    """Return the CCL scalar type. uint16 explicitly denotes raw BF16 bits."""
    dtype = np.dtype(dtype)
    if not np.little_endian or not dtype.isnative:
        raise TypeError("CCL arrays require native little-endian storage")
    if dtype.hasobject or dtype.fields or dtype.subdtype or dtype.metadata:
        raise TypeError("expected a plain CCL scalar type")
    if dtype == np.dtype(np.float32):
        return 0
    if dtype == np.dtype(np.float16):
        return 1
    if dtype == np.dtype(np.uint16):
        return 2
    if dtype == np.dtype(np.int8):
        return 5
    if dtype.type.__module__ == "ml_dtypes":
        formats = {("bfloat16", 2): 2, ("float8_e4m3fn", 1): 3, ("float8_e5m2", 1): 4}
        tag = formats.get((dtype.name, dtype.itemsize))
        if tag is not None:
            return tag
    raise TypeError(f"unsupported CCL scalar {dtype}")


def array(value, name, *, writable=False, shape=None, dtype=None):
    if type(value) is not np.ndarray:
        raise TypeError(f"{name} must be a numpy.ndarray")
    scalar_format(value.dtype)
    if not value.flags.c_contiguous or not value.flags.aligned:
        raise ValueError(f"{name} must be aligned and C-contiguous")
    if writable and not value.flags.writeable:
        raise ValueError(f"{name} must be writable")
    if dtype is not None and value.dtype != dtype:
        raise TypeError(f"{name} requires {dtype}, got {value.dtype}")
    if shape is not None and value.shape != shape:
        raise ValueError(f"{name} requires shape {shape}, got {value.shape}")
    return value


def operand(value, layout, dtype, name, *, output=False):
    if layout.shape is None:
        if value is not None:
            raise ValueError(f"{name} must be None on this rank")
        return None
    checked = array(value, name, shape=layout.shape, dtype=dtype, writable=output)
    if checked.nbytes != layout.bytes:
        raise ValueError(f"{name} byte count differs from plan")
    return checked


def location(value):
    if value is None:
        return None, 0
    return value.ctypes.data, value.nbytes
