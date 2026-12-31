# SPDX-License-Identifier: Apache-2.0
"""FP32 projection replay with independent contraction order and storage rounding."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from ..ir import DType, InvalidIR, Tensor
from ..ir.types import integer
from ..reference.arithmetic import activate
from ..reference.storage import encoded
from .routing import Routes, _number
from .signature import Problem

# Chunking the two free axes never partitions the reduction dimension. This
# keeps the result independent of the CTA's hidden tile and output coverage.
_TILE = 256
_COLUMNS = 4096


class _Operands:
    def __init__(self, p, args):
        self.problem = p
        self.routes = Routes(p, args)
        self._raw = tuple(encoded(t) for t in args)
        if p.residual:
            self.residual = np.broadcast_to(self._raw[-1], p.operation.type.shape)

    def read(self, position, *coordinates):
        raw = self._raw[position][coordinates]
        if self.problem.inputs[position].dtype == DType.BF16:
            return (raw.astype(np.uint32) << np.uint32(16)).view(np.float32)
        return raw.astype(np.float32, copy=False)

    def project(self, token, expert, span):
        p = self.problem
        width = span.stop-span.start
        up = np.zeros(width, dtype=np.float32)
        gate = np.zeros_like(up) if p.gated else None
        for h in range(p.width):
            value = self.read(0, token, h)
            up += self.read(1, expert, h, span)*value
            if gate is not None:
                gate += self.read(3, expert, h, span)*value
        hidden = activate(p.activation, up if gate is None else gate)
        if gate is not None:
            hidden = hidden*up
        dtype = p.inputs[2].dtype
        stored = (hidden if dtype == DType.FP32 else
                  Tensor.from_array(hidden, dtype=dtype).array().astype(np.float32))
        return up, gate, hidden, stored

    def contraction(self, token, expert):
        p = self.problem
        # Keep one projected row so the cost of the up and gate
        # projections is independent of the number of column chunks.
        output = np.zeros(p.outputs, np.float32)
        for start in range(0, p.hidden, _TILE):
            span = slice(start, min(p.hidden, start+_TILE))
            stored = self.project(token, expert, span)[3]
            for left in range(0, p.outputs, _COLUMNS):
                columns = slice(left, min(p.outputs, left+_COLUMNS))
                part = output[columns]
                for j, value in enumerate(stored):
                    part += self.read(2, expert, start+j, columns)*value
        return output


def execute(problem: Problem, args: tuple[Tensor, ...]) -> Tensor:
    """Run without an expert gather window or a [tokens,routes,hidden] tensor."""
    operands = _Operands(problem, args)
    output = np.zeros(problem.operation.type.shape, np.float32)
    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
        for row in operands.routes.rows():
            result = output[row.token]
            for route in row.choices:
                projected = operands.contraction(row.token, route.table)
                projected *= np.float32(route.weight)
                result += projected
            if problem.residual:
                result += operands.residual[row.token]
    return Tensor.from_array(output, problem.operation.type)


def _rounded(value, dtype):
    if dtype == DType.FP32:
        return float(np.float32(value))
    return float(Tensor.from_array(value, dtype=dtype).array().item())


@dataclass(frozen=True, slots=True)
class Sum:
    terms: int
    scheduled: float
    compensated: float
    absolute_sum: float

    @classmethod
    def measure(cls, terms):
        pairs = tuple((float(a), float(b)) for a, b in terms)
        value = np.float32(0)
        for a, b in pairs:
            value += np.float32(a)*np.float32(b)
        exact = tuple(a*b for a, b in pairs)
        try:
            baseline = math.fsum(exact)
        except ValueError:
            baseline = math.nan
        return cls(len(pairs), float(value), baseline, math.fsum(map(abs, exact)))

    def describe(self):
        return {
            "terms": self.terms, "scheduled": _number(self.scheduled),
            "compensated": _number(self.compensated), "absolute_sum": _number(self.absolute_sum),
            "error": _number(self.scheduled-self.compensated),
        }


def explain(problem: Problem, args: tuple[Tensor, ...], token: int, column: int,
            *, feature=0, max_products=1 << 18):
    """Decompose one output through its routes, selected hidden feature and reductions."""
    data = _Operands(problem, args)
    p = problem
    integer(token, "token", 0, p.tokens-1)
    integer(column, "output column", 0, p.outputs-1)
    integer(feature, "hidden feature", 0, p.hidden-1)
    integer(max_products, "diagnostic product budget", 1, 1 << 31)
    if p.k*((p.hidden+1)*(1+p.gated)*p.width+p.hidden+1) > max_products:
        raise InvalidIR("expert diagnostic exceeds the product budget")
    row = data.routes.at(token)
    reductions = []
    branches = []
    dtype = p.inputs[2].dtype
    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
        for route in row.choices:
            expert = route.table

            def hidden_projection(matrix):
                return Sum.measure((data.read(0, token, h), data.read(matrix, expert, h, feature))
                                   for h in range(p.width))

            up = hidden_projection(1)
            gate = hidden_projection(3) if p.gated else None
            basis = up.scheduled if gate is None else gate.scheduled
            activated = float(activate(p.activation, np.array([basis], dtype=np.float32))[0])
            fused = activated if gate is None else float(np.float32(activated)*np.float32(up.scheduled))
            stored = _rounded(fused, dtype)
            coeff = float(data.read(2, expert, feature, column))

            def projected_pairs():
                for base in range(0, p.hidden, _TILE):
                    span = slice(base, min(p.hidden, base+_TILE))
                    values = data.project(token, expert, span)[3]
                    yield from zip(values, data.read(2, expert, span, column))

            projection = Sum.measure(projected_pairs())
            reductions.append((projection.scheduled, route.weight))
            branches.append({
                **route.describe(), "up": up.describe(), "gate": gate.describe() if gate else None,
                "activated": _number(activated), "hidden": _number(fused), "stored": _number(stored),
                "feature_coefficient": _number(coeff), "feature_term": _number(stored*coeff),
                "down": projection.describe(),
            })
        combined = Sum.measure(reductions)
        result = combined.scheduled
        residual = None
        if p.residual:
            residual = float(data.residual[token, column])
            result = float(np.float32(result)+np.float32(residual))
    return {
        "layer": p.operation.name, "token": token, "column": column, "feature": feature,
        "round_to": dtype.value, "branches": branches, "combine": combined.describe(),
        "residual": _number(residual) if residual is not None else None,
        "output": _number(result),
    }
