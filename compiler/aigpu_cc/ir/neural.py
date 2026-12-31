# SPDX-License-Identifier: Apache-2.0
"""Type rules for dense, normalization, attention and spatial operators."""

from __future__ import annotations

import math

from .attributes import AttrReader
from .shape import broadcast_into, check_arity, same_dtype
from .types import DType, InvalidIR, MAX_DIM, TensorType, broadcast_shape


def require_fp(value: TensorType):
    if not value.dtype.floating:
        raise InvalidIR(f"floating tensor required, got {value}")


def matrix_dimensions(a: TensorType, b: TensorType, trans_a: bool, trans_b: bool):
    if min(a.rank, b.rank) < 2:
        raise InvalidIR("matmul operands must have rank at least two")
    m, k = a.shape[-2:][::-1] if trans_a else a.shape[-2:]
    kk, n = b.shape[-2:][::-1] if trans_b else b.shape[-2:]
    if k != kk:
        raise InvalidIR(f"matmul inner dimensions disagree: {k} and {kk}")
    return broadcast_shape(a.shape[:-2], b.shape[:-2]), m, k, n


def epilogue(attrs: AttrReader, output: DType):
    choices = ("none", "relu", "silu", "gelu") if output.floating else ("none", "relu")
    attrs.option("activation", choices, "none")


def matmul(inputs: tuple[TensorType, ...], attrs: AttrReader) -> TensorType:
    check_arity(inputs, 2, 3)
    a, b = inputs[:2]
    dtype = same_dtype((a, b))
    if dtype not in (DType.I8, DType.U8) and not dtype.floating:
        raise InvalidIR("matmul supports floating or 8-bit integer inputs")
    batch, m, k, n = matrix_dimensions(a, b, attrs.flag("transpose_a"), attrs.flag("transpose_b"))
    result = TensorType(batch + (m, n), dtype.accumulator)
    if dtype.integral and k * max(abs(x) for x in dtype.bounds) ** 2 > (1 << 31) - 1:
        raise InvalidIR("matmul may exceed signed 32-bit accumulation range")
    if len(inputs) == 3:
        bias = inputs[2]
        if bias.dtype != result.dtype:
            raise InvalidIR("bias must match matmul accumulation dtype")
        broadcast_into(bias, result.shape)
    epilogue(attrs, result.dtype)
    return result


def normalization(kind: str, inputs: tuple[TensorType, ...], attrs: AttrReader) -> TensorType:
    check_arity(inputs, 1, 3 if kind == "layer_norm" else 2)
    x = inputs[0]
    require_fp(x)
    axis = attrs.axis(x.rank)
    attrs.number("epsilon", 1e-5, positive=True)
    for parameter in inputs[1:]:
        if parameter.shape != x.shape[axis:]:
            raise InvalidIR("normalization parameter shape differs from normalized axes")
        if parameter.dtype not in (x.dtype, DType.FP32):
            raise InvalidIR("normalization parameter dtype must match input or be fp32")
    return x


def attention(inputs: tuple[TensorType, ...], attrs: AttrReader) -> TensorType:
    check_arity(inputs, 3, 4)
    q, k, v = inputs[:3]
    require_fp(q)
    same_dtype((q, k, v))
    if any(t.rank != 4 for t in (q, k, v)):
        raise InvalidIR("attention uses [batch, heads, length, width]")
    batch, heads, tokens, width = q.shape
    if k.shape[0] != batch or k.shape[3] != width:
        raise InvalidIR("attention Q and K must agree on batch and width")
    if k.shape[:3] != v.shape[:3]:
        raise InvalidIR("attention K and V must agree on batch, heads and length")
    if heads % k.shape[1]:
        raise InvalidIR("query head count must be a multiple of KV head count")
    if len(inputs) == 4:
        mask = inputs[3]
        if mask.dtype not in (DType.BOOL, DType.FP32):
            raise InvalidIR("attention mask must be boolean or fp32")
        broadcast_into(mask, (batch, heads, tokens, k.shape[2]))
    attrs.number("scale", 1.0 / math.sqrt(width), positive=True)
    causal = attrs.flag("causal")
    if causal and tokens > k.shape[2]:
        raise InvalidIR("causal attention needs at least as many keys as queries")
    attrs.int("window_left", -1, MAX_DIM, default=-1)
    attrs.int("window_right", -1, MAX_DIM, default=-1)
    # The explicit attention operator defines a zero result for an empty
    # row. A fused ordinary softmax must preserve its undefined (NaN)
    # row instead. Keep the default absent in older normalized graphs.
    if "empty" in attrs.pending:
        attrs.option("empty", ("zero", "nan"))
    return TensorType((batch, heads, tokens, v.shape[3]), q.dtype)


