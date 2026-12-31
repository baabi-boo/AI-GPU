# SPDX-License-Identifier: Apache-2.0
"""A portable row-wise two-of-four layout independent of the consuming warp."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import math

from ..ir import DType, InvalidIR, Layout, TensorType
from ..ir.types import MAX_DIM, integer
from ..rv64x.matrix import MatrixType


PATTERNS = (3, 5, 9, 6, 10, 12)


def alternatives(width: int) -> tuple[int, ...]:
    """A single-element tail uses the low pair, with no second stored value."""
    integer(width, "sparse group width", 1, 4)
    if width <= 2:
        return (3,)
    return PATTERNS if width == 4 else (3, 5, 6)


def positions(mask: int, width: int = 4):
    integer(mask, "sparse mask", 0, 255)
    integer(width, "sparse group width", 1, 4)
    return _positions(mask, width)


@lru_cache(maxsize=32)
def _positions(mask, width):
    if mask not in alternatives(width):
        raise InvalidIR(f"illegal 2:4 mask {mask:#04x} for width {width}")
    return tuple(i for i in range(width) if mask & (1 << i))


def compressed_length(length: int):
    groups, tail = divmod(integer(length, "logical K", 1, MAX_DIM), 4)
    return 2*groups + min(2, tail)


@dataclass(frozen=True, slots=True)
class Geometry:
    """K is the last logical dimension. Leading axes identify independent rows."""

    source: TensorType

    def __post_init__(self):
        if type(self.source) is not TensorType or self.source.rank < 2:
            raise InvalidIR("expected a matrix or batch of matrices for 2:4 packing")
        MatrixType.from_dtype(self.source.dtype)

    @classmethod
    def checked(cls, values: TensorType, masks: TensorType, length: int):
        if type(values) is not TensorType or type(masks) is not TensorType:
            raise InvalidIR("expected sparse value and mask types")
        shape = (*values.shape[:-1], length)
        geometry = cls(TensorType(shape, values.dtype, values.layout))
        if values != geometry.values:
            raise InvalidIR(f"compressed values must have shape {geometry.values.shape}")
        if masks != geometry.masks.relayout(masks.layout):
            raise InvalidIR(f"sparse masks must be u8 with shape {geometry.masks.shape}")
        return geometry

    @property
    def length(self):
        return self.source.shape[-1]

    @property
    def prefix(self):
        return self.source.shape[:-1]

    @property
    def rows(self):
        return math.prod(self.prefix)

    @property
    def groups(self):
        return (self.length+3)//4

    @property
    def final(self):
        return self.length-4*(self.groups-1)

    @property
    def width(self):
        return compressed_length(self.length)

    @property
    def values(self):
        return TensorType((*self.prefix, self.width), self.source.dtype, self.source.layout)

    @property
    def masks(self):
        return TensorType((*self.prefix, self.groups), DType.U8, Layout.ROW)

    @property
    def nbytes(self):
        return self.values.nbytes + self.masks.nbytes

    def group(self, index: int):
        start = 4*integer(index, "sparse group", 0, self.groups-1)
        return range(start, min(start+4, self.length))

    def selected(self, group: int, mask: int):
        current = self.group(group)
        return tuple(current.start+i for i in positions(mask, len(current)))

    def compressed_index(self, k: int, mask: int):
        group, local = divmod(integer(k, "sparse position", 0, self.length-1), 4)
        selected = positions(mask, len(self.group(group)))
        return group*2+selected.index(local) if local in selected else None

    def dense_index(self, stored: int, mask: int):
        group, rank = divmod(integer(stored, "packed position", 0, self.width-1), 2)
        return self.selected(group, mask)[rank]

    def describe(self):
        return {
            "logical_type": str(self.source), "groups_per_row": self.groups,
            "stored_per_row": self.width, "tail": self.final, "rows": self.rows,
            "logical_bytes": self.source.nbytes, "mask_bytes": self.masks.nbytes,
            "value_bytes": self.values.nbytes, "bytes_saved": self.source.nbytes-self.nbytes,
        }
