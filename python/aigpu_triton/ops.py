# SPDX-License-Identifier: Apache-2.0
"""Scalar folding and overload resolution for block operators."""

from __future__ import annotations

import math
import operator

from aigpu_cc import DType
from aigpu_cc.ir.infer import BINARY, COMPARISONS
from aigpu_cc.ir.types import integer

from .contracts import LanguageError, dtype as check_dtype, flag, integral, require
from .emitter import Emitter, Value, kind_of, promote
from .index import Index, Indices, is_static
from .pointer import Pointer
from .signature import literal


_FOLD = {
    "add": operator.add, "sub": operator.sub, "mul": operator.mul,
    "div": operator.truediv, "floor_div": operator.floordiv, "mod": operator.mod,
    "left_shift": operator.lshift, "right_shift": operator.rshift,
    "and": operator.and_, "or": operator.or_, "xor": operator.xor,
    "eq": operator.eq, "ne": operator.ne, "lt": operator.lt, "le": operator.le,
    "gt": operator.gt, "ge": operator.ge, "minimum": min, "maximum": max,
}
_LOGICAL = frozenset({"and", "or", "xor"})
_INTEGER = frozenset({"floor_div", "mod", "left_shift", "right_shift"})
_CONSTANTS = (bool, int, float, str, DType, type(None))


def _fold(op, a, b):
    if op in ("eq", "ne") and (type(a) not in (int, float) or type(b) not in (int, float)):
        same = type(a) is type(b) and a == b
        return same if op == "eq" else not same
    if type(a) is bool or type(b) is bool:
        require(type(a) is type(b) and op in _LOGICAL, "expected a boolean comparison or connective")
    else:
        require(type(a) in (int, float) and type(b) in (int, float),
                f"{op} requires numeric compile-time operands")
    if op in _LOGICAL or op in _INTEGER:
        require(type(a) is type(b) and type(a) in (bool, int), f"{op} expects integers")
        if op in ("left_shift", "right_shift"):
            integer(b, "shift width", 0, 31)
    if op == "pow":
        exponent = integer(b, "power exponent", -31, 31)
        return literal(a ** exponent)
    require(op in _FOLD, f"invalid binary operation {op}")
    return literal(_FOLD[op](a, b))


