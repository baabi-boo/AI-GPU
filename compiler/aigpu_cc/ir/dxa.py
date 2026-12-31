# SPDX-License-Identifier: Apache-2.0
"""Dense DXA block descriptors, using the RV64 B2 public program_Nd host ABI."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Iterator

from .attributes import AttrReader, Attributes
from .types import InvalidIR, MAX_ADDRESS, TensorType, integer


def require(condition, reason):
    if not condition:
        raise InvalidIR(reason)


DCR_BASE = 0x100
DCR_STRIDE = 24
DCR_COUNT = 16
_U32 = (1 << 32) - 1
_LOCAL = 16 << 10


@dataclass(frozen=True, slots=True)
class Register:
    address: int
    value: int

    def __post_init__(self):
        integer(self.address, "descriptor register", DCR_BASE, DCR_BASE + DCR_COUNT * DCR_STRIDE - 1)
        integer(self.value, "descriptor word", 0, _U32)


@dataclass(frozen=True, slots=True)
class Descriptor:
    """Dimensions in DXA order, with contiguous elements on dimension zero."""

    sizes: tuple[int, ...]
    byte_strides: tuple[int, ...]
    tile: tuple[int, ...]
    width: int

    def __post_init__(self):
        require(type(self.sizes) is tuple and 1 <= len(self.sizes) <= 5, "DXA supports ranks 1 to 5")
        require(type(self.tile) is tuple and len(self.tile) == self.rank,
                "DXA tile rank differs from source rank")
        require(type(self.byte_strides) is tuple and len(self.byte_strides) == self.rank - 1,
                "DXA requires one byte stride per noncontiguous dimension")
        require(type(self.width) is int and self.width in (1, 2, 4, 8),
                "DXA element width must be a power of two up to eight")
        for size in self.sizes:
            integer(size, "DXA dimension size", 1, _U32)
        for extent in self.tile:
            integer(extent, "DXA block dimension", 1, 65535)
        for stride in self.byte_strides:
            require(integer(stride, "DXA byte stride", 1, _U32) % self.width == 0,
                    "DXA stride does not preserve element alignment")
        require(self.storage_bytes <= 1 << 48, "DXA storage extent exceeds the address space")

    @property
    def rank(self) -> int:
        return len(self.sizes)

    @property
    def strides(self) -> tuple[int, ...]:
        return (self.width, *self.byte_strides)

    @property
    def tile_bytes(self) -> int:
        return math.prod(self.tile) * self.width

    @property
    def storage_bytes(self) -> int:
        return self.width + sum((n - 1) * stride for n, stride in zip(self.sizes, self.strides))

    @property
    def meta(self) -> int:
        # dxa_meta.h packs the rank in bits 0..2 and log2(element bytes)
        # in bits 3..4. All remaining layout and swizzle selectors are zero.
        return self.rank | ((self.width.bit_length() - 1) << 3)

    def encode(self, base: int, slot: int) -> tuple[Register, ...]:
        integer(slot, "descriptor slot", 0, DCR_COUNT - 1)
        integer(base, "DXA base address", 0, MAX_ADDRESS - self.storage_bytes + 1)
        require(base % self.width == 0, "DXA base address is misaligned")
        dcr = DCR_BASE + slot * DCR_STRIDE
        values = [(0, base & _U32), (1, base >> 32)]
        values.extend((2 + i, dim) for i, dim in enumerate(self.sizes))
        values.extend((7 + i, step) for i, step in enumerate(self.byte_strides))
        values.append((11, self.meta))
        values.extend((12 + i, 1) for i in range(self.rank))
        for pair in range(0, self.rank, 2):
            high = self.tile[pair + 1] if pair + 1 < self.rank else 0
            values.append((17 + pair // 2, self.tile[pair] | high << 16))
        values.append((20, 0))
        return tuple(Register(dcr + index, word) for index, word in values)

    @classmethod
    def decode(cls, writes: tuple[Register, ...]) -> tuple[Descriptor, int, int]:
        require(type(writes) is tuple and 7 <= len(writes) <= 21
                and all(type(w) is Register for w in writes), "invalid DXA register sequence")
        slot = (writes[0].address - DCR_BASE) // DCR_STRIDE
        offset = DCR_BASE + slot * DCR_STRIDE
        fields = {w.address - offset: w.value for w in writes}
        require(len(fields) == len(writes), "repeated DXA register")
        require(11 in fields, "missing DXA metadata")
        meta = fields[11]
        rank = integer(meta & 7, "DXA register rank", 1, 5)
        width = 1 << ((meta >> 3) & 3)
        require(meta >> 5 == 0, "expected unswizzled row-major DXA layout")
        try:
            base = fields[0] | (fields[1] << 32)
            sizes = tuple(fields[i + 2] for i in range(rank))
            strides = tuple(fields[i + 7] for i in range(rank - 1))
            tile = tuple((fields[17 + i // 2] >> (16 * (i % 2))) & 65535 for i in range(rank))
        except KeyError as exc:
            raise InvalidIR(f"missing DXA register offset {exc.args[0]}") from exc
        descriptor = cls(sizes, strides, tile, width)
        require(descriptor.encode(base, slot) == writes, "DXA register sequence differs from canonical ABI")
        return descriptor, base, slot

    def coordinates(self, ordinal: int) -> tuple[int, ...]:
        """Coordinates within one densely written local tile."""
        rest = integer(ordinal, "local element", 0, self.tile_bytes // self.width - 1)
        result = []
        for extent in self.tile:
            rest, coordinate = divmod(rest, extent)
            result.append(coordinate)
        return tuple(result)

    def offsets(self, origin: tuple[int, ...], *, limit: int = _LOCAL) -> Iterator[int | None]:
        """Source byte address of each output element in local memory order, or zero-fill."""
        integer(limit, "tile inspection limit", 1, 1 << 24)
        require(self.tile_bytes <= limit, "tile inspection exceeds byte limit")
        require(type(origin) is tuple and len(origin) == self.rank, "DXA origin has the wrong rank")
        for value, extent in zip(origin, self.tile):
            integer(value, "DXA coordinate", 0, _U32 - extent + 1)
        return self._offsets(origin)

    def _offsets(self, origin: tuple[int, ...]) -> Iterator[int | None]:
        for index in range(self.tile_bytes // self.width):
            point = tuple(a + b for a, b in zip(origin, self.coordinates(index)))
            if any(i >= extent for i, extent in zip(point, self.sizes)):
                yield None
            else:
                yield sum(i * stride for i, stride in zip(point, self.strides))

    def describe(self) -> dict:
        return {**asdict(self), "tile_bytes": self.tile_bytes,
                "storage_bytes": self.storage_bytes, "meta": self.meta}


@dataclass(frozen=True, slots=True)
class BlockLoad:
    """DXA block in a physical buffer, returning a dense logical tensor per program.

    Order lists logical dimensions from fastest to slowest in local memory.
    Coordinates, sizes, steps and block extents are supplied in DXA order.
    Steps count *elements* while base_offset counts bytes from the argument.
    """

    descriptor: Descriptor
    order: tuple[int, ...]
    base_offset: int

    def __post_init__(self):
        require(type(self.descriptor) is Descriptor, "expected a checked DXA descriptor")
        d = self.descriptor
        require(type(self.order) is tuple and all(type(axis) is int for axis in self.order)
                and sorted(self.order) == list(range(d.rank)), "invalid block transfer order")
        require(d.tile_bytes <= _LOCAL, "DXA block does not fit the B2 tile local memory")
        integer(self.base_offset, "block base displacement", 0, MAX_ADDRESS)
        require(self.base_offset % d.width == 0, "misaligned block base displacement")

    @classmethod
    def parse(cls, source: TensorType, attrs: AttrReader | Attributes) -> BlockLoad:
        reader = attrs if type(attrs) is AttrReader else AttrReader(attrs)
        sizes = reader.dims("sizes", minimum=1)
        rank = len(sizes)
        steps = reader.dims("steps", size=rank - 1, minimum=1)
        tile = reader.dims("tile", size=rank, minimum=1, maximum=65535)
        order = reader.dims("order", size=rank, minimum=0, maximum=rank - 1)
        base = reader.int("base_offset", 0, source.nbytes, default=0)
        width = source.dtype.bytes
        strides = tuple(step * width for step in steps)
        load = cls(Descriptor(sizes, strides, tile, width), order, base)
        load.validate(source)
        if type(attrs) is not AttrReader:
            reader.finish()
        return load

    def validate(self, source: TensorType):
        d = self.descriptor
        require(d.width == source.dtype.bytes, "block transfer element width mismatch")
        require(self.base_offset + d.storage_bytes <= source.nbytes,
                "block transfer exceeds the bound argument")

    @property
    def shape(self) -> tuple[int, ...]:
        d = self.descriptor
        return tuple(d.tile[self.order.index(i)] for i in range(d.rank))

    @property
    def local_steps(self) -> tuple[int, ...]:
        """Logical-axis increments in the contiguous local tile, in elements."""
        d = self.descriptor
        steps = [1] * d.rank
        stride = 1
        for axis, count in zip(self.order, d.tile):
            steps[axis] = stride
            stride *= count
        return tuple(steps)

    def attributes(self) -> dict:
        d = self.descriptor
        return {
            "sizes": d.sizes,
            "steps": tuple(stride // d.width for stride in d.byte_strides),
            "tile": d.tile,
            "order": self.order,
            "base_offset": self.base_offset,
        }
