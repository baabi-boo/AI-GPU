# SPDX-License-Identifier: Apache-2.0
"""Integer diagnostics for a two-register TFR fused exponent dot product.

The B2 tile reduces four 16-bit product lanes and an FP32 accumulator
per micro-op. This independent model exposes the alignment losses and
the single rounding boundary that differ from an ascending scalar dot.
"""

from __future__ import annotations

from functools import lru_cache

from ..ir import ArithmeticFault, InvalidIR
from ..ir.types import integer
from ..lowp.formats import Format
from ..rv64x.reduction import (
    ACC_WIDTH, EMPTY, EXP_ORIGIN, U32, ZERO_POSITION, Lane, Reduction, Rounding,
    carry as fp32_carry, combine, floating,
)
from .instruction import Instruction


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
    integer(word, "MX source word", 0, U32)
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
        return EMPTY
    if not p:
        total, largest = q, eq
    elif not q:
        total, largest = p, ep
    else:
        largest = max(ep, eq)
        total = _truncate(p, largest-ep) + _truncate(q, largest-eq)
        if not total and ep == eq:
            return EMPTY
    # One extra carry bit is reserved for the sum of the pair. A lane
    # emptied by truncation can still set the collective exponent.
    exponent = largest + (EXP_ORIGIN+1-25) + 1 + scales
    return Lane(_truncate(total, 1), max(exponent, ZERO_POSITION))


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
        return EMPTY
    largest = max(e for _, e in terms)
    total = sum(_truncate(value, largest-e) for value, e in terms)
    if not total:
        return EMPTY
    term_exponent = 32 + correction + scale_exp + largest
    bias = EXP_ORIGIN + 2 - 25 + ACC_WIDTH - 1
    field = (term_exponent + bias + correction + lane_exp) & 1023
    return Lane(total, field + ZERO_POSITION)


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
    carry = fp32_carry(accumulator)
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
    reduced = combine((*terms, carry))
    if reduced.rounding.exponent >= 255:
        raise ArithmeticFault("scaled TFR partial sum exceeds FP32 range")
    return reduced
