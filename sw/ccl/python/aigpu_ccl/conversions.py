# SPDX-License-Identifier: Apache-2.0
"""Convert finite, dense NumPy tensors at the collective boundary."""

from __future__ import annotations

import ctypes as ct

import numpy as np

from . import _abi
from ._util import OVERFLOWS, array, choice, scalar_format


def encode(values: np.ndarray, dtype, *, overflow="saturate", library=None) -> np.ndarray:
    """Encode float32 values with ties-to-even rounding. uint16 means BF16 bits."""
    source = array(values, "values", dtype=np.dtype(np.float32))
    dtype = np.dtype(dtype)
    tag = scalar_format(dtype)
    mode = choice(overflow, OVERFLOWS, "overflow")
    api = _abi.library(library)
    packed = np.empty(source.shape, dtype=dtype)
    data = source.ctypes.data_as(ct.POINTER(ct.c_float))
    api.check(api.Encode(tag, mode, data, source.size, packed.ctypes.data, packed.nbytes))
    return packed


def decode(values: np.ndarray, *, library=None) -> np.ndarray:
    """Decode any supported finite collective array to a new float32 array."""
    source = array(values, "values")
    api = _abi.library(library)
    result = np.empty(source.shape, dtype=np.float32)
    data = result.ctypes.data_as(ct.POINTER(ct.c_float))
    api.check(api.Decode(scalar_format(source.dtype), source.ctypes.data, source.nbytes,
                         data, result.size))
    return result
