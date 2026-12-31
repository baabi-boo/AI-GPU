# SPDX-License-Identifier: Apache-2.0
"""Concrete value types and physical layout for bounded tensor programs."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
import re
from typing import Iterable


MAX_RANK = 8
MAX_DIM = (1 << 31) - 1
MAX_ADDRESS = (1 << 48) - 1


class InvalidIR(ValueError):
    """An inconsistent tensor program or a malformed interchange document."""


def check_name(name: str, role: str = "value") -> str:
    if type(name) is not str or not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9.]{0,126}", name):
        raise InvalidIR(f"invalid {role} name {name!r}")
    return name


def integer(value: int, name: str, minimum: int, maximum: int) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise InvalidIR(f"{name} must be an integer in [{minimum}, {maximum}], got {value!r}")
    return value


def shape_tuple(shape: Iterable[int]) -> tuple[int, ...]:
    if not isinstance(shape, (tuple, list)):
        raise InvalidIR("shape must be a sequence of dimensions")
    if len(shape) > MAX_RANK:
        raise InvalidIR(f"rank exceeds {MAX_RANK}")
    return tuple(integer(extent, f"shape[{i}]", 1, MAX_DIM)
                 for i, extent in enumerate(shape))


def axis_index(axis: int, rank: int) -> int:
    if not rank:
        raise InvalidIR("cannot index an axis of a scalar")
    return integer(axis, "axis", -rank, rank - 1) % rank


def permute(shape: tuple[int, ...], axes: tuple[int, ...]) -> tuple[int, ...]:
    if len(axes) != len(shape):
        raise InvalidIR(f"expected a permutation of {len(shape)} axes, got {axes}")
    order = tuple(axis_index(i, len(shape)) for i in axes)
    if len(set(order)) != len(order):
        raise InvalidIR(f"duplicate axis in permutation {axes}")
    return tuple(shape[i] for i in order)


def broadcast_shape(*shapes: tuple[int, ...]) -> tuple[int, ...]:
    rank = max(map(len, shapes), default=0)
    result = [1] * rank
    for shape in shapes:
        for index, size in enumerate(shape, start=rank - len(shape)):
            if size == 1:
                continue
            if result[index] not in (1, size):
                raise InvalidIR(f"incompatible broadcast dimensions in {shapes}")
            result[index] = size
    return tuple(result)


class DType(str, Enum):
    BOOL = "bool"
    I8 = "i8"
    U8 = "u8"
    I32 = "i32"
    FP16 = "fp16"
    BF16 = "bf16"
    FP32 = "fp32"

    @property
    def bits(self) -> int:
        if self in (DType.BOOL, DType.I8, DType.U8):
            return 8
        if self in (DType.FP16, DType.BF16):
            return 16
        return 32

    @property
    def bytes(self) -> int:
        return self.bits // 8

    @property
    def floating(self) -> bool:
        return self in (DType.FP16, DType.BF16, DType.FP32)

    @property
    def integral(self) -> bool:
        return self in (DType.I8, DType.U8, DType.I32)

    @property
    def bounds(self) -> tuple[int, int]:
        if self == DType.U8:
            return 0, 255
        if self in (DType.I8, DType.I32):
            high = 1 << (self.bits - 1)
            return -high, high - 1
        raise InvalidIR(f"{self.value} has no integer bounds")

    @property
    def accumulator(self) -> DType:
        if self.floating:
            return DType.FP32
        if self.integral:
            return DType.I32
        raise InvalidIR("boolean values cannot be accumulated")


class Layout(str, Enum):
    ROW = "row"
    COLUMN = "column"


@dataclass(frozen=True, slots=True)
class TensorType:
    shape: tuple[int, ...]
    dtype: DType
    layout: Layout = Layout.ROW

    def __post_init__(self):
        object.__setattr__(self, "shape", shape_tuple(self.shape))
        try:
            object.__setattr__(self, "dtype", DType(self.dtype))
            object.__setattr__(self, "layout", Layout(self.layout))
        except (TypeError, ValueError) as exc:
            raise InvalidIR(str(exc)) from exc
        if self.rank < 2 and self.layout != Layout.ROW:
            raise InvalidIR("column layout requires at least two axes")
        if self.nbytes > MAX_ADDRESS:
            raise InvalidIR(f"tensor exceeds the 48-bit address space: {self.nbytes} bytes")

    @property
    def rank(self) -> int:
        return len(self.shape)

    @property
    def numel(self) -> int:
        return math.prod(self.shape)

    @property
    def nbytes(self) -> int:
        return self.numel * self.dtype.bytes

    @property
    def storage_order(self) -> tuple[int, ...]:
        order = list(range(self.rank))
        if self.layout == Layout.COLUMN:
            order[-2], order[-1] = order[-1], order[-2]
        return tuple(order)

    @property
    def physical_shape(self) -> tuple[int, ...]:
        return tuple(self.shape[i] for i in self.storage_order)

    @property
    def strides(self) -> tuple[int, ...]:
        """Physical strides in elements, indexed by logical dimension."""
        result = [0] * self.rank
        stride = 1
        for i in reversed(self.storage_order):
            result[i] = stride
            stride *= self.shape[i]
        return tuple(result)

    def broadcast_strides(self, target: tuple[int, ...]) -> tuple[int, ...]:
        target = shape_tuple(target)
        if broadcast_shape(self.shape, target) != target:
            raise InvalidIR(f"cannot broadcast {self.shape} to {target}")
        return (0,) * (len(target) - self.rank) + tuple(
            0 if d == 1 else stride for d, stride in zip(self.shape, self.strides)
        )

    def byte_offset(self, indices: tuple[int, ...]) -> int:
        if len(indices) != self.rank:
            raise InvalidIR(f"expected {self.rank} indices, got {len(indices)}")
        offset = 0
        for i, (index, dim, stride) in enumerate(zip(indices, self.shape, self.strides)):
            offset += integer(index, f"index[{i}]", 0, dim - 1) * stride
        return offset * self.dtype.bytes

    def cast(self, dtype: DType | str) -> TensorType:
        return TensorType(self.shape, dtype, self.layout)

    def relayout(self, layout: Layout | str) -> TensorType:
        return TensorType(self.shape, self.dtype, layout)

    def __str__(self) -> str:
        dims = "x".join(str(i) for i in self.shape)
        return f"{self.dtype.value}[{dims}]/{self.layout.value}"
