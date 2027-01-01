# SPDX-License-Identifier: Apache-2.0
"""Correctly rounded references for finite floating reductions.

Decode all operands into integer multiples of 2^-149. For a variance
the numerator temporarily uses units squared. Keep the division by
the sample count exact until the one binary32 round-to-nearest-even.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import struct

from ..ir import ArithmeticFault, DType, InvalidIR, Tensor
from ..ir.types import integer
from .problem import Problem


_MAX_CELLS = 1 << 26
_UNIT = 1 << 149
_SIGN = 1 << 31
_INF = 0x7f800000
_FORMATS = {
    DType.FP32: (struct.Struct("<I"), 23, 8),
    DType.FP16: (struct.Struct("<H"), 10, 5),
    DType.BF16: (struct.Struct("<H"), 7, 8),
}


def _round(numerator, denominator):
    """Round a signed rational count of FP32 least subnormal units to its raw word."""
    sign = _SIGN if numerator < 0 else 0
    value = abs(numerator)
    exponent = value.bit_length()-denominator.bit_length()
    if exponent > 23 and value < denominator << exponent:
        exponent -= 1
    shift = max(0, exponent-23)
    scale = denominator << shift
    main, tail = divmod(value, scale)
    if 2*tail > scale or (2*tail == scale and main & 1):
        main += 1
    # For a normal number main includes the hidden bit. A carry
    # increments the encoded exponent without a second rounding.
    return sign | min(_INF, (shift << 23) + main)


class _Decode:
    """Stream a single stored number at a time, preserving all small terms."""

    def __init__(self, source):
        self.data = source.data
        self.word, self.fraction, exponent = _FORMATS[source.type.dtype]
        self.sign = 1 << (self.fraction+exponent)
        self.implicit = 1 << self.fraction
        self.special = (1 << exponent)-1
        self.extra = 151 - self.fraction - (1 << (exponent-1))
        self.strides = source.type.strides
        self.shape = source.type.shape

    def read(self, offset):
        bits, = self.word.unpack_from(self.data, offset*self.word.size)
        power, value = divmod(bits & (self.sign-1), self.implicit)
        if power == self.special:
            raise ArithmeticFault(f"nonfinite calibration input at physical element {offset}")
        if power:
            value = (value+self.implicit) << (power-1)
        value <<= self.extra
        return -value if bits & self.sign else value

    def offsets(self, axes, length):
        """Enumerate one tensor subspace by mixed-radix increment, in logical order."""
        coords = [0]*len(axes)
        offset = 0
        for _ in range(length):
            yield offset
            for j in range(len(axes)-1, -1, -1):
                i = axes[j]
                coords[j] += 1
                offset += self.strides[i]
                if coords[j] < self.shape[i]:
                    break
                offset -= coords[j]*self.strides[i]
                coords[j] = 0


@dataclass(frozen=True, slots=True)
class ExactRow:
    """One exact rational and its final encoding, independent of the proposed schedule."""

    row: int
    index: tuple[int, ...]
    numerator: int
    denominator: int
    word: int
    zero_sum: bool
    cancellation: int | None

    def describe(self):
        return {**asdict(self), "word": f"0x{self.word:08x}"}


@dataclass(frozen=True, slots=True)
class Rounded:
    output: Tensor
    zero_sums: int
    exact_cancellations: int
    first_exact: int | None
    worst_finite: int | None
    lost_bits: int
    infinities: int

    def describe(self):
        return {
            "output_sha256": self.output.digest(), "zero_sums": self.zero_sums,
            "exact_cancellations": self.exact_cancellations,
            "first_exact": self.first_exact, "worst_finite": self.worst_finite,
            "lost_bits": self.lost_bits, "infinities": self.infinities,
        }


def _loss(total, magnitude):
    """Floor log2(sum |x| / |sum x|). None denotes exact cancellation."""
    if not magnitude:
        return 0
    if not total:
        return None
    value = abs(total)
    bits = magnitude.bit_length()-value.bit_length()
    return bits-int(magnitude < value << bits)


def _row(p, decode, row, base):
    total = magnitude = squares = 0
    variance = p.kind == "variance"
    for offset in decode.offsets(p.axes, p.width):
        element = decode.read(base+offset)
        magnitude += abs(element)
        total += element
        if variance:
            squares += element*element
    if variance:
        num = p.width*squares-total*total
        den = p.width*(p.width-p.adjustment)*_UNIT
    else:
        num = total
        den = p.width if p.kind == "mean" else 1
    word = _round(num, den)
    return ExactRow(row, p.output_index(row), num, den*_UNIT, word, total == 0, _loss(total, magnitude))


def _open(problem, source):
    if (type(problem) is not Problem or not problem.floating_sum
            or type(source) is not Tensor or source.type != problem.source):
        raise InvalidIR("expected a floating sum, mean or variance and its source tensor")
    return _Decode(source)


def exact_row(problem: Problem, source: Tensor, row: int, *, max_elements=1 << 20) -> ExactRow:
    """Evaluate a single reduction domain without allocating other outputs."""
    decode = _open(problem, source)
    integer(max_elements, "exact row element cap", 1, _MAX_CELLS)
    if problem.width > max_elements:
        raise InvalidIR("exact row exceeds the element cap")
    return _row(problem, decode, row, problem.input_offset(row, 0))


def correctly_rounded(problem: Problem, source: Tensor, *, max_elements=1 << 20) -> Rounded:
    """Evaluate each finite row exactly and round once, allowing overflow to infinity."""
    decode = _open(problem, source)
    integer(max_elements, "exact reference element cap", 1, _MAX_CELLS)
    if problem.source.numel > max_elements:
        raise InvalidIR("exact reference exceeds the element cap")
    zeros = cancelled = lost = infinities = 0
    first = worst = None
    binary = bytearray(problem.output.nbytes)
    for row, offset in enumerate(decode.offsets(problem.free, problem.rows)):
        result = _row(problem, decode, row, offset)
        struct.pack_into("<I", binary, row*4, result.word)
        zeros += int(result.zero_sum)
        infinities += int((result.word & ~_SIGN) == _INF)
        if result.cancellation is None:
            cancelled += 1
            if first is None:
                first = row
        elif result.cancellation > lost or worst is None:
            lost = result.cancellation
            worst = row
    return Rounded(Tensor(problem.output, bytes(binary)), zeros, cancelled, first, worst, lost, infinities)
