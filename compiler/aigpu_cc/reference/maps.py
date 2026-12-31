# SPDX-License-Identifier: Apache-2.0
"""Run a portable scalar map in bounded packets without a full tensor per local value."""

from __future__ import annotations

import numpy as np

from ..ir import InvalidIR, Tensor
from ..ir.maps import Formula
from ..ir.types import integer


_FUNCS = {
    "neg": np.negative, "abs": np.abs, "square": np.square, "sqrt": np.sqrt,
    "add": np.add, "sub": np.subtract, "mul": np.multiply, "div": np.divide,
}


def check_bindings(node, args):
    """Equal SSA names address the same tensor, even on direct node replay."""
    seen = {}
    for name, tensor in zip(node.inputs, args, strict=True):
        if seen.setdefault(name, tensor) != tensor:
            raise InvalidIR("duplicate scalar map operands have differing data")


def packets(args, shape, elements, width):
    """Yield row-major views of one broadcast argument packet in logical order."""
    integer(width, "scalar packet size", 1, 65536)
    views = [np.broadcast_to(x.array(), shape) for x in args]
    for begin in range(0, elements, width):
        end = min(begin+width, elements)
        yield begin, end, tuple(a.flat[begin:end] for a in views)


def _execute(formula, args, *, width=32768):
    """Round each operation independently, including intermediate values with multiple users."""
    if (type(formula) is not Formula or type(args) not in (list, tuple) or len(args) != formula.arity
            or not all(type(t) is Tensor for t in args)):
        raise InvalidIR("expected a scalar formula and its typed tensor operands")
    t = formula.types(tuple(t.type for t in args))[-1]
    integer(width, "scalar packet size", 1, 65536)
    output = np.empty(t.numel, dtype=np.float32)
    with np.errstate(over="ignore", divide="ignore", under="ignore", invalid="ignore"):
        for begin, end, pieces in packets(args, t.shape, t.numel, width):
            values = list(pieces)
            for op in formula.steps:
                operands = tuple(values[k] for k in op.sources)
                values.append(_FUNCS[op.op](*operands))
            output[begin:end] = values[-1]
    return Tensor.from_array(output.reshape(t.shape), t)
