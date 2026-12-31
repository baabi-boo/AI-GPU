# SPDX-License-Identifier: Apache-2.0
"""Bounded numerical diagnostics for one accumulator, through its physical operand routes."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
from typing import Mapping

import numpy as np

from ..ir import ArithmeticFault, DType, InvalidIR, Tensor
from ..ir.types import integer
from ..reference.arithmetic import activate
from .ir import Program
from .replay import ReplayLimits, capture
from .routes import Source, explain


def _finite(value: int | float):
    if math.isnan(value):
        return "nan"
    if math.isinf(value):
        return "-inf" if value < 0 else "+inf"
    return value


def _exact(value: Fraction | None) -> dict | None:
    if value is None:
        return None
    # Keep decimal representations as strings to avoid loss of precision in
    # clients that parse JSON numbers as IEEE binary64.
    return {"numerator": str(value.numerator), "denominator": str(value.denominator)}


def _number(dtype: DType, bits: int) -> int | float:
    integer(bits, "scalar representation", 0, (1 << dtype.bits) - 1)
    if dtype.integral:
        return bits - (1 << dtype.bits) if dtype.bounds[0] < 0 and bits >> (dtype.bits - 1) else bits
    if dtype is DType.FP16:
        return float(np.uint16(bits).view(np.float16))
    if dtype is DType.BF16:
        bits <<= 16
    elif dtype is not DType.FP32:
        raise InvalidIR("unsupported floating accumulator encoding")
    return float(np.uint32(bits).view(np.float32))


def _bits(dtype: DType, value: int | float) -> int:
    if dtype is DType.I32:
        return integer(value, "dot accumulator", *dtype.bounds) & 0xFFFF_FFFF
    if dtype is not DType.FP32:
        raise InvalidIR("unsupported dot result type")
    return int(np.float32(value).view(np.uint32))


def _arithmetic(dtype: DType, value: int | float) -> int | float:
    if dtype is DType.I32:
        if not -(1 << 31) <= value < (1 << 31):
            raise ArithmeticFault("i32 dot accumulator overflow")
        return int(value)
    return float(np.float32(value))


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
        return cls(source, word, raw, _number(fragment.dtype, raw))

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
            "value": _finite(self.value),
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
            "product": _finite(self.product),
            "subtotal": _finite(self.subtotal),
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
            "exact_dot": _exact(self.exact_sum),
            "sum_of_magnitudes": _exact(self.sum_of_magnitudes),
            "condition": self.condition,
            "products_rounded_to_zero": self.zeroed_products,
            "lost_addends": self.lost_addends,
            "rounded_dot": _finite(self.subtotal),
            "absolute_dot_error": self.contributions[-1].absolute_error,
            "register_word": f"0x{self.register_word:08x}",
            "bias": None if self.bias is None else _finite(self.bias),
            "activation": self.activation,
            "result": _finite(self.result),
            "result_bits": f"0x{_bits(self.dtype, self.result):08x}",
        }
        if detailed:
            record["contributions"] = [item.describe() for item in self.contributions]
        return record


def _epilogue(program: Program, tensors: tuple[Tensor, ...], offset: int | None,
              value: int | float) -> tuple[int | float | None, int | float]:
    product = program.product
    dtype = product.accumulator
    bias = None
    if offset is not None:
        raw = int.from_bytes(tensors[2].data[offset:offset + 4], "little")
        bias = _number(dtype, raw)
        value = _arithmetic(dtype, value + bias)
    kind = product.operation.options["activation"]
    if dtype.integral:
        if kind == "relu":
            value = max(0, value)
    else:
        value = float(activate(kind, np.asarray([value], dtype=np.float32))[0])
    return bias, value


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
    subtotal = _arithmetic(dtype, 0)
    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
        for term in route.terms:
            left = OperandValue.extract(program, term.left, tensors[0])
            right = OperandValue.extract(program, term.right, tensors[1])
            rounded = _arithmetic(dtype, left.value * right.value)
            subtotal = _arithmetic(dtype, subtotal + rounded)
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
        observed = _number(dtype, word)
        if observed != subtotal and not (math.isnan(observed) and math.isnan(subtotal)):
            raise InvalidIR("K-ordered scalar reduction differs from its register replay")
        bias, output = _epilogue(program, tensors, dest.bias_byte, observed)
    return Accumulation(dest.coordinates, task.item, task.warp, task.lane, physical, dtype,
                        tuple(terms), exact, magnitude, word, bias,
                        product.operation.options["activation"], output)
