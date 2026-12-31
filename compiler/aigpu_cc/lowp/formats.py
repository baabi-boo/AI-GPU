# SPDX-License-Identifier: Apache-2.0
"""Finite low-precision data and microscale encodings used by packed TensorIR."""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
import math
import struct

from ..ir.tensor import ArithmeticFault
from ..ir.types import InvalidIR, integer


FP32_MAX = float.fromhex("0x1.fffffep127")


def _positive(value: float, label: str):
    if type(value) not in (int, float) or not 0 <= value <= FP32_MAX:
        raise ArithmeticFault(f"{label} must be nonnegative, finite and in FP32 range")


def _float32(value: int | float) -> float:
    if type(value) not in (int, float) or not -FP32_MAX <= value <= FP32_MAX:
        raise ArithmeticFault("expected a finite number in FP32 range")
    return struct.unpack("<f", struct.pack("<f", value))[0]


@dataclass(frozen=True, slots=True)
class Encoding:
    exponent: int
    fraction: int
    bias: int
    largest: int

    @property
    def bits(self):
        return 1 + self.exponent + self.fraction

    @property
    def sign(self):
        return 1 << (self.bits - 1)

    @property
    def mask(self):
        return self.sign * 2 - 1

    def decode(self, code: int) -> float:
        """Decode an exact binary value, preserving the sign bit even on zero."""
        integer(code, "element code", 0, self.mask)
        positive = code & (self.sign - 1)
        if positive > self.largest:
            raise ArithmeticFault(f"reserved nonfinite element code 0x{code:02x}")
        field, tail = divmod(positive, 1 << self.fraction)
        mantissa = tail + (1 << self.fraction if field else 0)
        exponent = max(1, field) - self.bias - self.fraction
        magnitude = math.ldexp(mantissa, exponent)
        return -magnitude if code & self.sign else magnitude

    @property
    def maximum(self):
        return self.decode(self.largest)

    @property
    def smallest(self):
        return self.decode(1)

    @property
    def subnormals(self):
        return (1 << self.fraction) - 1


class Element(str, Enum):
    E2M1 = "e2m1"
    E2M3 = "e2m3"
    E3M2 = "e3m2"
    E4M3 = "e4m3"
    E5M2 = "e5m2"

    @property
    def encoding(self) -> Encoding:
        return _FIELDS[self]

    @property
    def magnitudes(self) -> tuple[float, ...]:
        return _book(self)[0]

    @property
    def midpoints(self) -> tuple[float, ...]:
        return _book(self)[1]

    def decode(self, code: int, scale: float = 1.0) -> float:
        factor = _float32(scale)
        _positive(factor, "scale")
        value = self.encoding.decode(code) * factor
        return _float32(value)

    def encode(self, value: float, scale: float = 1.0) -> int:
        """Nearest-even quantization of a finite FP32 input with finite saturation."""
        value = _float32(value)
        factor = _float32(scale)
        _positive(factor, "scale")
        positive = abs(value)
        sign = self.encoding.sign if math.copysign(1, value) < 0 else 0
        if not positive:
            return sign
        if not factor:
            raise ArithmeticFault("zero scale cannot encode a nonzero value")
        # Scaled bin boundaries are exact binary64 products for every
        # supported encoding and finite FP32 scale. Compare before division
        # so ties at shared exponent boundaries stay exact.
        low = 0
        high = self.encoding.largest
        while low < high:
            mid = (low + high) // 2
            threshold = self.midpoints[mid] * factor
            if positive > threshold or (positive == threshold and mid & 1):
                low = mid + 1
            else:
                high = mid
        while low and self.magnitudes[low] * factor > FP32_MAX:
            low -= 1
        return sign | low


_FIELDS = {
    Element.E2M1: Encoding(2, 1, 1, 7),
    Element.E2M3: Encoding(2, 3, 1, 31),
    Element.E3M2: Encoding(3, 2, 3, 31),
    Element.E4M3: Encoding(4, 3, 7, 126),
    Element.E5M2: Encoding(5, 2, 15, 123),
}


