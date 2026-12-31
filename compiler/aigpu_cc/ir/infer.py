# SPDX-License-Identifier: Apache-2.0
"""TensorIR operation verification and canonical type inference."""

from __future__ import annotations

from .attributes import AttrReader, Attributes, freeze
from .neural import attention, convolution, matmul, normalization, pooling, quantized, require_fp, rope
from .shape import MOVEMENT, REDUCTIONS, check_arity, movement, reduction, same_dtype
from .types import DType, InvalidIR, TensorType, broadcast_shape, check_name


FLOAT_UNARY = frozenset({
    "exp", "log", "log1p", "expm1", "sqrt", "rsqrt", "sin", "cos", "tanh",
    "sigmoid", "silu", "gelu", "erf", "floor", "ceil", "round", "reciprocal",
})
NUMERIC_UNARY = frozenset({"abs", "neg", "relu", "square", "clamp"})
PREDICATES = frozenset({"isfinite", "isnan", "isinf"})
COMPARISONS = frozenset({"eq", "ne", "lt", "le", "gt", "ge"})
LOGICAL = frozenset({"logical_and", "logical_or", "logical_xor"})
BINARY = frozenset({"add", "sub", "mul", "minimum", "maximum", "div", "floor_div", "mod"})
ELEMENTWISE = (
    FLOAT_UNARY | NUMERIC_UNARY | PREDICATES | COMPARISONS | LOGICAL | BINARY
    | {"logical_not", "where", "cast"}
)
PACKED = frozenset({"dot_scaled", "block_scale", "block_quantize", "block_dequantize"})
KINDS = ELEMENTWISE | REDUCTIONS | MOVEMENT | PACKED | {
    "matmul", "conv2d", "max_pool2d", "avg_pool2d", "layer_norm", "rms_norm",
    "softmax", "log_softmax", "swiglu", "geglu", "attention", "rope",
    "quantize", "dequantize", "requantize", "arange", "fill", "normalize_apply",
    "expert_mlp", "dot_sparse", "conv2d_dx", "conv2d_dw", "scalar_map",
}


def _elementwise(kind: str, inputs: tuple[TensorType, ...], attrs: AttrReader) -> TensorType:
    if kind == "where":
        check_arity(inputs, 3)
        if inputs[0].dtype != DType.BOOL:
            raise InvalidIR("where predicate must be boolean")
        dtype = same_dtype(inputs[1:])
        return TensorType(broadcast_shape(*(t.shape for t in inputs)), dtype)
    if kind in BINARY or kind in LOGICAL or kind in COMPARISONS:
        check_arity(inputs, 2)
        dtype = same_dtype(inputs)
        shape = broadcast_shape(*(t.shape for t in inputs))
        if kind in LOGICAL:
            if dtype != DType.BOOL:
                raise InvalidIR("logical operators require boolean inputs")
        elif kind in COMPARISONS:
            dtype = DType.BOOL
        elif dtype == DType.BOOL:
            raise InvalidIR("numeric operands required")
        elif kind == "div" and not dtype.floating:
            raise InvalidIR("div expects floating inputs")
        elif kind in ("floor_div", "mod") and not dtype.integral:
            raise InvalidIR("integer operands required")
        return TensorType(shape, dtype)

    check_arity(inputs, 1)
    x = inputs[0]
    if kind == "cast":
        target = DType(attrs.option("dtype", tuple(t.value for t in DType)))
        if target.integral:
            attrs.flag("saturate")
        return x.cast(target)
    if kind in PREDICATES:
        require_fp(x)
        return x.cast(DType.BOOL)
    if kind == "logical_not":
        if x.dtype != DType.BOOL:
            raise InvalidIR("logical_not requires a boolean input")
    elif kind in FLOAT_UNARY:
        require_fp(x)
    elif kind in NUMERIC_UNARY:
        if x.dtype == DType.BOOL:
            raise InvalidIR("numeric input required")
        if kind == "clamp":
            if x.dtype.integral:
                low, high = x.dtype.bounds
                minimum = attrs.int("minimum", low, high)
                attrs.int("maximum", minimum, high)
            elif attrs.number("minimum") > attrs.number("maximum"):
                raise InvalidIR("clamp minimum exceeds maximum")
    else:
        raise InvalidIR(f"unknown elementwise operator {kind!r}")
    return x


