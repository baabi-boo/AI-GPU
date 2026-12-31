# SPDX-License-Identifier: Apache-2.0
"""Exact signed error decomposition along a selected scaled TFR accumulator."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
import struct
from typing import Mapping

from ..ir import InvalidIR, Tensor
from ..ir.types import integer
from ..rv64x.matrix import Role
from ..simt.replay import ReplayLimits
from .fedp import Reduction, checked_scale, fedp, floating
from .grid import Owner
from .planner import Program
from .replay import Sources, capture
from .routes import Window


def _exact(number: Fraction):
    """Lossless dyadic representation, also when a JSON reader uses binary64."""
    integer = number.numerator
    shift = number.denominator.bit_length()-1
    return {"significand": str(integer), "exponent": -shift, "approximate": float(number)}


def _dyadic(value: int, power: int):
    if power >= 0:
        return Fraction(value << power)
    return Fraction(value, 1 << -power)


def _single(value: float):
    try:
        rounded = struct.unpack("<f", struct.pack("<f", value))[0]
    except OverflowError:
        return None
    return rounded if math.isfinite(rounded) else None


@dataclass(frozen=True, slots=True)
class Error:
    """Signed errors are additive, allowing exact cancellation between stages."""

    lanes: Fraction
    alignment: Fraction
    rounding: Fraction

    @property
    def total(self):
        return self.lanes + self.alignment + self.rounding

    def __add__(self, other):
        if type(other) is not Error:
            return NotImplemented
        return Error(self.lanes+other.lanes, self.alignment+other.alignment, self.rounding+other.rounding)

    @classmethod
    def measure(cls, reduction: Reduction, before: float, exact_products: Fraction):
        # Compare in the value domain. The accumulator has one implicit
        # low bit, while each product lane has two. The stored exponent
        # is biased by 255 for all aligned terms.
        subtotal = sum(_dyadic(t.significand, t.exponent+2-255) for t in reduction.lanes[:4])
        carry = reduction.lanes[4]
        previous = _dyadic(carry.significand, carry.exponent+1-255)
        if previous != before:
            raise InvalidIR("TFR carry value differs from the prior accumulator")
        rounded = reduction.rounding
        accumulated = _dyadic(rounded.total, rounded.position-255)
        return cls(subtotal - exact_products, accumulated - subtotal - previous,
                   Fraction(rounded.value) - accumulated)

    def describe(self):
        return {
            "lane_reduction": _exact(self.lanes),
            "collective_alignment": _exact(self.alignment),
            "round_and_flush": _exact(self.rounding),
            "total": _exact(self.total),
        }


@dataclass(frozen=True, slots=True)
class Factors:
    """Two adjacent 32-bit words in logical contraction order."""

    first: int
    words: tuple[int, int]
    scale: int
    values: tuple[float, ...]

    @classmethod
    def gather(cls, memory: Sources, window: Window, owner: Owner, micro: int, role: Role):
        kind = memory.format
        offset = owner.coordinates[-2] if role is Role.A else owner.coordinates[-1]
        local = offset - window.origin(role)
        transfers = tuple(window.data(role, local, micro*2 + d) for d in range(2))
        position = (window.step*32 + micro*8) * (8//kind.bits)
        raw = tuple(memory.read(transfer) for transfer in transfers)
        source = memory.program.product.operand(role)
        address = transfers[0].scale_byte
        if transfers[1].scale_byte not in (None, address):
            raise InvalidIR("one TFR micro-op crosses an MX scale boundary")
        if address is None:
            scale = kind.scale.neutral
        else:
            scale = checked_scale(kind, memory.encoded[source.port+1][address])
        factor = kind.scale.decode(scale)
        count = min(64//kind.bits, max(0, source.blocks.length-position))
        codes = raw[0] | raw[1] << 32
        mask = (1 << kind.bits) - 1
        values = []
        for i in range(count):
            code = codes >> (i*kind.bits) & mask
            values.append(kind.element.decode(code, factor))
        if codes >> (count*kind.bits):
            raise InvalidIR("nonzero masked products in MX register image")
        return cls(position, raw, scale, tuple(values))

    def describe(self):
        return {
            "first_k": self.first,
            "words": [f"0x{raw:08x}" for raw in self.words],
            "metadata": f"0x{self.scale:02x}",
            "values": self.values,
        }


@dataclass(frozen=True, slots=True)
class Boundary:
    """One of four rounding points per warp matrix instruction for this FPR."""

    step: int
    micro: int
    a: Factors
    b: Factors
    previous: int
    reduction: Reduction
    scalar_fp32: float | None
    exact_delta: Fraction
    exact_sum: Fraction
    error: Error

    @property
    def word(self):
        return self.reduction.rounding.word

    @property
    def cumulative_error(self):
        return Fraction(floating(self.word)) - self.exact_sum

    @property
    def flushed(self):
        return self.reduction.rounding.total != 0 and floating(self.word) == 0.0

    def describe(self):
        return {
            "step": self.step,
            "micro_op": self.micro,
            "a": self.a.describe(),
            "b": self.b.describe(),
            "prior": f"0x{self.previous:08x}",
            "reduction": self.reduction.describe(),
            "scalar_fp32": self.scalar_fp32,
            "exact_added": _exact(self.exact_delta),
            "exact_prefix": _exact(self.exact_sum),
            "error": self.error.describe(),
            "cumulative_error": _exact(self.cumulative_error),
            "flushed": self.flushed,
        }


@dataclass(frozen=True, slots=True)
class Accumulation:
    owner: Owner
    terms: int
    sum_of_magnitudes: Fraction
    scalar_overflow_at: int | None
    boundaries: tuple[Boundary, ...]
    error: Error

    @property
    def result(self):
        return floating(self.boundaries[-1].word)

    @property
    def exact_sum(self):
        return self.boundaries[-1].exact_sum

    @property
    def scalar_fp32(self):
        return self.boundaries[-1].scalar_fp32

    @property
    def condition(self):
        return float(self.sum_of_magnitudes / abs(self.exact_sum)) if self.exact_sum else None

    def describe(self, *, detailed: bool = False):
        peak = max(self.boundaries, key=lambda b: abs(b.cumulative_error))
        report = {
            "execution": "cpu-mx-arithmetic-replay",
            "owner": self.owner.describe(),
            "terms": self.terms,
            "rounding_points": len(self.boundaries),
            "scalar_fp32": self.scalar_fp32,
            "scalar_overflow_at_k": self.scalar_overflow_at,
            "scalar_error": None if self.scalar_fp32 is None else _exact(Fraction(self.scalar_fp32)-self.exact_sum),
            "tfr_fp32": self.result,
            "tfr_word": f"0x{self.boundaries[-1].word:08x}",
            "exact_dot": _exact(self.exact_sum),
            "tfr_error": self.error.describe(),
            "sum_of_magnitudes": _exact(self.sum_of_magnitudes),
            "condition": self.condition,
            "flushed_boundaries": sum(b.flushed for b in self.boundaries),
            "peak_absolute_error": {
                "step": peak.step,
                "micro_op": peak.micro,
                "magnitude": _exact(abs(peak.cumulative_error)),
            },
        }
        if detailed:
            report["boundaries"] = [boundary.describe() for boundary in self.boundaries]
        return report


def inspect_dot(program: Program, operands: Mapping[str, Tensor], index: tuple[int, ...], *,
                limit: int = 4096, limits: ReplayLimits = ReplayLimits()) -> Accumulation:
    """Compare packed arithmetic, the scalar reference and a final physical register capture.

    Magnitude sums and all error components use exact rational arithmetic.
    A possible scalar overflow is isolated from the fused dot result.
    """
    if type(program) is not Program or type(limits) is not ReplayLimits:
        raise InvalidIR("expected MX program and replay limits")
    owner = program.grid.owner(index)
    length = program.product.k
    if length > integer(limit, "MX term limit", 1, 1 << 24):
        raise InvalidIR(f"scaled dot needs {length} terms, limit is {limit}")
    # Check the cost of the final physical cross-check before diagnostics.
    steps = program.grid.depth.count
    limits.check((steps-1) * program.grid.rectangle.warps + owner.warp + 1, 0)
    memory = Sources(program, operands)
    exact = magnitude = Fraction()
    scalar = 0.0
    overflow = None
    total = Error(Fraction(), Fraction(), Fraction())
    word = 0
    boundaries = []
    for step in range(steps):
        window = Window(program, owner.tile, step)
        for micro in range(4):
            a = Factors.gather(memory, window, owner, micro, Role.A)
            b = Factors.gather(memory, window, owner, micro, Role.B)
            reduction = fedp(program.instruction, a.words, b.words, a.scale, b.scale, word)
            delta = Fraction()
            for i, (x, y) in enumerate(zip(a.values, b.values, strict=True)):
                product = Fraction(x)*Fraction(y)
                magnitude += abs(product)
                delta += product
                if scalar is not None:
                    rounded = _single(x*y)
                    scalar = None if rounded is None else _single(scalar + rounded)
                    if scalar is None:
                        overflow = a.first + i
            exact += delta
            error = Error.measure(reduction, floating(word), delta)
            total += error
            record = Boundary(step, micro, a, b, word, reduction, scalar, delta, exact, error)
            if record.cumulative_error != total.total:
                raise InvalidIR("scaled dot errors failed to telescope")
            boundaries.append(record)
            word = record.word
    captured = capture(program, operands, tile=owner.tile, warp=owner.warp, step=steps-1, limits=limits)
    if word != captured.result.get(owner.lane, owner.physical):
        raise InvalidIR("logical MX dot does not match its physical register")
    return Accumulation(owner, length, magnitude, overflow, tuple(boundaries), total)
