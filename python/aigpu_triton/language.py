# SPDX-License-Identifier: Apache-2.0
"""Kernel-language symbols.

The compiler resolves these primitives in a restricted Python syntax tree.
Calling a device operation from ordinary Python is an error. The integer
helpers are also available for computing host launch sizes.
"""

from __future__ import annotations

from dataclasses import dataclass

from aigpu_cc.ir import DType

from .contracts import LanguageError, integral, positive


class constexpr:
    """Mark a parameter for specialization before TensorIR construction."""


int1 = DType.BOOL
int8 = DType.I8
uint8 = DType.U8
int32 = DType.I32
float16 = DType.FP16
bfloat16 = DType.BF16
float32 = DType.FP32


def cdiv(value: int, divisor: int) -> int:
    """Ceiling division by a positive compile-time integer."""
    value = integral(value, "dividend")
    divisor = positive(divisor, "divisor")
    return -((-value) // divisor)


def next_power_of_2(value: int) -> int:
    value = positive(value, "power-of-two input")
    return positive(1 << (value - 1).bit_length(), "rounded power of two")


def packed_width(length: int, format: str) -> int:
    """Count packed bytes along K, including a final partial byte."""
    from .microscale import precision
    bits = precision(format).bits
    return (positive(length, "logical length") * bits + 7) // 8


def scale_count(length: int, format: str) -> int:
    """Count scale bytes per line of packed data."""
    from .microscale import precision
    return cdiv(positive(length, "logical length"), precision(format).group)


def sparse_width(length: int) -> int:
    """Number of stored 2:4 coefficients per row, excluding implicit tail zeros."""
    from aigpu_cc.sparse import compressed_length
    return compressed_length(positive(length, "sparse length"))


def sparse_groups(length: int) -> int:
    """Number of one-byte selectors per sparse row."""
    return cdiv(positive(length, "sparse length"), 4)


def conv_length(pixels, taps, *, stride=1, dilation=1, before=0, after=0):
    """Output extent of one spatial axis with independent front and back padding."""
    from aigpu_cc.conv import Axis
    return Axis(pixels, taps, stride, dilation, before, after).outputs


def conv_remainder(pixels, taps, *, stride=1, dilation=1, before=0, after=0):
    """Remainder needed to restore the original extent with conv_transpose2d."""
    from aigpu_cc.conv import Axis
    return Axis(pixels, taps, stride, dilation, before, after).remainder


@dataclass(frozen=True, slots=True)
class Primitive:
    name: str

    def __call__(self, *args, **kwargs):
        raise LanguageError(f"tl.{self.name} is available only inside a compiled kernel")


def __getattr__(name: str):
    if name.startswith("_"):
        raise AttributeError(name)
    from .primitives import INTRINSICS
    if name in INTRINSICS:
        return Primitive(name)
    raise AttributeError(name)


def __dir__():
    from .primitives import INTRINSICS
    return sorted(set(globals()).union(INTRINSICS))