def rope(inputs: tuple[TensorType, ...], attrs: AttrReader) -> TensorType:
    check_arity(inputs, 3)
    x, cosine, sine = inputs
    require_fp(x)
    if x.rank < 2:
        raise InvalidIR("rotary embedding needs position and feature dimensions")
    if cosine != sine or cosine.dtype not in (x.dtype, DType.FP32):
        raise InvalidIR("rotary coefficients must match and use input dtype or fp32")
    width = attrs.int("width", 2, x.shape[-1], default=x.shape[-1])
    if width % 2:
        raise InvalidIR("rotary width must be even")
    broadcast_into(cosine, x.shape[:-1] + (width // 2,))
    attrs.flag("interleaved")
    return x


def _spatial_output(x: TensorType, channels: int, kernel: tuple[int, ...],
                    attrs: AttrReader, *, convolution: bool) -> tuple[int, ...]:
    stride = attrs.dims("stride", size=2, minimum=1, default=(1, 1))
    pads = attrs.dims("padding", size=4, minimum=0, default=(0, 0, 0, 0))
    dilation = (1, 1)
    if convolution:
        dilation = attrs.dims("dilation", size=2, minimum=1, default=(1, 1))
    result = [x.shape[0], channels]
    for i in range(2):
        extent = (kernel[i] - 1) * dilation[i] + 1
        if not convolution and (pads[i] >= extent or pads[i + 2] >= extent):
            raise InvalidIR("pooling windows must contain a valid element")
        available = x.shape[2 + i] + pads[i] + pads[i + 2] - extent
        if available < 0:
            raise InvalidIR("kernel exceeds padded input")
        result.append(available // stride[i] + 1)
    return tuple(result)


def convolution(inputs: tuple[TensorType, ...], attrs: AttrReader) -> TensorType:
    check_arity(inputs, 2, 3)
    x, w = inputs[:2]
    same_dtype((x, w))
    if x.rank != 4 or w.rank != 4:
        raise InvalidIR("conv2d requires NCHW input and OIHW filters")
    if not x.dtype.floating and x.dtype != DType.I8:
        raise InvalidIR("conv2d requires floating or i8 inputs")
    groups = attrs.int("groups", 1, x.shape[1], default=1)
    if w.shape[0] % groups or w.shape[1] * groups != x.shape[1]:
        raise InvalidIR("invalid grouped convolution channel counts")
    dtype = x.dtype.accumulator
    if dtype.integral and math.prod(w.shape[1:]) * 16384 > (1 << 31) - 1:
        raise InvalidIR("conv2d may exceed signed 32-bit accumulation range")
    if len(inputs) == 3:
        bias = inputs[2]
        if bias.shape != (w.shape[0],) or bias.dtype != dtype:
            raise InvalidIR("convolution bias requires one accumulator per output channel")
    shape = _spatial_output(x, w.shape[0], w.shape[2:], attrs, convolution=True)
    epilogue(attrs, dtype)
    return TensorType(shape, dtype)


def pooling(kind: str, inputs: tuple[TensorType, ...], attrs: AttrReader) -> TensorType:
    check_arity(inputs, 1)
    x = inputs[0]
    if x.rank != 4:
        raise InvalidIR("pooling requires NCHW input")
    if kind == "avg_pool2d":
        require_fp(x)
        attrs.flag("include_pad")
    elif x.dtype == DType.BOOL:
        raise InvalidIR("max_pool2d requires numeric input")
    kernel = attrs.dims("kernel", size=2, minimum=1)
    shape = _spatial_output(x, x.shape[1], kernel, attrs, convolution=False)
    return TensorType(shape, x.dtype)


def quantized(kind: str, inputs: tuple[TensorType, ...], attrs: AttrReader) -> TensorType:
    if kind == "requantize":
        check_arity(inputs, 1)
        if inputs[0].dtype != DType.I32:
            raise InvalidIR("requantize requires i32 input")
        attrs.int("multiplier", 1, MAX_DIM, default=1)
        attrs.int("shift", 0, 62)
        attrs.option("rounding", ("floor", "nearest_even"), "nearest_even")
        target = DType(attrs.option("dtype", ("i8", "u8"), "i8"))
        low, high = target.bounds
        attrs.int("zero_point", low, high, default=0)
        lower = attrs.int("minimum", low, high, default=low)
        attrs.int("maximum", lower, high, default=high)
        return inputs[0].cast(target)

    check_arity(inputs, 2, 3)
    value, scales = inputs[:2]
    if scales.dtype != DType.FP32:
        raise InvalidIR("quantization scales require fp32")
    broadcast_into(scales, value.shape)
    if kind == "quantize":
        require_fp(value)
        quantized_type = DType(attrs.option("dtype", ("i8", "u8"), "i8"))
        target = quantized_type
    else:
        if value.dtype not in (DType.I8, DType.U8):
            raise InvalidIR("dequantization requires i8 or u8")
        quantized_type = value.dtype
        target = DType.FP32
    if len(inputs) == 3:
        zero = inputs[2]
        if zero.dtype != quantized_type:
            raise InvalidIR("zero point must have the quantized dtype")
        broadcast_into(zero, value.shape)
    return value.cast(target)
