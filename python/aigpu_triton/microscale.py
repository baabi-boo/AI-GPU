# SPDX-License-Identifier: Apache-2.0
"""Compile packed blocks, including per-program and batched scaled dots."""

from __future__ import annotations

from aigpu_cc import DType
from aigpu_cc.ir.types import axis_index
from aigpu_cc.lowp import Dot, Format

from .contracts import dtype, flag, positive, require
from .emitter import Emitter


_ALIASES = {
    "e2m1": Format.MXFP4,
    "e2m3": Format.MXFP6_E2M3,
    "e3m2": Format.MXFP6_E3M2,
    "e4m3": Format.MXFP8,
    "e5m2": Format.MXBF8,
}


def precision(value: str) -> Format:
    require(type(value) is str, "packed format must be a compile-time string")
    return Format.parse(_ALIASES.get(value, value))


class Microscale:
    def __init__(self, emit: Emitter):
        self.emit = emit

    def _affine(self, name, source, scale, zero_point, encoding):
        """Align the program axis before broadcasting quantization parameters."""
        e = self.emit
        factors = e.as_value(scale)
        require(factors.dtype is DType.FP32, "quantization scale must be FP32")
        args = [source.name, e.align(factors, source.ndim)]
        if zero_point is not None:
            zero = e.as_value(zero_point)
            require(zero.dtype.integral, "zero point must have integer elements")
            args.append(e.align(e.cast(zero, encoding), source.ndim))
        options = {"dtype": encoding.value} if name == "quantize" else {}
        return e.value(e.operation(name, *args, **options))

    def quantize(self, x, scale, zero_point=None, *, dtype=DType.I8):
        """Round scaled values to nearest-even and saturate to signed or unsigned bytes."""
        require(type(dtype) is DType and dtype in (DType.I8, DType.U8),
                "quantize requires tl.int8 or tl.uint8 storage")
        return self._affine("quantize", self.emit.as_value(x), scale, zero_point, dtype)

    def dequantize(self, x, scale, zero_point=None):
        source = self.emit.as_value(x)
        require(source.dtype in (DType.I8, DType.U8), "dequantize requires signed or unsigned bytes")
        return self._affine("dequantize", source, scale, zero_point, source.dtype)

    def block_scale(self, x, format, axis=-1):
        source = self.emit.as_value(x)
        index = axis_index(axis, source.ndim) + 1
        kind = precision(format)
        name = self.emit.operation("block_scale", source.name, format=kind.value, axis=index)
        return self.emit.value(name)

    def block_quantize(self, x, scales, format, axis=-1):
        source = self.emit.as_value(x)
        factors = self.emit.as_value(scales)
        index = axis_index(axis, source.ndim) + 1
        kind = precision(format)
        name = self.emit.operation("block_quantize", source.name, factors.name,
                                   format=kind.value, axis=index)
        return self.emit.value(name)

    def block_pack(self, x, format, axis=-1):
        scales = self.block_scale(x, format, axis)
        return self.block_quantize(x, scales, format, axis), scales

    def block_dequantize(self, x, scales, format, length, axis=-1):
        source = self.emit.as_value(x)
        factors = self.emit.as_value(scales)
        index = axis_index(axis, source.ndim) + 1
        kind = precision(format)
        name = self.emit.operation("block_dequantize", source.name, factors.name,
                                   format=kind.value, length=positive(length, "length"), axis=index)
        return self.emit.value(name)

    def dot_scaled(self, lhs, lhs_scale, lhs_format, rhs, rhs_scale, rhs_format, acc=None, *,
                   length=None, transpose_a=False, transpose_b=False, out_dtype=DType.FP32):
        """Contraction is scalar FP32 in ascending K followed by an optional FP32 add."""
        e = self.emit
        left, right = e.as_value(lhs), e.as_value(rhs)
        require(left.ndim == right.ndim and left.ndim in (2, 3),
                "dot_scaled expects two matrices or two equal-rank batches")
        lscale, rscale = e.as_value(lhs_scale), e.as_value(rhs_scale)
        target = dtype(out_dtype, "dot_scaled result")
        require(target.floating, "dot_scaled needs a floating result")
        names = left.name, lscale.name, right.name, rscale.name
        problem = Dot.infer(*(e.type(name) for name in names),
                            lhs_format=precision(lhs_format),
                            rhs_format=precision(rhs_format),
                            length=length,
                            transpose_a=flag(transpose_a, "transpose_a"),
                            transpose_b=flag(transpose_b, "transpose_b"))
        value = e.value(e.operation("dot_scaled", *names, **problem.attributes()))
        if acc is not None:
            other = e.as_value(acc)
            require(other.dtype is DType.FP32 and other.shape == value.shape,
                    "dot_scaled accumulator must match the FP32 result shape")
            value = e.elementwise("add", value, other)
        return e.cast(value, target)
