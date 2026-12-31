# SPDX-License-Identifier: Apache-2.0
"""Closed storage type vocabulary for mapped tensors and their portable archives."""

from __future__ import annotations

from enum import Enum
from importlib import import_module

import numpy as np


class Scalar(str, Enum):
    """Little-endian element encodings. Optional floats need ml_dtypes for arithmetic."""

    BOOL = "bool"
    I8 = "int8"
    I16 = "int16"
    I32 = "int32"
    I64 = "int64"
    U8 = "uint8"
    U16 = "uint16"
    U32 = "uint32"
    U64 = "uint64"
    F16 = "float16"
    F32 = "float32"
    F64 = "float64"
    C64 = "complex64"
    C128 = "complex128"
    BF16 = "bfloat16"
    E4M3FN = "float8_e4m3fn"
    E5M2 = "float8_e5m2"

    @property
    def width(self):
        """Bytes per value, available even without optional native dtypes."""
        if self is Scalar.BF16:
            return 2
        if self in (Scalar.E4M3FN, Scalar.E5M2):
            return 1
        return np.dtype(self.value).itemsize

    @property
    def optional(self):
        return self in (Scalar.BF16, Scalar.E4M3FN, Scalar.E5M2)

    @property
    def bits(self):
        """Unsigned raw elements, or opaque 16-byte records for complex128."""
        return np.dtype(f"<u{self.width}" if self.width <= 8 else "V16")

    @property
    def dtype(self):
        """Return the numeric NumPy dtype without changing the stored encoding."""
        if self.optional:
            try:
                package = import_module("ml_dtypes")
                return np.dtype(getattr(package, self.value)).newbyteorder("<")
            except (ImportError, AttributeError) as error:
                raise ImportError(f"{self.value} requires ml_dtypes or raw bit transfers") from error
        return np.dtype(self.value).newbyteorder("<")

    @classmethod
    def parse(cls, value):
        """Accept canonical labels or equivalent plain little-endian NumPy types."""
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            try:
                return cls(value)
            except ValueError:
                pass
        if value is None:
            raise TypeError("missing tensor dtype")
        dtype = np.dtype(value)
        if (dtype.fields is not None or dtype.subdtype is not None or dtype.metadata is not None
                or dtype.hasobject):
            raise TypeError("tensor storage requires a plain scalar dtype")
        try:
            kind = cls(dtype.name)
        except ValueError:
            raise TypeError(f"unsupported tensor dtype {dtype}") from None
        if kind.dtype != dtype:
            raise TypeError(f"expected little-endian {kind.value}")
        return kind


def checked_array(value, *, writable=False):
    """Avoid implicit dtype promotion, masked values and unsupported memory layouts."""
    if not isinstance(value, np.ndarray) or np.ma.isMaskedArray(value):
        raise TypeError("expected an unmasked NumPy array")
    result = np.asarray(value)
    if result.dtype.hasobject or result.dtype.metadata is not None:
        raise TypeError("object and metadata-bearing dtypes are not supported")
    if writable and (not result.flags.writeable or not result.flags.c_contiguous):
        raise ValueError("output array must be writable and C contiguous")
    return result