def _infer(kind: str, inputs: tuple[TensorType, ...], attrs: AttrReader) -> TensorType:
    if kind == "scalar_map":
        from .maps import infer as infer_map
        return infer_map(inputs, attrs)
    if kind in ELEMENTWISE:
        return _elementwise(kind, inputs, attrs)
    if kind in MOVEMENT:
        return movement(kind, inputs, attrs)
    if kind in REDUCTIONS:
        return reduction(kind, inputs, attrs)
    if kind in PACKED:
        from .microscale import infer_packed
        return infer_packed(kind, inputs, attrs)
    if kind == "matmul":
        return matmul(inputs, attrs)
    if kind == "conv2d":
        return convolution(inputs, attrs)
    if kind in ("conv2d_dx", "conv2d_dw"):
        from ..conv.signature import infer_gradient
        return infer_gradient(kind, inputs, attrs)
    if kind in ("max_pool2d", "avg_pool2d"):
        return pooling(kind, inputs, attrs)
    if kind in ("layer_norm", "rms_norm"):
        return normalization(kind, inputs, attrs)
    if kind == "normalize_apply":
        from ..norm.signature import infer as infer_normalize
        return infer_normalize(inputs, attrs)
    if kind == "expert_mlp":
        from ..moe.signature import infer as infer_experts
        return infer_experts(inputs, attrs)
    if kind == "dot_sparse":
        from ..sparse.problem import infer as infer_sparse
        return infer_sparse(inputs, attrs)
    if kind in ("softmax", "log_softmax"):
        check_arity(inputs, 1)
        require_fp(inputs[0])
        attrs.axis(inputs[0].rank)
        return inputs[0]
    if kind in ("swiglu", "geglu"):
        check_arity(inputs, 2)
        require_fp(inputs[0])
        if inputs[1] != inputs[0]:
            raise InvalidIR("gated activation requires identical tensors")
        return inputs[0]
    if kind == "attention":
        return attention(inputs, attrs)
    if kind == "rope":
        return rope(inputs, attrs)
    if kind in ("quantize", "dequantize", "requantize"):
        return quantized(kind, inputs, attrs)
    if kind == "arange":
        check_arity(inputs, 0)
        low, high = DType.I32.bounds
        start = attrs.int("start", low, high, default=0)
        stop = attrs.int("stop", low, high)
        step = attrs.int("step", low, high, default=1)
        if step == 0:
            raise InvalidIR("arange step cannot be zero")
        return TensorType((len(range(start, stop, step)),), DType.I32)
    if kind == "fill":
        check_arity(inputs, 0)
        dtype = DType(attrs.option("dtype", tuple(t.value for t in DType)))
        if dtype.integral:
            attrs.int("value", *dtype.bounds)
        elif dtype.floating:
            attrs.number("value")
        else:
            attrs.flag("value")
        return TensorType(attrs.dims("shape", minimum=1), dtype)
    raise InvalidIR(f"unknown TensorIR operator {kind!r}")


def infer(kind: str, inputs: tuple[TensorType, ...], attrs=()) -> tuple[TensorType, Attributes]:
    check_name(kind, "operation")
    if not isinstance(inputs, (tuple, list)) or not all(isinstance(t, TensorType) for t in inputs):
        raise InvalidIR("expected a sequence of tensor operand types")
    reader = AttrReader(freeze(attrs))
    try:
        result = _infer(kind, tuple(inputs), reader)
        return result, reader.finish()
    except InvalidIR as exc:
        raise InvalidIR(f"{kind}: {exc}") from exc
