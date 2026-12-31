# SPDX-License-Identifier: Apache-2.0
"""Bounded numerical diagnostics for one accumulator, through its physical operand routes."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
from typing import Mapping

import numpy as np

from ..ir import DType, InvalidIR, Tensor
from . import scalar
from .ir import Program
from .replay import ReplayLimits, capture
from .routes import Source, explain


@dataclass(frozen=True, slots=True)
class OperandValue:
    location: Source
    word: int
    scalar: int
    value: int | float

    @classmethod
    def extract(cls, program: Program, source: Source, tensor: Tensor) -> OperandValue:
        """Decode the packed group, then cross-check its subword against the tensor."""
        if source.global_byte is None:
            raise InvalidIR("inactive operand on a live reduction route")
        fragment = program.allocation.operand(source.role).binding.fragment
        word = source.transfer.word(tensor.data)
        raw = fragment.unpack(word)[source.register.slot]
        byte = source.global_byte
        individual = tensor.data[byte:byte + fragment.dtype.bytes]
        if raw.to_bytes(fragment.dtype.bytes, "little") != individual:
            raise InvalidIR("packed scalar disagrees with the source tensor")
        return cls(source, word, raw, scalar.number(fragment.dtype, raw))

    def describe(self) -> dict:
        reg = self.location.register
        return {
            "lane": reg.lane,
            "fpr": reg.physical,
            "slot": reg.slot,
            "global_byte": self.location.global_byte,
            "local_byte": self.location.local_byte,
            "word": f"0x{self.word:08x}",
            "scalar": self.scalar,
            "value": scalar.finite(self.value),
        }


@dataclass(frozen=True, slots=True)
class Contribution:
    k: int
    step: int
    left: OperandValue
    right: OperandValue
    product: int | float
    subtotal: int | float
    absolute_error: float | None

    def describe(self) -> dict:
        return {
            "k": self.k,
            "step": self.step,
            "left": self.left.describe(),
            "right": self.right.describe(),
            "product": scalar.finite(self.product),
            "subtotal": scalar.finite(self.subtotal),
            "absolute_error": self.absolute_error,
        }


@dataclass(frozen=True, slots=True)
class Accumulation:
    """One K-ordered dot and its high-precision arithmetic reference before the epilogue."""

    coordinates: tuple[int, ...]
    item: int
    warp: int
    lane: int
    fpr: int
    dtype: DType
    contributions: tuple[Contribution, ...]
    exact_sum: Fraction | None
    sum_of_magnitudes: Fraction | None
    register_word: int
    bias: int | float | None
    activation: str
    result: int | float

    @property
    def subtotal(self) -> int | float:
        return self.contributions[-1].subtotal

    @property
    def condition(self) -> float | None:
        """Sum of absolute products divided by absolute sum, where defined."""
        if not self.exact_sum:
            return None
        return float(self.sum_of_magnitudes / abs(self.exact_sum))

    @property
    def zeroed_products(self) -> int:
        return sum(term.left.value != 0 and term.right.value != 0 and term.product == 0
                   for term in self.contributions)

    @property
    def lost_addends(self) -> int:
        return sum(prev.subtotal == term.subtotal and term.product != 0
                   and math.isfinite(prev.subtotal)
                   for prev, term in zip(self.contributions, self.contributions[1:]))

    def describe(self, *, detailed: bool = False) -> dict:
        record = {
            "execution": "cpu-wmma-replay",
            "reduction": "increasing K, rounded product and sum at each step",
            "coordinates": self.coordinates,
            "item": self.item,
            "warp": self.warp,
            "lane": self.lane,
            "fpr": self.fpr,
            "dtype": self.dtype.value,
            "terms": len(self.contributions),
            "exact_dot": scalar.exact(self.exact_sum),
            "sum_of_magnitudes": scalar.exact(self.sum_of_magnitudes),
            "condition": self.condition,
            "products_rounded_to_zero": self.zeroed_products,
            "lost_addends": self.lost_addends,
            "rounded_dot": scalar.finite(self.subtotal),
            "absolute_dot_error": self.contributions[-1].absolute_error,
            "register_word": f"0x{self.register_word:08x}",
            "bias": None if self.bias is None else scalar.finite(self.bias),
            "activation": self.activation,
            "result": scalar.finite(self.result),
            "result_bits": f"0x{scalar.bits(self.dtype, self.result):08x}",
        }
        if detailed:
            record["contributions"] = [item.describe() for item in self.contributions]
        return record


def inspect_dot(program: Program, inputs: Mapping[str, Tensor], point: Mapping[str, int], *,
                limit: int = 512, limits: ReplayLimits = ReplayLimits()) -> Accumulation:
    """Cross-check one dot against the final captured FPR of its consumer warp.

    Exact sums are provided only for finite source terms. CPU replay still
    records nonfinite arithmetic and distinguishes signed zeros in its words.
    """
    if type(program) is not Program or type(limits) is not ReplayLimits:
        raise InvalidIR("expected a checked WMMA program and replay limits")
    product = program.product
    limits.check(program.grid.rectangle.warps * program.grid.depth.count, 0)
    route = explain(program, point, limit=limit)
    task, dest = route.task, route.destination
    image = capture(program, inputs, tile=task.tile, step=program.grid.depth.count - 1,
                    warp=task.warp, limits=limits)
    tensors = tuple(inputs[key] for key in product.operation.inputs)
    dtype = product.accumulator
    terms = []
    exact = magnitude = Fraction(0)
    subtotal = scalar.rounded(dtype, 0)
    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
        for term in route.terms:
            left = OperandValue.extract(program, term.left, tensors[0])
            right = OperandValue.extract(program, term.right, tensors[1])
            rounded = scalar.rounded(dtype, left.value * right.value)
            subtotal = scalar.rounded(dtype, subtotal + rounded)
            error = None
            if exact is None or not (math.isfinite(left.value) and math.isfinite(right.value)):
                exact = magnitude = None
            else:
                full = Fraction(left.value) * Fraction(right.value)
                exact += full
                magnitude += abs(full)
                if math.isfinite(subtotal):
                    error = float(abs(exact - Fraction(subtotal)))
            terms.append(Contribution(term.k, term.step, left, right, rounded, subtotal, error))
        physical = dest.piece.physical
        word = image.result.read(task.lane, physical)
        observed = scalar.number(dtype, word)
        if observed != subtotal and not (math.isnan(observed) and math.isnan(subtotal)):
            raise InvalidIR("K-ordered scalar reduction differs from its register replay")
        bias, output = scalar.finish(product, tensors, dest.bias_byte, observed)
    return Accumulation(dest.coordinates, task.item, task.warp, task.lane, physical, dtype,
                        tuple(terms), exact, magnitude, word, bias,
                        product.operation.options["activation"], output)
