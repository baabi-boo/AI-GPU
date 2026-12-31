# SPDX-License-Identifier: Apache-2.0
"""Finite and exceptional error diagnostics for one physical WGMMA accumulator."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
from typing import Mapping

import numpy as np

from ..ir import DType, InvalidIR, Tensor
from ..ir.types import integer
from ..rv64x.dense import Dot, dot
from ..rv64x.matrix import Role
from ..simt import scalar
from ..simt.replay import ReplayLimits
from .grid import Owner
from .instruction import MicroOp
from .planner import Program
from .replay import capture, operands
from .routes import source


def _error(value, exact):
    return None if exact is None or not math.isfinite(value) else Fraction(value) - exact


@dataclass(frozen=True, slots=True)
class Slice:
    """Cross-check one accumulator update against original tensor values and scalar sums."""

    step: int
    ordinal: int
    k: int
    live: int
    issued: Dot
    scalar_sum: int | float
    exact_sum: Fraction | None
    incremental_error: Fraction | None

    @property
    def physical(self):
        return scalar.number(self.issued.kind.accumulator, self.issued.word)

    @property
    def error(self):
        return _error(self.physical, self.exact_sum)

    @property
    def scalar_error(self):
        return _error(self.scalar_sum, self.exact_sum)

    def describe(self):
        return {
            "step": self.step,
            "micro_op": self.ordinal,
            "k": self.k,
            "live_terms": self.live,
            "tfr": self.issued.describe(),
            "register_value": scalar.finite(self.physical),
            "scalar_sum": scalar.finite(self.scalar_sum),
            "exact_sum": scalar.exact(self.exact_sum),
            "incremental_error": scalar.exact(self.incremental_error),
            "error": scalar.exact(self.error),
            "scalar_error": scalar.exact(self.scalar_error),
        }


@dataclass(frozen=True, slots=True)
class Accumulation:
    owner: Owner
    dtype: DType
    reductions: tuple[Slice, ...]
    magnitude: Fraction | None
    bias: int | float | None
    activation: str
    result: int | float
    scalar_result: int | float

    @property
    def last(self):
        return self.reductions[-1]

    @property
    def condition(self):
        if not self.last.exact_sum:
            return None
        return float(self.magnitude/abs(self.last.exact_sum))

    def describe(self, *, detailed: bool = False):
        differences = [item for item in self.reductions
                       if scalar.bits(self.dtype, item.scalar_sum) != item.issued.word]
        hidden = sum(sum(item.issued.reduction.lost) for item in self.reductions if item.issued.reduction)
        return {
            "owner": self.owner.describe(),
            "dtype": self.dtype.value,
            "live_terms": sum(part.live for part in self.reductions),
            "reductions": len(self.reductions),
            "diverging_subtotals": len(differences),
            "first_divergence": differences[0].k if differences else None,
            "terms_with_lost_bits": hidden,
            "condition": self.condition,
            "exact_dot": scalar.exact(self.last.exact_sum),
            "sum_of_magnitudes": scalar.exact(self.magnitude),
            "tfr_dot": scalar.finite(self.last.physical),
            "tfr_error": scalar.exact(self.last.error),
            "scalar_dot": scalar.finite(self.last.scalar_sum),
            "scalar_error": scalar.exact(self.last.scalar_error),
            "bias": scalar.finite(self.bias) if self.bias is not None else None,
            "activation": self.activation,
            "tfr_result": scalar.finite(self.result),
            "scalar_result": scalar.finite(self.scalar_result),
            "register_word": f"0x{self.last.issued.word:08x}",
            **({"terms": [part.describe() for part in self.reductions]} if detailed else {}),
        }


def _operand(program, owner, tensor, role, step, op):
    words = []
    values = []
    dtype = program.grid.kind.input
    for index in range(2):
        operand = source(program, role, owner.tile, step, owner.warp, op, owner.lane, index)
        word = operand.read.word(tensor.data)
        for slot, offset in enumerate(operand.read.offsets):
            mask = (1 << dtype.bits)-1
            bits = word >> (slot*dtype.bits) & mask
            if offset is not None:
                if bits != int.from_bytes(tensor.data[offset:offset+dtype.bytes], "little"):
                    raise InvalidIR("WGMMA diagnostic read differs from tensor storage")
                values.append(scalar.number(dtype, bits))
            elif bits:
                raise InvalidIR("WGMMA reduction tail did not zero-fill")
        words.append(word)
    return tuple(words), values


def inspect_dot(program: Program, inputs: Mapping[str, Tensor], point: Mapping[str, int], *,
                limit: int = 512, limits: ReplayLimits = ReplayLimits()):
    """Compare exact dyadic, scalar and TFR sums through every K half.

    Include masked trailing micro-ops. The TFR still reduces the
    previous carry with four zero lanes at those boundaries.
    """
    if type(program) is not Program or type(limits) is not ReplayLimits:
        raise InvalidIR("expected WGMMA program and replay limits")
    if program.product.k > integer(limit, "WGMMA diagnostic term limit", 1, 16384):
        raise InvalidIR(f"dot of length {program.product.k} exceeds the diagnostic term limit")
    if not isinstance(point, Mapping):
        raise InvalidIR("expected a WGMMA output coordinate mapping")
    grid = program.grid
    owner = grid.owner(point)
    tensors = operands(program, inputs)
    image = capture(program, inputs, tile=owner.tile, warp=owner.warp, step=grid.depth.count-1,
                    limits=limits)
    dtype = grid.kind.accumulator
    prior = 0
    subtotal = scalar.rounded(dtype, 0)
    exact = magnitude = Fraction(0)
    previous_error = Fraction(0)
    slices = []
    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
        for step in range(grid.depth.count):
            for half in range(2):
                op = MicroOp(program.instruction, half, owner.register)
                left, a = _operand(program, owner, tensors[0], Role.A, step, op)
                right, b = _operand(program, owner, tensors[1], Role.B, step, op)
                start = grid.depth.start(step) + op.group*grid.kind.packing
                live = max(0, min(grid.depth.tile//2, program.product.k-start))
                if len(a) != live or len(b) != live:
                    raise InvalidIR("WGMMA input masks disagree with the K extent")
                for x, y in zip(a, b, strict=True):
                    subtotal = scalar.rounded(dtype, subtotal + scalar.rounded(dtype, x*y))
                    if exact is None or not (math.isfinite(x) and math.isfinite(y)):
                        exact = magnitude = None
                    else:
                        term = Fraction(x)*Fraction(y)
                        magnitude += abs(term)
                        exact += term
                issued = dot(grid.kind, left, right, prior)
                prior = issued.word
                error = _error(scalar.number(dtype, prior), exact)
                change = error-previous_error if error is not None and previous_error is not None else None
                slices.append(Slice(step, op.ordinal, start, live, issued, subtotal, exact, change))
                previous_error = error
        if image.result.word(owner.lane, owner.register) != prior:
            raise InvalidIR("WGMMA numerical route disagrees with register replay")
        bias, result = scalar.finish(program.product, tensors, owner.bias, slices[-1].physical)
        _, scalar_result = scalar.finish(program.product, tensors, owner.bias, subtotal)
    return Accumulation(owner, dtype, tuple(slices), magnitude, bias,
                        program.product.operation.options["activation"], result, scalar_result)
