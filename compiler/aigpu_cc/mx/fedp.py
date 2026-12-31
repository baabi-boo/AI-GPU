# SPDX-License-Identifier: Apache-2.0
"""Integer diagnostics for a two-register TFR fused exponent dot product.

The B2 tile reduces four 16-bit product lanes and an FP32 accumulator
per micro-op. This independent model exposes the alignment losses and
the single rounding boundary that differ from an ascending scalar dot.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import lru_cache
import struct

from ..ir import ArithmeticFault, InvalidIR
from ..ir.types import integer
from ..lowp.formats import Format
from .instruction import Instruction


# TFR's internal exponent origin includes both the FP32 bias and
# exponent-position bias. The lane alignment field adds accumulator
# headroom above it, with zero representing the lowest shift priority.
_EXP_ORIGIN = 127 + 128
_HEADROOM = 3
_ACC_WIDTH = 25 + 2 + _HEADROOM
_ZERO = 1 - _ACC_WIDTH
_U32 = (1 << 32) - 1


def floating(word: int):
    return struct.unpack("<f", integer(word, "FP32 word", 0, _U32).to_bytes(4, "little"))[0]


def checked_scale(kind: Format, code: int) -> int:
    """Map the logical scale to the unsigned TFR metadata byte."""
    integer(code, "scale byte", 0, 255)
    if code > kind.scale.highest:
        raise ArithmeticFault(f"{kind.value} has a reserved scale byte 0x{code:02x}")
    if kind is Format.NVFP4:
        if code == 0:
            return kind.scale.neutral
        if code < 8:
            raise ArithmeticFault("NVFP4 TFR does not support subnormal scales")
    return code


def checked_word(kind: Format, word: int, scale: int) -> int:
    """Validate one source register against the packed TensorIR finite domain."""
    integer(word, "MX source word", 0, _U32)
    checked_scale(kind, scale)
    if kind is Format.NVFP4:
        return word if scale else 0
    encoding = kind.element.encoding
    mask = encoding.sign - 1
    for shift in range(0, 32, encoding.bits):
        value = (word >> shift) & mask
        if value > encoding.largest:
            raise ArithmeticFault(f"{kind.value} has a reserved element 0x{value:02x}")
        field = value >> encoding.fraction
        if max(field, 1) - encoding.bias + scale - 127 > 127:
            raise ArithmeticFault(f"{kind.value} scaled element exceeds FP32 range")
    return word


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


_EMPTY = Lane(0, _ZERO)


@lru_cache(maxsize=4)
def _symbols(kind: Format):
    """Signed integer significands and exponents indexed by the raw source encoding."""
    field = kind.element.encoding
    radix = 1 << field.fraction
    table = []
    for value in range(field.mask + 1):
        exponent, remainder = divmod(value & (field.sign-1), radix)
        magnitude = remainder + (radix if exponent else 0)
        table.append((-magnitude if value & field.sign else magnitude, max(1, exponent) - field.bias))
    return table


def _truncate(value: int, distance: int):
    return -(abs(value) >> distance) if value < 0 else value >> distance


def _fp8(table, shift, a, b, scales):
    # Hardware selects the exponent of a nonzero product. Explicit
    # zero handling also avoids negative shifts for a masked operand.
    x, ex = table[a & 255]
    y, ey = table[b & 255]
    p = (x*y) << shift
    ep = ex+ey
    x, ex = table[a >> 8]
    y, ey = table[b >> 8]
    q = (x*y) << shift
    eq = ex+ey
    if not p and not q:
        return _EMPTY
    if not p:
        total, largest = q, eq
    elif not q:
        total, largest = p, ep
    else:
        largest = max(ep, eq)
        total = _truncate(p, largest-ep) + _truncate(q, largest-eq)
        if not total and ep == eq:
            return _EMPTY
    # One extra carry bit is reserved for the sum of the pair. A lane
    # emptied by truncation can still set the collective exponent.
    exponent = largest + (_EXP_ORIGIN+1-25) + 1 + scales
    return Lane(_truncate(total, 1), max(exponent, _ZERO))


def _fp4(table, a, b, sa, sb, nv):
    if nv:
        # E4M3 scale significands are folded into the four multipliers.
        multiplier = (8 + (sa & 7)) * (8 + (sb & 7))
        scale_exp = (sa >> 3) + (sb >> 3)
        lane_exp = 0
        correction = -22
    else:
        multiplier = 1
        scale_exp = 0
        lane_exp = sa + sb - 254
        correction = -12
    terms = []
    for shift in range(0, 16, 4):
        x, ex = table[(a >> shift) & 15]
        y, ey = table[(b >> shift) & 15]
        if x and y:
            terms.append(((x*y*multiplier) << 11, ex+ey))
    if not terms:
        return _EMPTY
    largest = max(e for _, e in terms)
    total = sum(_truncate(value, largest-e) for value, e in terms)
    if not total:
        return _EMPTY
    term_exponent = 32 + correction + scale_exp + largest
    bias = _EXP_ORIGIN + 2 - 25 + _ACC_WIDTH - 1
    field = (term_exponent + bias + correction + lane_exp) & 1023
    return Lane(total, field + _ZERO)


def _carry(word: int):
    field = (word >> 23) & 255
    if field == 255:
        raise ArithmeticFault("MX accumulator must be finite")
    fraction = (word & 0x7fffff) | ((1 << 23) if field else 0)
    if not fraction:
        return _EMPTY
    exponent = max(1, field) - 127 - 23 + _EXP_ORIGIN + 24 - 25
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
        return {**asdict(self), "value": self.value}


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
    if exponent >= 255:
        raise ArithmeticFault("scaled TFR partial sum exceeds FP32 range")
    word = 1 << 31 if total < 0 else 0
    if exponent > 0:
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


def _combine(terms: tuple[Lane, ...]) -> Reduction:
    position = max(term.exponent for term in terms)
    # The four product lanes have 23 magnitude bits and the accumulator
    # carries 24. Keep two or one guard positions before shifting.
    shifted = tuple(term.align(position, 1 if i == 4 else 2) for i, term in enumerate(terms))
    aligned, discarded = zip(*shifted, strict=True)
    rounded = _round(sum(aligned), position, any(discarded))
    return Reduction(terms, aligned, discarded, rounded)


def _pair(entry, kind, scale):
    if type(entry) is not tuple or len(entry) != 2:
        raise InvalidIR("one TFR input requires two 32-bit words")
    return tuple(checked_word(kind, word, scale) for word in entry)


def fedp(matrix: Instruction, left: tuple[int, int], right: tuple[int, int],
         scale_a: int, scale_b: int, accumulator: int = 0):
    """Inspect one output lane of one micro-op, with two source words per operand.

    At most sixteen consecutive products feed the micro-op. Group alignment
    guarantees that they share one scale on each side. A zero NVFP4 scale
    has its input words zeroed before the metadata is replaced by unity.
    """
    if type(matrix) is not Instruction:
        raise InvalidIR("expected a checked MX instruction")
    kind = matrix.format
    a = _pair(left, kind, scale_a)
    b = _pair(right, kind, scale_b)
    sa = checked_scale(kind, scale_a)
    sb = checked_scale(kind, scale_b)
    carry = _carry(integer(accumulator, "FP32 accumulator", 0, _U32))
    return _fedp(kind, a, b, sa, sb, carry)


def _fedp(kind, left, right, sa, sb, carry):
    """Inner path after register and scale validation."""
    table = _symbols(kind)
    terms = []
    for a, b in zip(left, right, strict=True):
        for offset in (0, 16):
            x = (a >> offset) & 65535
            y = (b >> offset) & 65535
            if kind is Format.MXFP8 or kind is Format.MXBF8:
                shift = 16 if kind is Format.MXFP8 else 18
                terms.append(_fp8(table, shift, x, y, sa+sb-254))
            else:
                terms.append(_fp4(table, x, y, sa, sb, kind is Format.NVFP4))
    return _combine((*terms, carry))
