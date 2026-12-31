# SPDX-License-Identifier: Apache-2.0
"""Static SPMD address arithmetic with an implicit leading program dimension."""

from __future__ import annotations

from dataclasses import dataclass
import math
import operator

import numpy as np

from aigpu_cc.ir import DType
from aigpu_cc.ir.types import broadcast_shape, integer

from .contracts import Budget, LanguageError, integral, require


_BINARY = {
    "add": operator.add, "sub": operator.sub, "mul": operator.mul,
    "floor_div": operator.floordiv, "mod": operator.mod,
    "and": operator.and_, "or": operator.or_, "xor": operator.xor,
    "left_shift": operator.lshift, "right_shift": operator.rshift,
    "eq": operator.eq, "ne": operator.ne, "lt": operator.lt, "le": operator.le,
    "gt": operator.gt, "ge": operator.ge, "minimum": np.minimum, "maximum": np.maximum,
}
_LOGIC = frozenset({"and", "or", "xor", "eq", "ne"})
_I32 = DType.I32.bounds


def is_static(value) -> bool:
    return type(value) in (int, bool, Index)


def shape_of(value) -> tuple[int, ...]:
    return value.shape if type(value) is Index else ()


def is_boolean(value) -> bool:
    return type(value) is bool or type(value) is Index and value.boolean


def selectors(shape: tuple[int, ...], index) -> tuple[slice | int | None, ...]:
    """Normalize block subscripts without exposing the implicit program axis."""
    items = index if type(index) is tuple else (index,)
    result = []
    axis = 0
    for item in items:
        if item is None:
            result.append(None)
            continue
        require(axis < len(shape), f"too many indices for a block of shape {shape}")
        size = shape[axis]
        if type(item) is int:
            result.append(integer(item, "block subscript", -size, size - 1) % size)
        elif type(item) is slice:
            for field in (item.start, item.stop, item.step):
                if field is not None:
                    integral(field, "slice bound")
            require(item.step is None or item.step > 0, "a block slice needs a positive stride")
            normalized = item.indices(size)
            require(len(range(*normalized)) > 0, "a block slice cannot be empty")
            result.append(slice(*normalized))
        else:
            raise LanguageError("block indices must be integers, None or positive-stride slices")
        axis += 1
    return tuple(result + [slice(0, size, 1) for size in shape[axis:]])


def subshape(items: tuple) -> tuple[int, ...]:
    result = []
    for item in items:
        if item is None:
            result.append(1)
        elif type(item) is slice:
            result.append(len(range(item.start, item.stop, item.step)))
    return tuple(result)


@dataclass(frozen=True, slots=True, eq=False)
class Index:
    """Per-program masked integer array, widened during arithmetic and checked at every step."""

    data: np.ndarray

    def __post_init__(self):
        require(type(self.data) is np.ndarray and self.data.ndim >= 1 and self.data.size > 0,
                "an index needs a nonempty program dimension")
        if self.data.dtype == np.bool_:
            checked = self.data
        else:
            require(self.data.dtype.kind == "i", "expected signed index data")
            require(self.data.min() >= _I32[0] and self.data.max() <= _I32[1],
                    "index arithmetic overflows signed INT32")
            checked = self.data.astype(np.int64, copy=False)
        checked.setflags(write=False)
        object.__setattr__(self, "data", checked)

    @property
    def shape(self) -> tuple[int, ...]:
        return self.data.shape[1:]

    @property
    def programs(self) -> int:
        return self.data.shape[0]

    @property
    def boolean(self) -> bool:
        return self.data.dtype == np.bool_

    @property
    def dtype(self) -> DType:
        return DType.BOOL if self.boolean else DType.I32

    def align(self, shape: tuple[int, ...]) -> np.ndarray:
        require(broadcast_shape(self.shape, shape) == shape,
                f"cannot broadcast index {self.shape} to {shape}")
        padding = (1,) * (len(shape) - len(self.shape))
        value = self.data.reshape((self.programs, *padding, *self.shape))
        return np.broadcast_to(value, (self.programs, *shape))

    def slice(self, index, budget: Budget) -> Index:
        normalized = selectors(self.shape, index)
        budget.index(subshape(normalized))
        return Index(self.data[(slice(None), *normalized)])

    def reshape(self, shape: tuple[int, ...], budget: Budget) -> Index:
        full = budget.index(shape)
        require(math.prod(shape) == math.prod(self.shape), "index reshape changes the block size")
        return Index(self.data.reshape(full))

    def transpose(self, order: tuple[int, ...], budget: Budget) -> Index:
        require(sorted(order) == list(range(len(self.shape))), "invalid block permutation")
        budget.index(tuple(self.shape[i] for i in order))
        return Index(self.data.transpose((0, *(axis + 1 for axis in order))))


