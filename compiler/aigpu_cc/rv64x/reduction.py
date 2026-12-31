# SPDX-License-Identifier: Apache-2.0
"""TFR four-lane reduction from aligned products and an FP32 carry.

This is the shared fixed-width boundary for dense and block-scaled
inputs. Element pairing and scale processing happen before this step.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
import struct

from ..ir import ArithmeticFault, InvalidIR
from ..ir.types import integer


# TFR's internal exponent origin includes both the FP32 bias and
# exponent-position bias. The lane alignment field adds accumulator
# headroom above it, with zero representing the lowest shift priority.
EXP_ORIGIN = 127 + 128
_HEADROOM = 3
ACC_WIDTH = 25 + 2 + _HEADROOM
ZERO_POSITION = 1 - ACC_WIDTH
U32 = (1 << 32) - 1


def floating(word: int):
    return struct.unpack("<f", integer(word, "FP32 word", 0, U32).to_bytes(4, "little"))[0]


@dataclass(frozen=True, slots=True)
class Lane:
    """Signed pre-alignment significand and biased exponent for one half-word."""

    significand: int
    exponent: int

    def align(self, exponent: int, extra: int):
        magnitude = abs(self.significand) << extra
        distance = exponent - self.exponent
        kept = magnitude >> distance
        discarded = kept << distance != magnitude
        return (-kept if self.significand < 0 else kept), discarded


EMPTY = Lane(0, ZERO_POSITION)


def carry(word: int):
    field = (integer(word, "FP32 carry", 0, U32) >> 23) & 255
    if field == 255:
        raise ArithmeticFault("TFR accumulator must be finite")
    fraction = (word & 0x7fffff) | ((1 << 23) if field else 0)
    if not fraction:
        return EMPTY
    exponent = max(1, field) - 127 - 23 + EXP_ORIGIN + 24 - 25
    return Lane(-fraction if word >> 31 else fraction, exponent)


@dataclass(frozen=True, slots=True)
class Rounding:
    total: int
    position: int
    retained: int
    guard: bool
    sticky: bool
    increment: bool
    exponent: int
    word: int

    @property
    def value(self):
        return floating(self.word)

    def describe(self):
        value = self.value
        return {**asdict(self), "value": value if math.isfinite(value) else str(value)}


def _round(total: int, position: int, sticky: bool):
    if not total:
        return Rounding(0, position, 0, False, sticky, False, 0, 0)
    msb = abs(total).bit_length()-1
    exponent = position + msb - 128
    distance = msb-23
    if distance > 0:
        kept, rest = divmod(abs(total), 1 << distance)
        half = 1 << (distance-1)
        guard = rest >= half
        sticky |= bool(rest & (half-1))
    else:
        kept = abs(total) << -distance
        guard = False
    increment = guard and (sticky or bool(kept & 1))
    rounded = kept + int(increment)
    if rounded == 1 << 24:
        rounded >>= 1
        exponent += 1
    exponent = (exponent + 512) % 1024 - 512
    word = 1 << 31 if total < 0 else 0
    if exponent >= 255:
        word |= 0x7f800000
    elif exponent > 0:
        word |= (exponent << 23) | (rounded & 0x7fffff)
    # Underflow flushes to signed zero at each micro-op boundary.
    return Rounding(total, position, kept, guard, sticky, increment, exponent, word)


@dataclass(frozen=True, slots=True)
class Reduction:
    lanes: tuple[Lane, ...]
    aligned: tuple[int, ...]
    lost: tuple[bool, ...]
    rounding: Rounding

    def describe(self):
        return {
            "products": [asdict(lane) for lane in self.lanes[:-1]],
            "accumulator": asdict(self.lanes[-1]),
            "aligned": self.aligned,
            "discarded_bits": self.lost,
            "rounding": self.rounding.describe(),
        }


def combine(terms: tuple[Lane, ...]) -> Reduction:
    if len(terms) != 5:
        raise InvalidIR("TFR requires four product lanes and an FP32 carry")
    position = max(term.exponent for term in terms)
    # The four product lanes have 23 magnitude bits and the accumulator
    # carries 24. Keep two or one guard positions before shifting.
    shifted = tuple(term.align(position, 1 if i == 4 else 2) for i, term in enumerate(terms))
    aligned, discarded = zip(*shifted, strict=True)
    rounded = _round(sum(aligned), position, any(discarded))
    return Reduction(terms, aligned, discarded, rounded)
