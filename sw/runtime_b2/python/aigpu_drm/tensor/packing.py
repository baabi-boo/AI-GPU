# SPDX-License-Identifier: Apache-2.0
"""Bounded packing of small NumPy arrays into aligned shared storage regions."""

from __future__ import annotations

from dataclasses import dataclass

from .._base import checked, flag, number
from ..config import Domain, ImageLimits, PAGE_BYTES
from .layout import Layout
from .scalar import checked_array
from .schema import Schema, sorted_items


@dataclass(frozen=True, slots=True)
class Packing:
    """Next-fit storage placement in ASCII tensor name order."""

    alignment: int = 64
    slab: int = 16 << 20
    storage: int = ImageLimits().storage_bytes
    domain: Domain = Domain.SYSTEM
    mapped: bool = True
    seal: bool = False

    def __post_init__(self):
        alignment = number(self.alignment, "alignment", PAGE_BYTES, 1)
        if alignment & (alignment - 1):
            raise ValueError("storage alignment must be a power of two")
        object.__setattr__(self, "alignment", alignment)
        object.__setattr__(self, "slab", number(self.slab, "slab", 16 << 20, 1))
        object.__setattr__(self, "storage",
                           number(self.storage, "storage", ImageLimits().storage_bytes, PAGE_BYTES))
        checked(self.domain, Domain)
        flag(self.mapped, "mapped")
        flag(self.seal, "seal")


@dataclass(frozen=True, slots=True)
class Slab:
    """Physical footprint and names in one logical storage object."""

    names: tuple[str, ...]
    bytes: int

    @property
    def storage(self):
        return _align(self.bytes, PAGE_BYTES)


def _align(value, alignment):
    return (value + alignment - 1) & -alignment


@dataclass(frozen=True, slots=True, init=False)
class PackingPlan:
    """Reusable packed layouts. Planning does not allocate storage or read contents."""

    options: Packing
    schema: Schema
    slabs: tuple[Slab, ...]

    def __init__(self, fields, *, options=Packing()):
        checked(options, Packing)
        slices = {}
        slabs = []
        names = []
        end = 0
        for key, layout in sorted_items(fields):
            checked(layout, Layout)
            if layout.nbytes > options.slab:
                raise ValueError(f"tensor {key} exceeds configured slab size")
            start = _align(end, max(options.alignment, layout.scalar.width))
            if start + layout.nbytes > options.slab:
                slabs.append(Slab(tuple(names), end))
                start = 0
                names = []
            slices[key] = Layout(layout.shape, layout.scalar, offset=start)
            names.append(key)
            end = start + layout.nbytes
        slabs.append(Slab(tuple(names), end))
        if sum(slab.storage for slab in slabs) > options.storage:
            raise ValueError("packed objects exceed configured storage limit")
        object.__setattr__(self, "options", options)
        object.__setattr__(self, "schema", Schema(slices))
        object.__setattr__(self, "slabs", tuple(slabs))

    @property
    def storage(self):
        return sum(slab.storage for slab in self.slabs)

    @property
    def padding(self):
        """Unused logical bytes within slabs, excluding page rounding."""
        return sum(slab.bytes for slab in self.slabs) - self.schema.logical_bytes

    @classmethod
    def for_arrays(cls, arrays, *, options=Packing()):
        fields = {}
        for key, value in sorted_items(arrays):
            source = checked_array(value)
            fields[key] = Layout(source.shape, source.dtype)
        return cls(fields, options=options)

    def pack(self, arrays, *, bits=False):
        """Snapshot all input bytes and zero-fill every gap before any driver allocation."""
        raw = flag(bits, "bits")
        sources = dict(sorted_items(arrays))
        if tuple(sources) != self.schema.names:
            raise ValueError("arrays do not match the planned names")
        for name, value in sources.items():
            array = checked_array(value)
            spec = self.schema[name]
            if array.shape != spec.shape:
                raise ValueError(f"shape mismatch for {name}")
            if array.dtype != (spec.scalar.bits if raw else spec.dtype):
                raise TypeError(f"dtype mismatch for {name}")
            sources[name] = array
        result = []
        for slab in self.slabs:
            packed = bytearray(slab.bytes)
            for name in slab.names:
                spec = self.schema[name]
                data = sources[name].tobytes(order="C")
                if len(data) != spec.nbytes:
                    raise RuntimeError("source array size changed while packing")
                packed[spec.offset:spec.offset + len(data)] = data
            result.append(bytes(packed))
        return tuple(result)
