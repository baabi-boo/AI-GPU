# SPDX-License-Identifier: Apache-2.0
"""Check the transpose relation between two explicitly computed recurrence products."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math

from aigpu_cc import DType, Tensor
from aigpu_cc.ir.types import integer

from ..contracts import ResourceError, require
from .filter import Gradient, Tangent


def _accumulate(pairs, batch):
    """Accumulate exact products in integer units of 2**-298.

    The least nonzero FP32 magnitude is 2**-149. One product of
    finite FP32 values fits in 48 significant bits, including
    products beyond the FP32 exponent range. Accumulating these
    binary64 products in a fixed unit lets us subtract the two
    totals before rounding either dot and touch each pair once.
    """
    total = magnitude = 0
    for x, y in pairs:
        require(type(x) is Tensor and type(y) is Tensor and x.type == y.type and x.type.dtype is DType.FP32,
                "tangent and adjoint coordinates do not match")
        left = x.array()[batch].reshape(-1)
        right = y.array()[batch].reshape(-1)
        for a, b in zip(left, right, strict=True):
            value = float(a)*float(b)
            require(math.isfinite(value), "nonfinite input to derivative comparison")
            numerator, denominator = value.as_integer_ratio()
            units = numerator << (299-denominator.bit_length())
            total += units
            magnitude += abs(units)
    return total, magnitude


def _rounded(units):
    return math.ldexp(float(units), -298)


def _tolerance(value, role):
    require(type(value) in (int, float) and 0 <= value <= 1.e30, f"invalid {role}")
    return float(value)


@dataclass(frozen=True, slots=True)
class Row:
    """The two inner products and the directly accumulated signed discrepancy."""

    batch: int
    output_dot: float
    input_dot: float
    residual: float
    magnitude: float

    @property
    def relative(self):
        return abs(self.residual)/self.magnitude if self.magnitude else 0.

    def accepts(self, rtol, atol=0.):
        threshold = _tolerance(atol, "absolute tolerance")
        threshold += _tolerance(rtol, "relative tolerance")*self.magnitude
        return abs(self.residual) <= threshold


@dataclass(frozen=True, slots=True)
class Duality:
    """Independent per-sequence checks prevent opposite errors canceling across a batch."""

    rows: tuple[Row, ...]
    products: int
    tangent_target: str
    adjoint_target: str

    @property
    def worst(self):
        return max(self.rows, key=lambda row: row.relative)

    def failures(self, *, rtol=1.e-5, atol=0.):
        return tuple(row.batch for row in self.rows if not row.accepts(rtol, atol))

    def describe(self):
        return {
            "batch": len(self.rows), "worst": asdict(self.worst), "max_relative": self.worst.relative,
            "products": self.products, "tangent_target": self.tangent_target,
            "adjoint_target": self.adjoint_target,
        }


def check(tangent: Tangent, gradient: Gradient, *, max_products=32 << 20):
    """Compare <Jv, g> with <v, transpose(J)g> on a common saved trajectory.

    The normalization is the larger of the absolute-product sums
    on the two sides. This test alone cannot exclude common errors
    shared by the forward and transposed derivative implementations.
    """
    return check_recording((tangent,), (gradient,), max_products=max_products)


def check_recording(tangents, gradients, *, max_products=32 << 20):
    """Compare complete derivative sweeps, excluding internal chunk boundaries.

    Each tangent carry and its matching adjoint occur on opposite sides
    of consecutive single-chunk equations. Check the connections and
    cancel those terms symbolically so their magnitudes cannot inflate
    the tolerance for external perturbations.
    """
    require(type(tangents) is tuple and type(gradients) is tuple and tangents
            and len(tangents) == len(gradients), "expected aligned nonempty sweeps")
    limit = integer(max_products, "dot product budget", 1, 1 << 32)
    lhs, rhs = [], []
    products = 0
    for i, (v, g) in enumerate(zip(tangents, gradients, strict=True)):
        require(type(v) is Tangent and type(g) is Gradient, "expected two derivative products")
        plan = v.tape.plan
        products += 3*plan.series.numel + (0 if i else 2*plan.edge.numel)
        if products > limit:
            raise ResourceError("duality check exceeds the paired product limit")
        require(v.tape == g.tape, "derivatives refer to different primal trajectories")
        series = (v.scale, g.scale, v.shift, g.shift, v.states, g.states)
        edge = (v.initial, g.initial, v.final, g.final)
        require(all(type(x) is Tensor and x.type == plan.series for x in series)
                and all(type(x) is Tensor and x.type == plan.edge for x in edge),
                "derivative shapes do not match the saved trajectory")
        if i:
            left, right = tangents[i-1], gradients[i-1]
            require(v.report.target == left.report.target and g.report.target == right.report.target,
                    "inconsistent execution target within a derivative sweep")
            require(left.tape.plan.edge == plan.edge and left.final == v.initial and g.initial == right.final,
                    f"disconnected derivative at chunk {i}")
            require(Tensor.from_array(left.tape.states.array()[:, -1], plan.edge) == v.tape.initial,
                    f"disconnected primal at chunk {i}")
        lhs.append((v.states, g.states))
        rhs.extend(((v.scale, g.scale), (v.shift, g.shift)))
    lhs.append((tangents[-1].final, gradients[-1].final))
    rhs.append((tangents[0].initial, gradients[0].initial))
    rows = []
    for i in range(plan.batch):
        a, absolute_a = _accumulate(lhs, i)
        b, absolute_b = _accumulate(rhs, i)
        rows.append(Row(i, _rounded(a), _rounded(b), _rounded(a-b), _rounded(max(absolute_a, absolute_b))))
    return Duality(tuple(rows), products, tangents[0].report.target, gradients[0].report.target)
