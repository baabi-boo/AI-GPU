# SPDX-License-Identifier: Apache-2.0
"""Executable scalar conventions for the explicit CPU reference target."""

from __future__ import annotations

import math

import numpy as np

from ..ir import ArithmeticFault, DType, InvalidIR, Node, Tensor, TensorType


def wide(array: np.ndarray) -> np.ndarray:
    if array.dtype.kind in "iu":
        return array.astype(np.int64, copy=False)
    if array.dtype.kind == "f":
        return array.astype(np.float32, copy=False)
    return array


def _erf(x):
    return np.asarray(np.frompyfunc(math.erf, 1, 1)(x), dtype=np.float32)


def sigmoid(x):
    mag = np.exp(-np.abs(x))
    denominator = 1.0 + mag
    return np.where(x >= 0, 1.0 / denominator, mag / denominator)


def activate(kind: str, x):
    if kind == "none":
        return x
    if kind == "relu":
        return np.maximum(x, 0)
    if kind == "silu":
        return x * sigmoid(x)
    if kind == "gelu":
        return x * (0.5 * (1.0 + _erf(x * np.float32(math.sqrt(0.5)))))
    raise InvalidIR(f"unsupported activation {kind!r}")


def _cast(array, spec: TensorType, opts: dict):
    target = spec.dtype
    if target == DType.BOOL:
        return array != 0
    if target.integral:
        if array.dtype.kind == "f":
            if not np.all(np.isfinite(array)):
                raise ArithmeticFault("nonfinite floating-to-integer conversion")
            # Widen before clamping so INT_MAX cannot round up to 2**31.
            array = np.trunc(array.astype(np.float64))
        else:
            array = array.astype(np.int64, copy=False)
        low, high = target.bounds
        if opts["saturate"]:
            array = np.clip(array, low, high)
        elif array.min() < low or array.max() > high:
            raise ArithmeticFault(f"cast exceeds {target.value}")
        return array.astype(np.int64)
    return array.astype(np.float32)


_UNARY = {
    "abs": np.abs,
    "neg": np.negative,
    "square": np.square,
    "exp": np.exp,
    "log": np.log,
    "log1p": np.log1p,
    "expm1": np.expm1,
    "sqrt": np.sqrt,
    "sin": np.sin,
    "cos": np.cos,
    "tanh": np.tanh,
    "sigmoid": sigmoid,
    "erf": _erf,
    "floor": np.floor,
    "ceil": np.ceil,
    "round": np.rint,
    "reciprocal": np.reciprocal,
    "isfinite": np.isfinite,
    "isnan": np.isnan,
    "isinf": np.isinf,
    "logical_not": np.logical_not,
}
_BINARY = {
    "add": np.add,
    "sub": np.subtract,
    "mul": np.multiply,
    "div": np.divide,
    "mod": np.remainder,
    "floor_div": np.floor_divide,
    "minimum": np.minimum,
    "maximum": np.maximum,
    "logical_and": np.logical_and,
    "logical_or": np.logical_or,
    "logical_xor": np.logical_xor,
    "eq": np.equal,
    "ne": np.not_equal,
    "gt": np.greater,
    "ge": np.greater_equal,
    "lt": np.less,
    "le": np.less_equal,
}


def elementwise(node: Node, args: tuple[Tensor, ...]) -> Tensor:
    kind = node.kind
    opts = node.options
    x = wide(args[0].array())
    if kind == "cast":
        if args[0].type == node.type:
            return args[0]
        result = _cast(x, node.type, opts)
    elif kind in _UNARY:
        result = _UNARY[kind](x)
    elif kind in _BINARY:
        y = wide(args[1].array())
        if kind in ("mod", "floor_div") and np.any(y == 0):
            raise ArithmeticFault("integer division by zero")
        result = _BINARY[kind](x, y)
    elif kind == "where":
        result = np.where(x, args[1].array(), args[2].array())
    elif kind == "clamp":
        result = np.clip(x, opts["minimum"], opts["maximum"])
    elif kind == "rsqrt":
        result = np.reciprocal(np.sqrt(x))
    else:
        result = activate(kind, x)
    return Tensor.from_array(result, node.type)


