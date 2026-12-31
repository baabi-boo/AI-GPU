# SPDX-License-Identifier: Apache-2.0
"""Vectorized finite codecs. Operations here consume one bounded tile at a time."""

from __future__ import annotations

from functools import lru_cache
import math

import numpy as np

from ..ir.tensor import ArithmeticFault
from ..ir.types import InvalidIR, integer
from .formats import Element, Format, FP32_MAX, Scale


LANES = 65536


def _read_codes(raw):
    codes = np.asarray(raw)
    if codes.ndim < 1 or codes.dtype != np.uint8 or not 1 <= codes.size <= LANES:
        raise InvalidIR("expected 1–65536 unsigned byte entries")
    return codes


def pack_codes(codes, element: Element):
    """Pack each last-axis line low bit first, padding the high bits with zero."""
    data = _read_codes(codes)
    encoding = element.encoding
    _check_elements(data, element)
    if encoding.bits == 8:
        return data.copy()
    if encoding.bits == 4:
        low = data[..., ::2].copy()
        count = data.shape[-1] // 2
        low[..., :count] |= data[..., 1::2] << 4
        return low
    # FP6 occupies 3 bytes per 4 values. Slices sharing each destination
    # byte have non-overlapping fields.
    n = data.shape[-1]
    packed = np.zeros((*data.shape[:-1], (6*n + 7)//8), dtype=np.uint8)
    first, second, third = (packed[..., i::3] for i in range(3))
    first[...] = data[..., 0::4]
    first[..., :second.shape[-1]] |= data[..., 1::4] << 6
    second[...] = data[..., 1::4] >> 2
    second[..., :third.shape[-1]] |= data[..., 2::4] << 4
    third[...] = data[..., 2::4] >> 4
    third[..., :n//4] |= data[..., 3::4] << 2
    return packed


def unpack_codes(raw, element: Element, length: int):
    """Unpack complete lines or group-aligned windows and verify the final unused bits."""
    data = _read_codes(raw)
    length = integer(length, "window length", 1, LANES)
    bits = element.encoding.bits
    width = (length * bits + 7) // 8
    if data.shape[-1] != width or data.size // width * length > LANES:
        raise InvalidIR("unexpected byte width or unpacked tile exceeds 65536 entries")
    padding = width * 8 - length * bits
    if padding and np.any(data[..., -1] > (255 >> padding)):
        raise ArithmeticFault("nonzero high padding bits in packed line")
    if bits == 8:
        _check_elements(data, element)
        return data.copy()
    result = np.empty((*data.shape[:-1], length), dtype=np.uint8)
    if bits == 4:
        result[..., ::2] = data & 15
        result[..., 1::2] = data[..., :length//2] >> 4
        return result
    first, second, third = (data[..., i::3] for i in range(3))
    result[..., 0::4] = first & 63
    result[..., 1::4] = (first[..., :second.shape[-1]] >> 6) | ((second & 15) << 2)
    result[..., 2::4] = (second[..., :third.shape[-1]] >> 4) | ((third & 3) << 4)
    result[..., 3::4] = third[..., :length//4] >> 2
    return result


def _check_elements(codes, element: Element):
    field = element.encoding
    if np.any(codes > field.mask) or np.any((codes & (field.sign - 1)) > field.largest):
        raise ArithmeticFault(f"invalid {element.value} code")


def _check_finite(values, name: str):
    if not np.all(np.isfinite(values)):
        raise ArithmeticFault(f"nonfinite {name}")


@lru_cache(maxsize=len(Element))
def _element_tables(element: Element):
    magnitudes = np.asarray(element.magnitudes, dtype=np.float64)
    boundaries = np.asarray(element.midpoints, dtype=np.float64)
    signed = np.zeros(element.encoding.mask + 1, dtype=np.float64)
    signed[:len(magnitudes)] = magnitudes
    base = element.encoding.sign
    signed[base:base+len(magnitudes)] = -magnitudes
    return magnitudes, boundaries, signed


@lru_cache(maxsize=len(Scale))
def _factors(kind: Scale):
    return np.asarray(kind.values, dtype=np.float64)


@lru_cache(maxsize=len(Format))
def _capacity(kind: Format):
    return np.asarray(kind.capacities, dtype=np.float64)


def choose_factors(maxima, kind: Format):
    """One code per group, with a canonical neutral scale for all-zero blocks."""
    values = np.asarray(maxima)
    if values.ndim < 1 or values.dtype != np.float32 or not 1 <= values.size <= LANES:
        raise InvalidIR("expected nonempty bounded FP32 maxima")
    _check_finite(values, "block maximum")
    if np.any(values < 0):
        raise ArithmeticFault("negative block maximum")
    codes = np.searchsorted(_capacity(kind), values, side="left")
    np.clip(codes, kind.scale.lowest, kind.scale.highest, out=codes)
    codes[values == 0] = kind.scale.neutral
    return codes.astype(np.uint8)


def group_factors(scales, kind: Format, shape: tuple[int, ...]):
    """Broadcast block factors without assuming the final group is full."""
    codes = _read_codes(scales)
    if (not shape or any(type(n) is not int or not 1 <= n <= LANES for n in shape)
            or math.prod(shape) > LANES):
        raise InvalidIR("invalid factor tile shape")
    length = shape[-1]
    count = (length + kind.group - 1) // kind.group
    if codes.shape != (*shape[:-1], count):
        raise InvalidIR("scale tile does not match the packed values")
    if np.any(codes > kind.scale.highest):
        raise ArithmeticFault(f"invalid {kind.scale.value} scale code")
    selected = np.arange(length) // kind.group
    return _factors(kind.scale)[codes[..., selected]]


def choose_groups(values, kind: Format):
    _check_source(values)
    starts = np.arange(0, values.shape[-1], kind.group)
    maxima = np.maximum.reduceat(np.abs(values), starts, axis=-1)
    return choose_factors(maxima, kind)


def _check_source(data):
    if data.ndim < 1 or data.dtype != np.float32 or not 1 <= data.size <= LANES:
        raise InvalidIR("expected 1–65536 FP32 inputs")
    _check_finite(data, "quantization input")


def encode_scaled(values, factors, element: Element):
    """Quantize FP32 values using exact binary64 products of factors and midpoints."""
    _check_source(values)
    if factors.shape != values.shape or factors.dtype != np.float64:
        raise InvalidIR("one FP64 factor per input required")
    _check_finite(factors, "microscale")
    if np.any(factors < 0) or np.any(factors > FP32_MAX):
        raise ArithmeticFault("microscale outside finite FP32 range")
    if np.any((factors == 0) & (values != 0)):
        raise ArithmeticFault("zero scale cannot encode a nonzero value")
    levels, breaks, _ = _element_tables(element)
    target = np.abs(values).astype(np.float64)
    sign = np.where(np.signbit(values), element.encoding.sign, 0).astype(np.uint8)
    # Every representable level has a monotonic interval. Search the
    # scaled boundaries directly instead of rounding a quotient to FP32.
    lower = np.zeros(values.shape, dtype=np.int32)
    # With a legal NVFP4 zero scale every bin boundary is zero.
    # Restrict zero targets to their signed-zero code before tie-breaking.
    upper = np.where(target == 0, 0, element.encoding.largest).astype(np.int32)
    for _ in range(element.encoding.largest.bit_length()):
        active = lower < upper
        mid = (lower + upper) >> 1
        threshold = breaks[np.minimum(mid, len(breaks)-1)] * factors
        above = (target > threshold) | ((target == threshold) & ((mid & 1) != 0))
        np.copyto(lower, mid + 1, where=active & above)
        np.copyto(upper, mid, where=active & ~above)
    # If the nearest candidate would overflow FP32, its immediate
    # predecessor cannot exceed the finite input.
    lower -= (levels[lower] * factors > FP32_MAX)
    return lower.astype(np.uint8) | sign


def encode_groups(values, scales, kind: Format):
    _check_source(values)
    factors = group_factors(scales, kind, values.shape)
    return pack_codes(encode_scaled(values, factors, kind.element), kind.element)


def decode_groups(raw, scales, kind: Format, length: int):
    codes = unpack_codes(raw, kind.element, length)
    factors = group_factors(scales, kind, codes.shape)
    numbers = _element_tables(kind.element)[2][codes] * factors
    if np.any(np.abs(numbers) > FP32_MAX):
        raise ArithmeticFault("scaled element exceeds FP32 range")
    with np.errstate(under="ignore"):
        return numbers.astype(np.float32)
