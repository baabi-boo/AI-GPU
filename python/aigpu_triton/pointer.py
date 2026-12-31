# SPDX-License-Identifier: Apache-2.0
"""Pointer expressions and one- through five-dimensional static block addressing."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

import numpy as np

from aigpu_cc.ir import InvalidIR, TensorType
from aigpu_cc.ir.types import check_name, shape_tuple

from .contracts import LanguageError, axes, integral, require
from .dxa import Descriptor, Transfer
from .index import Index, Indices


@dataclass(frozen=True, slots=True)
class Pointer:
    name: str
    spec: TensorType
    offset: Index

    def __post_init__(self):
        check_name(self.name, "pointer base")
        require(type(self.spec) is TensorType and type(self.offset) is Index and not self.offset.boolean,
                "a pointer requires an argument type and integer offsets")

    @property
    def shape(self) -> tuple[int, ...]:
        return self.offset.shape

    def add(self, offsets, idx: Indices, *, subtract: bool = False) -> Pointer:
        operation = "sub" if subtract else "add"
        return replace(self, offset=idx.binary(operation, self.offset, offsets))

    def difference(self, other: Pointer, idx: Indices) -> Index:
        require(self.name == other.name, "cannot subtract pointers to different arguments")
        return idx.binary("sub", self.offset, other.offset)

    def slice(self, index, idx: Indices) -> Pointer:
        return replace(self, offset=self.offset.slice(index, idx.budget))


def _tuple(values, rank: int, name: str):
    require(type(values) is tuple and len(values) == rank, f"{name} must have rank {rank}")
    return values


@dataclass(frozen=True, slots=True)
class BlockPointer:
    """Logical bounds and element strides, with a program-varying block origin."""

    base: Pointer
    shape: tuple[int, ...]
    strides: tuple[int, ...]
    offsets: tuple[Index, ...]
    block_shape: tuple[int, ...]
    order: tuple[int, ...]

    @property
    def rank(self) -> int:
        return len(self.shape)

    @classmethod
    def make(cls, idx: Indices, base, shape, strides, offsets, block_shape, order) -> BlockPointer:
        require(type(base) is Pointer and base.shape == (), "block base must be a scalar pointer")
        dims = shape_tuple(shape)
        rank = len(dims)
        require(1 <= rank <= 5, "block rank must be between one and five")
        tile = shape_tuple(_tuple(block_shape, rank, "block shape"))
        idx.budget.block(tile)
        pitches = tuple(integral(v, "block stride") for v in _tuple(strides, rank, "strides"))
        origin = tuple(idx.cast(v, boolean=False) for v in _tuple(offsets, rank, "origin"))
        require(all(item.shape == () for item in origin), "block offsets must be scalar per program")
        permutation = axes(_tuple(order, rank, "order"), rank, "block order", ordered=True)
        return cls(base, dims, pitches, origin, tile, permutation)

    def advance(self, idx: Indices, offsets) -> BlockPointer:
        moved = []
        for old, change in zip(self.offsets, _tuple(offsets, self.rank, "advance")):
            value = idx.binary("add", old, change)
            require(value.shape == (), "block advance must be scalar per program")
            moved.append(value)
        return replace(self, offsets=tuple(moved))

    def materialize(self, idx: Indices, boundary_check: tuple[int, ...]) -> tuple[Pointer, Index]:
        protected = axes(boundary_check, self.rank, "boundary check")
        address = self.base
        mask = idx.cast(True)
        for axis, (extent, pitch, origin, width) in enumerate(zip(
                self.shape, self.strides, self.offsets, self.block_shape, strict=True)):
            singleton = (1,) * axis + (width,) + (1,) * (self.rank - axis - 1)
            inner = idx.arange(0, width).reshape(singleton, idx.budget)
            coordinate = idx.binary("add", origin, inner)
            active = idx.binary("and", idx.binary("ge", coordinate, 0),
                                idx.binary("lt", coordinate, extent))
            if axis in protected:
                mask = idx.binary("and", mask, active)
                coordinate = idx.choose(active, coordinate, 0)
            elif not active.data.all():
                bad = np.unravel_index(int(np.argmin(active.data)), active.data.shape)
                raise LanguageError(f"block exceeds unchecked axis {axis} in program {int(bad[0])}")
            address = address.add(idx.binary("mul", coordinate, pitch), idx)
        require(address.shape == self.block_shape, "invalid materialized block shape")
        return address, idx.expand(mask, self.block_shape)

    def transfer(self) -> tuple[Transfer | None, str | None]:
        """Build relocation metadata for a zero-filled global-to-local copy when representable."""
        width = self.base.spec.dtype.bytes
        if self.strides[self.order[0]] != 1:
            return None, "innermost DXA axis is not contiguous"
        if any(pitch <= 0 for pitch in self.strides):
            return None, "nonpositive DXA stride"
        displacement = self.base.offset.data
        if displacement.min() != displacement.max():
            return None, "program-varying block base"
        if any(origin.data.min() < 0 for origin in self.offsets):
            return None, "negative block origin"
        if math.prod(self.block_shape) * width > 16 << 10:
            return None, "block exceeds tile local memory"
        try:
            desc = Descriptor(
                tuple(self.shape[i] for i in self.order),
                tuple(self.strides[i] * width for i in self.order[1:]),
                tuple(self.block_shape[i] for i in self.order),
                width,
            )
            origins = np.stack([self.offsets[i].data for i in self.order], axis=1)
            result = Transfer(self.base.name, self.base.spec, int(displacement[0]) * width,
                              desc, self.order, origins.astype("<u4").tobytes())
        except InvalidIR as exc:
            return None, str(exc)
        return result, None