def checked_reduction(x: np.ndarray, count: int):
    if x.dtype.kind in "iu" and count > (1 << 32):
        raise ArithmeticFault("integer reduction may exceed the reference accumulator")


def reduction(node: Node, args: tuple[Tensor, ...]) -> Tensor:
    opts = node.options
    kind = node.kind
    if kind == "segmented_sum":
        from .segments import ordered
        return ordered(node, args)
    x = wide(args[0].array())
    keep = opts.get("keepdims", False)
    if kind in ("argmax", "argmin"):
        operation = np.argmax if kind == "argmax" else np.argmin
        result = operation(x, axis=opts["axis"], keepdims=keep)
    elif kind == "topk_indices":
        axis = opts["axis"]
        if x.dtype.kind == "f" and np.any(np.isnan(x)):
            raise ArithmeticFault("top-k requires ordered data")
        order = np.argsort(-x if opts["largest"] else x, axis=axis, kind="stable")
        result = np.take(order, np.arange(opts["k"]), axis=axis)
    elif kind == "cumsum":
        axis = opts["axis"]
        checked_reduction(x, x.shape[axis])
        if opts["reverse"]:
            x = np.flip(x, axis)
        result = np.cumsum(x, axis=axis)
        if opts["exclusive"]:
            result = np.roll(result, 1, axis)
            index = [slice(None)] * x.ndim
            index[axis] = 0
            result[tuple(index)] = 0
        if opts["reverse"]:
            result = np.flip(result, axis)
    else:
        axes = opts["axes"]
        if kind == "logsumexp":
            maximum = np.max(x, axis=axes, keepdims=True)
            shift = np.where(np.isfinite(maximum), maximum, 0.0)
            result = np.log(np.sum(np.exp(x - shift), axis=axes, keepdims=True)) + shift
            if not keep:
                result = np.squeeze(result, axis=axes)
        elif kind == "variance":
            result = np.var(x, axis=axes, ddof=opts["correction"], keepdims=keep)
        else:
            functions = {
                "sum": np.sum, "min": np.min, "max": np.max, "any": np.any,
                "all": np.all, "mean": np.mean,
            }
            if kind == "sum":
                checked_reduction(x, math.prod(x.shape[i] for i in axes))
            result = functions[kind](x, axis=axes, keepdims=keep)
    return Tensor.from_array(result, node.type)


def requantize(x, opts):
    product = x.astype(np.int64) * opts["multiplier"]
    shift = opts["shift"]
    quotient = product >> shift
    if shift and opts["rounding"] == "nearest_even":
        remainder = product & ((1 << shift) - 1)
        half = 1 << (shift - 1)
        increment = (remainder > half) | ((remainder == half) & ((quotient & 1) != 0))
        quotient += increment
    return np.clip(quotient + opts["zero_point"], opts["minimum"], opts["maximum"])


def quantized(node: Node, args: tuple[Tensor, ...]) -> Tensor:
    x = args[0].array()
    if node.kind == "requantize":
        result = requantize(x, node.options)
    else:
        scale = args[1].array()
        if not np.all(np.isfinite(scale) & (scale > 0)):
            raise ArithmeticFault("quantization scales must be finite and positive")
        zero = args[2].array().astype(np.float32) if len(args) == 3 else np.float32(0)
        if node.kind == "quantize":
            if not np.all(np.isfinite(x)):
                raise ArithmeticFault("cannot quantize nonfinite values")
            scaled = np.rint(x.astype(np.float32) / scale) + zero
            result = np.clip(scaled, *node.type.dtype.bounds).astype(np.int64)
        else:
            result = (x.astype(np.float32) - zero) * scale
    return Tensor.from_array(result, node.type)
