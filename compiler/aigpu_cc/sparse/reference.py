# SPDX-License-Identifier: Apache-2.0
"""Sparse-select CPU semantics, omitting unrepresented coordinates even for nonfinite B."""

from __future__ import annotations

import numpy as np

from ..ir import ArithmeticFault, DType, Tensor
from ..reference.arithmetic import activate, wide
from .codec import Packed, _OFFSETS, numeric, raw
from .problem import Problem


def epilogue(p: Problem, args: tuple[Tensor, ...], result):
    if p.transpose_out:
        result = result.swapaxes(-2, -1)
    if p.bias:
        result = wide(result) + wide(args[3].array())
        if p.operation.type.dtype is DType.I32:
            lo, hi = DType.I32.bounds
            if result.min() < lo or result.max() > hi:
                raise ArithmeticFault("sparse bias addition exceeds i32")
    return Tensor.from_array(activate(p.activation, result), p.operation.type)


class Sources:
    """Each view retains physical storage order and broadcasts leading batch axes."""

    def __init__(self, problem: Problem, args: tuple[Tensor, ...]):
        problem.check(args)
        self.problem = problem
        self.packed = Packed(args[0], args[1], problem.k)
        self.kind = problem.kind
        self.args = args

        def view(tensor):
            return np.broadcast_to(raw(tensor), (*problem.batch, *tensor.type.shape[-2:]))

        self.values = view(args[0])
        self.masks = view(args[1])
        rhs = view(args[2])
        self.right = rhs.swapaxes(-1, -2) if problem.transpose_b else rhs

    def product(self):
        """Reduce in logical K order. A masked-out coordinate never evaluates its product."""
        p = self.problem
        dtype = np.int64 if p.kind.input.integral else np.float32
        output = np.zeros((*p.batch, p.m, p.n), dtype=dtype)
        with np.errstate(invalid="ignore", over="ignore", under="ignore"):
            for batch in np.ndindex(p.batch):
                values = self.values[batch]
                masks = self.masks[batch]
                rhs = self.right[batch]
                dest = output[batch]
                for start in range(0, p.m, 32):
                    rows = slice(start, start+32)
                    for slot in range(p.geometry.width):
                        group, rank = divmod(slot, 2)
                        select = 4*group + _OFFSETS[masks[rows, group], rank].astype(np.int64)
                        left = numeric(values[rows, slot], p.kind.input).astype(dtype)
                        for first in range(0, p.n, 512):
                            cols = slice(first, first+512)
                            right = numeric(rhs[select, cols], p.kind.input).astype(dtype)
                            dest[rows, cols] += left[:, None] * right
        return output


def execute(problem: Problem, args: tuple[Tensor, ...]):
    data = Sources(problem, args)
    return epilogue(problem, args, data.product())
