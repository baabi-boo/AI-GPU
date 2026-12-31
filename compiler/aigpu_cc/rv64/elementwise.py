# SPDX-License-Identifier: Apache-2.0
"""Scalar ALU, activation, quantization and generator lowering."""

from __future__ import annotations

from ..ir import DType, InvalidIR
from ..ir.infer import BINARY, COMPARISONS, LOGICAL
from .emit import Kernel, constrain, literal, raw_literal


_UNARY = {
    "neg": "(-x)",
    "square": "(x * x)",
    "exp": "expf(x)",
    "log": "logf(x)",
    "log1p": "log1pf(x)",
    "expm1": "expm1f(x)",
    "sqrt": "sqrtf(x)",
    "rsqrt": "(1.0f / sqrtf(x))",
    "sin": "sinf(x)",
    "cos": "cosf(x)",
    "tanh": "tanhf(x)",
    "sigmoid": "sigmoid(x)",
    "erf": "erff(x)",
    "floor": "integral_float(x, Direction::down)",
    "ceil": "integral_float(x, Direction::up)",
    "round": "integral_float(x, Direction::nearest_even)",
    "reciprocal": "(1.0f / x)",
    "logical_not": "(!x)",
    "isnan": "nan32(x)",
    "isinf": "((bits(x) & 0x7fffffffu) == 0x7f800000u)",
    "isfinite": "finite32(x)",
}
_INFIX = {
    "add": "+",
    "sub": "-",
    "mul": "*",
    "div": "/",
    "eq": "==",
    "ne": "!=",
    "lt": "<",
    "le": "<=",
    "gt": ">",
    "ge": ">=",
    "logical_and": "&&",
    "logical_or": "||",
    "logical_xor": "!=",
}
_BINARY = {
    "mod": "modulo(x, y, done, item)",
    "floor_div": "floor_divide(x, y, done, item)",
    "minimum": "lesser(x, y)",
    "maximum": "greater(x, y)",
}


def activation(kind: str, x: str, dtype: DType) -> str:
    if kind == "none":
        return x
    if kind == "relu":
        zero = "0.0f" if dtype.floating else "int64_t(0)"
        return f"greater({x}, {zero})"
    if kind in ("silu", "gelu") and dtype.floating:
        return f"{kind}({x})"
    raise InvalidIR(f"unsupported activation {kind!r}")


def epilogue(k: Kernel, value: str, bias: str | None):
    if bias is not None:
        addition = f"{value} + {bias}"
        if k.dtype.integral:
            # The bias must fit the accumulator before a following ReLU can
            # mask a negative overflow.
            addition = constrain(addition, k.dtype)
        k.let("biased", addition)
        value = "biased"
    k.store(activation(k.opts["activation"], value, k.dtype))


def _cast(k: Kernel):
    dtype = k.dtype
    if k.values[0].spec.dtype == dtype:
        k.store(k.read(0, raw=True), raw=True)
        return
    k.let("x", k.read(0))
    if dtype.floating:
        k.store("float(x)")
    elif dtype == DType.BOOL:
        k.store("x != 0")
    else:
        lo, hi = dtype.bounds
        saturate = k.opts["saturate"]
        if k.values[0].spec.dtype.floating:
            flag = "true" if saturate else "false"
            k.store(f"from_float(x, {lo}, {hi}, {flag}, done, item)")
        elif saturate:
            k.store(f"clip(x, {lo}, {hi})")
        else:
            k.store("x")


def elementwise(k: Kernel):
    kind = k.kind
    if kind == "cast":
        _cast(k)
        return
    k.let("x", k.read(0))
    if kind in _UNARY:
        k.store(_UNARY[kind])
    elif kind == "abs":
        k.store("fabsf(x)" if k.dtype.floating else "(x < 0 ? -x : x)")
    elif kind == "clamp":
        low = literal(k.opts["minimum"], k.dtype)
        high = literal(k.opts["maximum"], k.dtype)
        k.store(f"lesser(greater(x, {low}), {high})")
    elif kind in BINARY or kind in COMPARISONS or kind in LOGICAL:
        k.let("y", k.read(1))
        if kind in _INFIX:
            k.store(f"(x {_INFIX[kind]} y)")
        else:
            k.store(_BINARY[kind])
    elif kind == "where":
        k.store(f"(x ? {k.read(1)} : {k.read(2)})")
    elif kind in ("geglu", "swiglu"):
        gate = "gelu" if kind == "geglu" else "silu"
        k.store(f"{activation(gate, 'x', k.dtype)} * {k.read(1)}")
    else:
        k.store(activation(kind, "x", k.dtype))


def generator(k: Kernel):
    if k.kind == "fill":
        k.store(raw_literal(k.opts["value"], k.dtype), raw=True)
    elif k.kind == "arange":
        start = k.opts["start"]
        step = k.opts["step"]
        k.store(f"int64_t({start}) + int64_t(item) * int64_t({step})")
    else:
        raise InvalidIR(f"{k.kind}: unknown generator")


def quantized(k: Kernel):
    k.let("x", k.read(0))
    if k.kind == "requantize":
        opts = k.opts
        nearest = "true" if opts["rounding"] == "nearest_even" else "false"
        expression = (f"requantize(x, {opts['multiplier']}, {opts['shift']}u, {nearest}, "
                      f"{opts['zero_point']}, {opts['minimum']}, {opts['maximum']})")
        k.store(expression)
        return
    k.let("scale", f"check_scale({k.read(1)}, done, item)")
    k.let("zero", k.read(2) if len(k.values) == 3 else "int64_t(0)")
    if k.kind == "quantize":
        lo, hi = k.dtype.bounds
        k.store(f"quantize(x, scale, zero, {lo}, {hi}, done, item)")
    elif k.kind == "dequantize":
        k.store("(float(x) - float(zero)) * scale")
    else:
        raise InvalidIR(f"{k.kind}: unknown quantization")