class Indices:
    def __init__(self, budget: Budget):
        self.budget = budget
        self.grid = budget.grid
        self._ids = {}

    def program(self, axis: int) -> Index:
        count = self.grid.count(axis)
        if axis not in self._ids:
            self.budget.index(())
            linear = np.arange(self.grid.size, dtype=np.int64)
            self._ids[axis] = Index(linear // self.grid.pitch(axis) % count)
        return self._ids[axis]

    def arange(self, start: int, end: int, step: int = 1) -> Index:
        start = integral(start, "range start")
        end = integral(end, "range end")
        step = integral(step, "range stride")
        require(step != 0, "range stride cannot be zero")
        size = len(range(start, end, step))
        require(size > 0, "a block range cannot be empty")
        full = self.budget.index((size,))
        row = np.arange(start, end, step, dtype=np.int64)
        return Index(np.broadcast_to(row, full))

    def cast(self, value, *, boolean: bool | None = None) -> Index:
        if type(value) is Index:
            require(value.programs == self.grid.size, "index belongs to another launch grid")
            result = value
        elif type(value) in (int, bool):
            if type(value) is int:
                integral(value)
            full = self.budget.index(())
            result = Index(np.broadcast_to(np.asarray(value), full))
        else:
            raise LanguageError("address or mask must be statically known for each program")
        if boolean is not None:
            name = "boolean mask" if boolean else "integer index"
            require(result.boolean == boolean, f"expected a {name}")
        return result

    def expand(self, value, shape: tuple[int, ...], *, boolean: bool | None = None) -> Index:
        item = self.cast(value, boolean=boolean)
        if item.shape == shape:
            return item
        self.budget.index(shape)
        return Index(item.align(shape))

    def binary(self, op: str, left, right) -> Index:
        a, b = self.cast(left), self.cast(right)
        require(op in _BINARY, f"unsupported index operation {op}")
        require(a.boolean == b.boolean, "cannot mix boolean and numeric index arithmetic")
        if a.boolean:
            require(op in _LOGIC, f"{op} does not accept boolean indices")
        shape = broadcast_shape(a.shape, b.shape)
        self.budget.index(shape)
        x, y = a.align(shape), b.align(shape)
        if op in ("floor_div", "mod"):
            require(np.all(y != 0), "division by zero in a static index")
        elif op in ("left_shift", "right_shift"):
            require(y.min() >= 0 and y.max() <= 31, "index shift must be between 0 and 31")
        # Every numeric input is in signed INT32. The largest intermediate
        # (a product or a shift by 31) still fits signed INT64.
        return Index(_BINARY[op](x, y))

    def unary(self, op: str, value: Index) -> Index:
        self.budget.index(value.shape)
        if op == "invert":
            return Index(~value.data)
        require(not value.boolean, f"{op} does not accept a boolean mask")
        if op == "neg":
            return Index(-value.data)
        if op == "abs":
            return Index(np.abs(value.data))
        if op == "pos":
            return value
        raise LanguageError(f"invalid index unary {op}")

    def choose(self, mask, left, right) -> Index:
        pred = self.cast(mask, boolean=True)
        a, b = self.cast(left), self.cast(right)
        require(a.boolean == b.boolean, "static select requires identical operand types")
        shape = broadcast_shape(a.shape, b.shape, pred.shape)
        self.budget.index(shape)
        return Index(np.where(pred.align(shape), a.align(shape), b.align(shape)))
