# SPDX-License-Identifier: Apache-2.0
"""Concrete block issues with source argument provenance and physical replay."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib

import numpy as np

from aigpu_cc.ir import Tensor, TensorType
from aigpu_cc.ir.dxa import BlockLoad, Descriptor, Register
from aigpu_cc.ir.types import MAX_ADDRESS, check_name, integer

from .contracts import require


@dataclass(frozen=True, slots=True)
class Transfer:
    """A relocatable descriptor and its per-program issue coordinates.

    Global storage belongs to the named argument. Offsets and coordinates
    remain independent of device virtual addresses until a caller binds it.
    """

    name: str
    spec: TensorType
    base_offset: int
    descriptor: Descriptor
    order: tuple[int, ...]
    origins: bytes

    def __post_init__(self):
        check_name(self.name, "block pointer base")
        require(type(self.spec) is TensorType and type(self.descriptor) is Descriptor,
                "expected a checked block argument and descriptor")
        desc = self.descriptor
        self.load.validate(self.spec)
        require(type(self.origins) is bytes and len(self.origins) > 0
                and len(self.origins) % (desc.rank * 4) == 0, "invalid block issue coordinates")
        require(np.frombuffer(self.origins, dtype="<i4").min() >= 0,
                "block transfer origin outside nonnegative INT32 range")

    @property
    def load(self) -> BlockLoad:
        return BlockLoad(self.descriptor, self.order, self.base_offset)

    @property
    def programs(self) -> int:
        return len(self.origins) // (4 * self.descriptor.rank)

    @property
    def shape(self) -> tuple[int, ...]:
        return self.load.shape

    def origin(self, program: int) -> tuple[int, ...]:
        integer(program, "block program id", 0, self.programs - 1)
        rank = self.descriptor.rank
        vector = np.frombuffer(self.origins, dtype="<u4", count=rank, offset=program * rank * 4)
        return tuple(map(int, vector))

    def bind(self, base: int, slot: int) -> tuple[Register, ...]:
        integer(base, "argument base", 0, MAX_ADDRESS + 1 - self.spec.nbytes)
        return self.descriptor.encode(base + self.base_offset, slot)

    def replay(self, program: int, tensor: Tensor) -> Tensor:
        """Read one tile through descriptor addressing and restore logical block axes."""
        require(type(tensor) is Tensor and tensor.type == self.spec, "DXA replay argument mismatch")
        desc = self.descriptor
        tile = bytearray(desc.tile_bytes)
        for i, displacement in enumerate(desc.offsets(self.origin(program))):
            if displacement is None:
                continue
            begin = self.base_offset + displacement
            where = i * desc.width
            tile[where:where + desc.width] = tensor.data[begin:begin + desc.width]
        array = np.frombuffer(tile, dtype=f"<u{desc.width}").reshape(desc.tile[::-1])
        permutation = tuple(self.order[::-1].index(i) for i in range(desc.rank))
        logical = array.transpose(permutation).tobytes()
        return Tensor(TensorType(self.shape, self.spec.dtype), logical)

    def describe(self) -> dict:
        return {
            "argument": self.name,
            "base_offset": self.base_offset,
            "descriptor": self.descriptor.describe(),
            "order": self.order,
            "programs": self.programs,
            "origins_sha256": hashlib.sha256(self.origins).hexdigest(),
        }
