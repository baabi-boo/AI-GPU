# SPDX-License-Identifier: Apache-2.0
"""Reference scaled dot with ascending K and one FP32 rounding at each operation."""

from __future__ import annotations

import math

import numpy as np

from ..ir.tensor import ArithmeticFault, Tensor
from ..ir.types import InvalidIR, integer
from .bits import LANES, decode_groups
from .geometry import Dot
from .packing import Packed


class _Operand:
    def __init__(self, data: Packed, batch: tuple[int, ...]):
        self.kind = data.blocks.format
        lines = np.moveaxis(data.values.array(), data.blocks.axis, -1)
        outer = (*batch, data.blocks.outer[-1])
        self.values = np.broadcast_to(lines, (*outer, data.blocks.width))
        self.scales = np.broadcast_to(data.scales.array(), (*outer, data.blocks.groups))

    def tile(self, batch: tuple[int, ...], lines: slice, start: int, stop: int):
        bits, group = self.kind.bits, self.kind.group
        data = self.values[(*batch, lines, slice(start*bits//8, (stop*bits+7)//8))]
        codes = self.scales[(*batch, lines, slice(start//group, (stop+group-1)//group))]
        return decode_groups(data, codes, self.kind, stop-start)


def _product(a: _Operand, b: _Operand, batch: tuple[int, ...], rows: slice, cols: slice, length: int):
    m = rows.stop - rows.start
    n = cols.stop - cols.start
    # Each intermediate product is materialized once in FP32. Carry the
    # preceding partial sum through the first product of the next window.
    alignment = math.lcm(a.kind.group, b.kind.group)
    depth = (LANES // (m*n*alignment)) * alignment
    total = np.zeros((m, n), dtype=np.float32)
    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
        for start in range(0, length, depth):
            stop = min(length, start + depth)
            left = a.tile(batch, rows, start, stop)
            right = b.tile(batch, cols, start, stop)
            products = np.multiply(left[:, None, :], right[None, :, :])
            np.add(total, products[..., 0], out=products[..., 0])
            np.add.accumulate(products, axis=-1, out=products)
            total[...] = products[..., -1]
    if not np.all(np.isfinite(total)):
        raise ArithmeticFault("scaled dot exceeds finite FP32 range")
    return total


def product(lhs: Packed, rhs: Packed, *, max_products: int = 250_000_000) -> Tensor:
    """Use the packed axis as K and the other trailing dimension as M or N."""
    if type(lhs) is not Packed or type(rhs) is not Packed:
        raise InvalidIR("scaled dot needs two packed operands")
    problem = Dot(lhs.blocks, rhs.blocks)
    out = problem.output
    count = out.numel * problem.length
    if count > integer(max_products, "max_products", 1, (1 << 63) - 1):
        raise InvalidIR(f"scaled dot requires {count} products, exceeds limit")
    a = _Operand(lhs, problem.batch)
    b = _Operand(rhs, problem.batch)
    values = np.empty(out.shape, dtype="<f4")
    for batch in np.ndindex(problem.batch):
        for i in range(0, problem.rows, 32):
            rows = slice(i, min(problem.rows, i+32))
            for j in range(0, problem.cols, 32):
                cols = slice(j, min(problem.cols, j+32))
                values[(*batch, rows, cols)] = _product(a, b, batch, rows, cols, problem.length)
    return Tensor(out, values.tobytes())


def dot_scaled(left: Tensor, left_scales: Tensor, right: Tensor, right_scales: Tensor, *,
               max_products: int = 250_000_000, **attrs) -> Tensor:
    problem = Dot.infer(left.type, left_scales.type, right.type, right_scales.type, **attrs)
    return product(Packed(problem.lhs, left, left_scales), Packed(problem.rhs, right, right_scales),
                   max_products=max_products)
