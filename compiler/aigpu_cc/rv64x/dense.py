# SPDX-License-Identifier: Apache-2.0
"""TFR lane diagnostics for a half-warp K slice of a dense matrix instruction."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from ..ir import ArithmeticFault, InvalidIR
from ..ir.types import integer
from .matrix import MatrixType
from .reduction import EMPTY, EXP_ORIGIN, U32, Lane, Reduction, carry, combine


_INFINITY = 0x7f800000
_NEG_INFINITY = 0xff800000
_NAN = 0x7fc00000
_SPECIAL = {_NAN: "nan", _INFINITY: "+inf", _NEG_INFINITY: "-inf"}


def signed(word: int):
    """The raw i32 accumulator is held in an FPR, without a numeric conversion."""
    return word - (1 << 32) if word & (1 << 31) else word


def _vector(vector: tuple[int, int]):
    if type(vector) is not tuple or len(vector) != 2:
        raise InvalidIR("TFR dense reduction takes two packed words per operand")
    for word in vector:
        integer(word, "dense source word", 0, U32)


@lru_cache(maxsize=8192)
def _decode(bits: int, fraction: int):
    """A signed integer significand, unbiased exponent and optional exceptional class."""
    field, mantissa = divmod(bits & 0x7fff, 1 << fraction)
    negative = bool(bits >> 15)
    largest = (1 << (15-fraction))-1
    if field == largest:
        tag = _NAN if mantissa else (_NEG_INFINITY if negative else _INFINITY)
        return 0, 0, tag
    significand = mantissa | (1 << fraction if field else 0)
    exponent = max(1, field) - largest//2
    return (-significand if negative else significand), exponent, None


def _multiply(a: int, b: int, fraction: int):
    aa, ea, sa = _decode(a, fraction)
    bb, eb, sb = _decode(b, fraction)
    if sa is not None or sb is not None:
        if (sa == _NAN or sb == _NAN or (sa is None and aa == 0) or (sb is None and bb == 0)):
            return EMPTY, _NAN
        return EMPTY, (_NEG_INFINITY if (a ^ b) & 0x8000 else _INFINITY)
    if not aa or not bb:
        return EMPTY, None
    significand = (aa*bb) << (22 - 2*fraction)
    position = ea + eb + EXP_ORIGIN + 1 - 25
    return Lane(significand, position), None


def _classify(word: int):
    if word & _INFINITY != _INFINITY:
        return None
    return _NAN if word & 0x7fffff else word


def _resolve(special):
    if _NAN in special or (_INFINITY in special and _NEG_INFINITY in special):
        return _NAN
    if _INFINITY in special:
        return _INFINITY
    if _NEG_INFINITY in special:
        return _NEG_INFINITY
    return None


@dataclass(frozen=True, slots=True)
class Dot:
    """Output and raw operands of one FEDP, including the previous accumulator."""

    kind: MatrixType
    left: tuple[int, int]
    right: tuple[int, int]
    accumulator: int
    word: int
    products: tuple[int, ...] | None = None
    reduction: Reduction | None = None
    special: tuple[int | None, ...] | None = None

    def describe(self):
        record = {
            "kind": self.kind.value,
            "left": [f"0x{x:08x}" for x in self.left],
            "right": [f"0x{x:08x}" for x in self.right],
            "accumulator": f"0x{self.accumulator:08x}",
            "result": f"0x{self.word:08x}",
        }
        if self.products is not None:
            record["products"] = self.products
            record["sum"] = signed(self.word)
        if self.special is not None:
            record["exceptional_terms"] = [_SPECIAL.get(value) for value in self.special]
        if self.reduction is not None:
            record["reduction"] = self.reduction.describe()
        return record


def _bytes(first: int, second: int, biased: bool):
    mask = 128 if biased else 0
    for word in (first, second):
        for shift in (0, 8, 16, 24):
            yield (((word >> shift) & 255) ^ mask) - mask


def _integer(kind, left, right, accumulator):
    biased = kind is MatrixType.I8
    xs = _bytes(*left, biased)
    ys = _bytes(*right, biased)
    products = tuple(a*b for a, b in zip(xs, ys, strict=True))
    total = signed(accumulator) + sum(products)
    if not -(1 << 31) <= total < 1 << 31:
        raise ArithmeticFault("dense matrix reduction exceeds signed accumulator range")
    return Dot(kind, left, right, accumulator, total & U32, products=products)


def dot(kind: MatrixType, left: tuple[int, int], right: tuple[int, int], accumulator: int = 0):
    """Reduce two packed register pairs in the TFR arithmetic of an eight-lane tile.

    Integer input always targets a signed i32 accumulator. For the two
    floating formats the four products and the carry share an exponent
    window. Combinations of both signs of infinity, any NaN and zero
    times infinity map to the canonical quiet NaN.
    """
    if type(kind) is not MatrixType:
        raise InvalidIR("expected a dense matrix format")
    _vector(left)
    _vector(right)
    integer(accumulator, "dense accumulator", 0, U32)
    if kind in (MatrixType.I8, MatrixType.U8):
        return _integer(kind, left, right, accumulator)
    fraction = 10 if kind is MatrixType.FP16 else 7
    terms = []
    special = []
    for a, b in zip(left, right, strict=True):
        for shift in (0, 16):
            lane, tag = _multiply((a >> shift) & 0xffff, (b >> shift) & 0xffff, fraction)
            terms.append(lane)
            special.append(tag)
    special.append(_classify(accumulator))
    exception = _resolve(special)
    if exception is not None:
        return Dot(kind, left, right, accumulator, exception, special=tuple(special))
    reduced = combine((*terms, carry(accumulator)))
    return Dot(kind, left, right, accumulator, reduced.rounding.word, reduction=reduced)
