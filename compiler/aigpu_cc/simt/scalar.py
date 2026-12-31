# SPDX-License-Identifier: Apache-2.0
"""Exact-value formatting, scalar rounding and common dense matrix epilogues."""

from __future__ import annotations

from fractions import Fraction
import math

import numpy as np

from ..ir import ArithmeticFault, DType, InvalidIR, Tensor
from ..ir.types import integer
from ..reference.arithmetic import activate
from ..tile.contraction import Contraction


def finite(value: int | float):
    if math.isnan(value):
        return "nan"
    if math.isinf(value):
        return "-inf" if value < 0 else "+inf"
    return value


def exact(value: Fraction | None) -> dict | None:
    if value is None:
        return None
    # Keep decimal representations as strings to avoid loss of precision in
    # clients that parse JSON numbers as IEEE binary64.
    return {"numerator": str(value.numerator), "denominator": str(value.denominator)}


def number(dtype: DType, bits: int) -> int | float:
    integer(bits, "scalar representation", 0, (1 << dtype.bits) - 1)
    if dtype.integral:
        return bits - (1 << dtype.bits) if dtype.bounds[0] < 0 and bits >> (dtype.bits - 1) else bits
    if dtype is DType.FP16:
        return float(np.uint16(bits).view(np.float16))
    if dtype is DType.BF16:
        bits <<= 16
    elif dtype is not DType.FP32:
        raise InvalidIR("unsupported floating accumulator encoding")
    return float(np.uint32(bits).view(np.float32))


def bits(dtype: DType, value: int | float) -> int:
    if dtype is DType.I32:
        return integer(value, "dot accumulator", *dtype.bounds) & 0xFFFF_FFFF
    if dtype is not DType.FP32:
        raise InvalidIR("unsupported dot result type")
    return int(np.float32(value).view(np.uint32))


def rounded(dtype: DType, value: int | float) -> int | float:
    if dtype is DType.I32:
        if not -(1 << 31) <= value < (1 << 31):
            raise ArithmeticFault("i32 dot accumulator overflow")
        return int(value)
    return float(np.float32(value))


def finish(product: Contraction, tensors: tuple[Tensor, ...], offset: int | None,
           value: int | float) -> tuple[int | float | None, int | float]:
    dtype = product.accumulator
    bias = None
    if offset is not None:
        raw = int.from_bytes(tensors[2].data[offset:offset + 4], "little")
        bias = number(dtype, raw)
        value = rounded(dtype, value + bias)
    kind = product.operation.options["activation"]
    if dtype.integral:
        if kind == "relu":
            value = max(0, value)
    else:
        value = float(activate(kind, np.asarray([value], dtype=np.float32))[0])
    return bias, value
