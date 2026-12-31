# SPDX-License-Identifier: Apache-2.0
"""Verification of packed values, per-group scale planes and contraction axes."""

from __future__ import annotations

from ..lowp.formats import Format
from ..lowp.geometry import Blocks, Dot
from .attributes import AttrReader
from .shape import check_arity
from .types import DType, MAX_DIM, TensorType


_NAMES = tuple(kind.value for kind in Format)


def infer_packed(kind: str, inputs: tuple[TensorType, ...], attrs: AttrReader) -> TensorType:
    if kind == "dot_scaled":
        check_arity(inputs, 4)
        problem = Dot.infer(*inputs,
                            lhs_format=attrs.option("lhs_format", _NAMES),
                            rhs_format=attrs.option("rhs_format", _NAMES),
                            length=attrs.int("length", 1, MAX_DIM),
                            transpose_a=attrs.flag("transpose_a"),
                            transpose_b=attrs.flag("transpose_b"))
        return problem.output

    check_arity(inputs, 1 if kind == "block_scale" else 2)
    spec = inputs[0]
    axis = attrs.axis(spec.rank)
    format = Format(attrs.option("format", _NAMES))
    if kind == "block_dequantize":
        length = attrs.int("length", 1, MAX_DIM)
        blocks = Blocks.from_values(spec, format, axis, length)
        blocks.check_scales(inputs[1])
        return TensorType(blocks.shape, DType.FP32)

    blocks = Blocks(spec.shape, format, axis)
    blocks.check_source(spec)
    if kind == "block_scale":
        return blocks.scales
    blocks.check_scales(inputs[1])
    return blocks.values