class Operators:
    def __init__(self, emit: Emitter, indices: Indices):
        self.emit = emit
        self.indices = indices

    def binary(self, op: str, left, right):
        if op in ("is", "is_not"):
            require(left is None or right is None, "identity tests require None")
            return (left is right) == (op == "is")
        if type(left) is Pointer:
            if type(right) is Pointer:
                require(op == "sub", "pointers can only be subtracted")
                return left.difference(right, self.indices)
            require(op in ("add", "sub"), "a pointer must be offset by an integer")
            return left.add(right, self.indices, subtract=op == "sub")
        if type(right) is Pointer:
            require(op == "add", "a pointer can only be added to an integer")
            return right.add(left, self.indices)
        if type(left) in _CONSTANTS and type(right) in _CONSTANTS:
            return _fold(op, left, right)
        if type(left) is tuple and type(right) is tuple:
            if op == "add":
                require(len(left) + len(right) <= 16, "tuple concatenation is too long")
                return left + right
            require(op in ("eq", "ne"), "unsupported tuple expression")
            a, b = literal(left), literal(right)
            return (a == b) == (op == "eq")
        if op == "pow":
            return self._power(left, right)
        if is_static(left) and is_static(right) and op != "div":
            return self.indices.binary(op, left, right)
        e = self.emit
        if op in _LOGICAL:
            require(kind_of(left) is DType.BOOL and kind_of(right) is DType.BOOL,
                    "runtime logical operators require boolean blocks")
            return e.elementwise("logical_" + op, e.as_value(left), e.as_value(right))
        require(op in BINARY or op in COMPARISONS, f"unsupported runtime operator {op}")
        common = promote(left, right, arithmetic=op in BINARY)
        if op == "div" and common.integral:
            common = DType.FP32
        return e.elementwise(op, e.as_value(left, common), e.as_value(right, common))

    def _power(self, value, exponent):
        count = integer(exponent, "power exponent", -31, 31)
        target = kind_of(value)
        require(target is not DType.BOOL, "boolean powers are unsupported")
        if count == 0:
            return self.emit.distribute(1, value.shape, target)
        if count < 0:
            target = DType.FP32 if target.integral else target
            factor = self.emit.elementwise("reciprocal", self.emit.as_value(value, target))
        else:
            factor = value
        result = None
        remaining = abs(count)
        while remaining:
            if remaining & 1:
                result = factor if result is None else self.binary("mul", result, factor)
            remaining >>= 1
            if remaining:
                factor = self.binary("mul", factor, factor)
        return result

    def unary(self, op: str, value):
        if op == "not":
            return not flag(value, "not operand")
        if type(value) is Index and op in ("invert", "neg", "abs", "pos"):
            return self.indices.unary(op, value)
        if type(value) is bool and op == "invert":
            return not value
        if type(value) in (int, float):
            if op == "invert":
                return ~integral(value, "invert operand")
            if op in ("pos", "neg", "abs"):
                # Explicit +/- infinity is useful as a masked reduction identity.
                if type(value) is float and not math.isfinite(value):
                    return -value if op == "neg" else abs(value) if op == "abs" else value
                return literal({"pos": operator.pos, "neg": operator.neg, "abs": abs}[op](value))
        if op == "invert":
            require(kind_of(value) is DType.BOOL, "runtime inversion requires a boolean block")
            op = "logical_not"
        if op == "pos":
            require(kind_of(value) is not DType.BOOL, "unary plus requires numeric data")
            return value
        e = self.emit
        block = e.as_value(value)
        if block.dtype.integral and op in ("abs", "neg", "square"):
            block = e.cast(block, DType.I32)
        if op in ("exp2", "log2"):
            block = e.cast(block, DType.FP32)
            if op == "exp2":
                return self.unary("exp", self.binary("mul", block, math.log(2.0)))
            return self.binary("mul", self.unary("log", block), math.log2(math.e))
        return e.elementwise(op, block)

    def select(self, condition, x, y):
        if is_static(condition) and is_static(x) and is_static(y):
            if type(condition) is bool and type(x) is type(y) and type(x) in (int, bool):
                return x if condition else y
            return self.indices.choose(condition, x, y)
        return self.emit.select(condition, x, y)

    def cast(self, value, dtype, *, saturate=False):
        target = check_dtype(dtype)
        saturate = flag(saturate, "saturate")
        if not saturate and is_static(value) and kind_of(value) is target:
            return value
        return self.emit.cast(self.emit.as_value(value), target, saturate=saturate)

    def dot(self, left, right, acc=None, *, out_dtype=None):
        e = self.emit
        a, b = e.as_value(left), e.as_value(right)
        require(a.ndim == b.ndim and a.ndim in (2, 3),
                "dot expects two matrices or two batches of matrices")
        require(a.dtype is b.dtype, "dot requires matching operand dtypes")
        if out_dtype is not None:
            out_dtype = check_dtype(out_dtype, "dot result")
            require(out_dtype is a.dtype.accumulator or out_dtype.floating and a.dtype.floating,
                    "invalid dot result type")
        args = [a.name, b.name]
        if acc is not None:
            extra = e.as_value(acc)
            require(extra.dtype is a.dtype.accumulator, "dot accumulator has the wrong dtype")
            args.append(e.align(extra, a.ndim))
        result = e.value(e.operation("matmul", *args))
        return result if out_dtype is None else e.cast(result, out_dtype)

    def dot_sparse(self, values, masks, right, acc=None, *, transpose_b=False,
                   transpose_out=False, out_dtype=None):
        """Two-of-four contraction with a final optional accumulator add in output order."""
        e = self.emit
        a, tags, b = e.as_value(values), e.as_value(masks), e.as_value(right)
        require(a.ndim == b.ndim == tags.ndim and a.ndim in (2, 3),
                "dot_sparse expects matrices or three equal-rank batches")
        require(a.dtype is b.dtype and tags.dtype is DType.U8,
                "dot_sparse expects matching value types and U8 selectors")
        args = [a.name, tags.name, b.name]
        if acc is not None:
            extra = e.as_value(acc)
            require(extra.dtype is a.dtype.accumulator, "dot_sparse accumulator has the wrong dtype")
            args.append(e.align(extra, a.ndim))
        result = e.value(e.operation("dot_sparse", *args, transpose_b=flag(transpose_b, "transpose_b"),
                                     transpose_out=flag(transpose_out, "transpose_out")))
        if out_dtype is None:
            return result
        target = check_dtype(out_dtype, "dot_sparse result")
        require(target is result.dtype or target.floating and a.dtype.floating,
                "invalid dot_sparse result type")
        return e.cast(result, target)

    def clamp(self, value, minimum, maximum):
        if type(minimum) in (int, float) and type(maximum) in (int, float):
            require(minimum <= maximum, "clamp minimum exceeds maximum")
            if type(value) is Value:
                return self.emit.elementwise("clamp", value, minimum=minimum, maximum=maximum)
        return self.binary("minimum", self.binary("maximum", value, minimum), maximum)

    def multiply_add(self, x, y, z):
        """An explicitly non-fused product and sum, rounded after each operation."""
        return self.binary("add", self.binary("mul", x, y), z)
