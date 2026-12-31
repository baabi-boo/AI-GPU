# SPDX-License-Identifier: Apache-2.0
"""Axis-aware packed byte addressing for microscaled tensors and matrix products."""

from __future__ import annotations

from dataclasses import dataclass
import math

from ..ir.types import (
    DType, InvalidIR, MAX_DIM, TensorType, axis_index, broadcast_shape, integer, shape_tuple,
)
from .formats import Format


def _replace(shape: tuple[int, ...], axis: int, extent: int) -> tuple[int, ...]:
    return (*shape[:axis], extent, *shape[axis+1:])


def _bytes(spec: TensorType, name: str):
    if type(spec) is not TensorType or spec.dtype is not DType.U8:
        raise InvalidIR(f"{name} require unsigned byte tensors")


def _length(kind: Format, width: int, length: int | None):
    if length is None:
        count, excess = divmod(width * 8, kind.bits)
        if excess:
            raise InvalidIR("explicit logical length required for a partial byte")
        return integer(count, "inferred length", 1, MAX_DIM)
    return integer(length, "logical length", 1, MAX_DIM)


@dataclass(frozen=True, slots=True)
class Location:
    """First source byte and bit, second optional byte and microscale in physical storage."""

    byte: int
    bit: int
    continuation: int | None
    scale: int


@dataclass(frozen=True, slots=True)
class Blocks:
    """Packing keeps logical axis order. Scales always index outer dimensions, then group."""

    shape: tuple[int, ...]
    format: Format
    axis: int = -1

    def __post_init__(self):
        shape = shape_tuple(self.shape)
        object.__setattr__(self, "shape", shape)
        object.__setattr__(self, "format", Format.parse(self.format))
        object.__setattr__(self, "axis", axis_index(self.axis, len(shape)))
        # The unpacked result must fit the same tensor address space.
        TensorType(shape, DType.FP32)

    @classmethod
    def from_values(cls, values: TensorType, format: Format | str, axis: int = -1,
                    length: int | None = None) -> Blocks:
        _bytes(values, "packed values")
        kind = Format.parse(format)
        axis = axis_index(axis, values.rank)
        extent = _length(kind, values.shape[axis], length)
        result = cls(_replace(values.shape, axis, extent), kind, axis)
        result.check_values(values)
        return result

    @property
    def length(self):
        return self.shape[self.axis]

    @property
    def outer(self):
        return (*self.shape[:self.axis], *self.shape[self.axis+1:])

    @property
    def lines(self):
        return math.prod(self.outer)

    @property
    def groups(self):
        return (self.length + self.format.group - 1) // self.format.group

    @property
    def width(self):
        return (self.length * self.format.bits + 7) // 8

    @property
    def padding(self):
        return 8 * self.width - self.length * self.format.bits

    @property
    def tail_mask(self):
        return 255 >> self.padding

    @property
    def values(self):
        return TensorType(_replace(self.shape, self.axis, self.width), DType.U8)

    @property
    def scales(self):
        return TensorType((*self.outer, self.groups), DType.U8)

    @property
    def nbytes(self):
        return self.lines * (self.width + self.groups)

    def check_source(self, spec: TensorType):
        if type(spec) is not TensorType or spec.shape != self.shape or not spec.dtype.floating:
            raise InvalidIR(f"expected a floating source of shape {self.shape}")

    def check_values(self, spec: TensorType):
        _bytes(spec, "packed values")
        if spec.shape != self.values.shape:
            raise InvalidIR(f"expected packed shape {self.values.shape}, got {spec.shape}")

    def check_scales(self, spec: TensorType):
        _bytes(spec, "microscales")
        if spec.shape != self.scales.shape:
            raise InvalidIR(f"expected scale shape {self.scales.shape}, got {spec.shape}")

    def locate(self, coords: tuple[int, ...], *, values: TensorType | None = None,
               scales: TensorType | None = None) -> Location:
        """Compute independently checked offsets into the two planes, including strided K."""
        values = self.values if values is None else values
        scales = self.scales if scales is None else scales
        self.check_values(values)
        self.check_scales(scales)
        if type(coords) not in (tuple, list) or len(coords) != len(self.shape):
            raise InvalidIR(f"expected {len(self.shape)} indices")
        address = tuple(coords)
        k = integer(address[self.axis], "packed index", 0, self.length - 1)
        ordinal, bit = divmod(k * self.format.bits, 8)
        byte = values.byte_offset(_replace(address, self.axis, ordinal))
        following = None
        if bit + self.format.bits > 8:
            following = values.byte_offset(_replace(address, self.axis, ordinal + 1))
        outer = (*address[:self.axis], *address[self.axis+1:])
        scale = scales.byte_offset((*outer, k // self.format.group))
        return Location(byte, bit, following, scale)

    def describe(self):
        return {
            "shape": self.shape,
            "axis": self.axis,
            "format": self.format.value,
            "groups_per_line": self.groups,
            "tail_padding_bits": self.padding,
            "values_shape": self.values.shape,
            "scales_shape": self.scales.shape,
            "values_bytes": self.values.nbytes,
            "scales_bytes": self.scales.nbytes,
            "bytes": self.nbytes,
        }


@dataclass(frozen=True, slots=True)
class Dot:
    """A batched product with independently packed, optionally transposed operands."""

    lhs: Blocks
    rhs: Blocks

    def __post_init__(self):
        for side in (self.lhs, self.rhs):
            if type(side) is not Blocks or len(side.shape) < 2 or side.axis < len(side.shape)-2:
                raise InvalidIR("a scaled dot must pack one of the two innermost matrix axes")
        if self.lhs.length != self.rhs.length:
            raise InvalidIR("scaled dot contraction lengths differ")
        TensorType((*self.batch, self.rows, self.cols), DType.FP32)

    @classmethod
    def infer(cls, left: TensorType, left_scales: TensorType, right: TensorType,
              right_scales: TensorType, *, lhs_format: Format | str, rhs_format: Format | str,
              length: int | None = None, transpose_a: bool = False, transpose_b: bool = False):
        if type(transpose_a) is not bool or type(transpose_b) is not bool:
            raise InvalidIR("matrix transpose flags must be booleans")
        a = Blocks.from_values(left, lhs_format, -2 if transpose_a else -1, length)
        b = Blocks.from_values(right, rhs_format, -1 if transpose_b else -2, length)
        a.check_scales(left_scales)
        b.check_scales(right_scales)
        return cls(a, b)

    @property
    def batch(self):
        return broadcast_shape(self.lhs.shape[:-2], self.rhs.shape[:-2])

    @property
    def rows(self):
        return self.lhs.outer[-1]

    @property
    def cols(self):
        return self.rhs.outer[-1]

    @property
    def length(self):
        return self.lhs.length

    @property
    def transpose_a(self):
        return self.lhs.axis == len(self.lhs.shape) - 2

    @property
    def transpose_b(self):
        return self.rhs.axis == len(self.rhs.shape) - 1

    @property
    def output(self):
        return TensorType((*self.batch, self.rows, self.cols), DType.FP32)

    def attributes(self) -> dict:
        return {
            "length": self.length,
            "lhs_format": self.lhs.format.value,
            "rhs_format": self.rhs.format.value,
            "transpose_a": self.transpose_a,
            "transpose_b": self.transpose_b,
        }