@lru_cache(maxsize=len(Element))
def _book(kind: Element):
    field = kind.encoding
    values = tuple(field.decode(n) for n in range(field.largest+1))
    boundaries = tuple((a+b) * .5 for a, b in zip(values, values[1:]))
    return values, boundaries


class Scale(str, Enum):
    E8M0 = "e8m0"
    E4M3 = "e4m3"

    @property
    def neutral(self):
        return 127 if self is Scale.E8M0 else 56

    @property
    def lowest(self):
        return 0 if self is Scale.E8M0 else 1

    @property
    def highest(self):
        return 254 if self is Scale.E8M0 else 126

    def decode(self, code: int) -> float:
        integer(code, "scale code", 0, 255)
        if code > self.highest:
            raise ArithmeticFault(f"invalid {self.value} scale 0x{code:02x}")
        if self is Scale.E8M0:
            return math.ldexp(1, code - 127)
        return Element.E4M3.encoding.decode(code)

    @property
    def values(self):
        return _factors(self)


@lru_cache(maxsize=len(Scale))
def _factors(kind: Scale):
    return tuple(kind.decode(i) for i in range(kind.highest+1))


class Format(str, Enum):
    """Logical precision. The physical value and scale tensors contain unsigned bytes."""

    MXFP4 = "mxfp4"
    NVFP4 = "nvfp4"
    MXFP6_E2M3 = "mxfp6_e2m3"
    MXFP6_E3M2 = "mxfp6_e3m2"
    MXFP8 = "mxfp8"
    MXBF8 = "mxbf8"

    @classmethod
    def parse(cls, value: Format | str) -> Format:
        if type(value) is cls:
            return value
        if type(value) is str:
            try:
                return cls(value)
            except ValueError:
                pass
        raise InvalidIR(f"expected a packed format from {tuple(f.value for f in cls)}")

    @property
    def element(self) -> Element:
        return {
            Format.MXFP4: Element.E2M1,
            Format.NVFP4: Element.E2M1,
            Format.MXFP6_E2M3: Element.E2M3,
            Format.MXFP6_E3M2: Element.E3M2,
            Format.MXFP8: Element.E4M3,
            Format.MXBF8: Element.E5M2,
        }[self]

    @property
    def scale(self) -> Scale:
        return Scale.E4M3 if self is Format.NVFP4 else Scale.E8M0

    @property
    def group(self):
        return 16 if self is Format.NVFP4 else 32

    @property
    def bits(self):
        return self.element.encoding.bits

    @property
    def group_bytes(self):
        return self.group * self.bits // 8

    @property
    def cluster(self):
        """Minimum consecutive elements occupying an integral byte count."""
        return 8 // math.gcd(8, self.bits)

    @property
    def capacities(self):
        return _capacities(self)

    def choose(self, maximum: float) -> int:
        """Smallest positive factor covering the absolute maximum, saturating at both ends."""
        _positive(maximum, "block maximum")
        if maximum == 0:
            return self.scale.neutral
        result = bisect_left(self.capacities, maximum)
        return min(self.scale.highest, max(self.scale.lowest, result))

    def describe(self):
        return {
            "format": self.value,
            "element": self.element.value,
            "scale": self.scale.value,
            "group": self.group,
            "element_bits": self.bits,
            "bytes_per_complete_group": self.group_bytes + 1,
            "max_element": self.element.encoding.maximum,
            "min_positive_element": self.element.encoding.smallest,
            "neutral_scale": self.scale.neutral,
            "min_positive_scale": self.scale.decode(self.scale.lowest),
            "max_scale": self.scale.decode(self.scale.highest),
        }


@lru_cache(maxsize=len(Format))
def _capacities(kind: Format):
    return tuple(kind.element.encoding.maximum * value for value in kind.scale.values)
