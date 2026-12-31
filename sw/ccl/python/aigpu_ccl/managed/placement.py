# SPDX-License-Identifier: Apache-2.0
"""Named, typed tensor partitions over a fixed private rank group."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import struct
from types import MappingProxyType

import numpy as np

from aigpu_drm.tensor import Layout, Packing, PackingPlan, Scalar, Schema
from aigpu_drm.tensor.schema import sorted_items

from .. import _abi
from .._util import axis_index, instance, integer, sequence
from ..mesh import MeshLayout
from ..shards import ShardMap


@dataclass(frozen=True, slots=True)
class Field:
    """A rectangular shard per rank, with one owner for each logical value.

    A rank-zero scalar occupies the first and only coordinate of a
    length-one transport vector. A zero-volume box has no local tensor.
    """

    scalar: Scalar
    mapping: ShardMap
    single: bool = False

    def __post_init__(self):
        object.__setattr__(self, "scalar", Scalar.parse(self.scalar))
        mapping = instance(self.mapping, ShardMap, "mapping")
        if type(self.single) is not bool:
            raise TypeError("single must be bool")
        if self.single and mapping.shape != (1,):
            raise ValueError("a scalar needs one logical element")
        Layout(self.shape, self.scalar)

    @property
    def size(self):
        return self.mapping.size

    @property
    def shape(self):
        return () if self.single else self.mapping.shape

    @property
    def layout(self):
        return Layout(self.shape, self.scalar)

    def local(self, rank):
        """Dense local shape, independent of a live binding's physical strides."""
        box = self.mapping.local(rank)
        if box.volume == 0:
            return None
        return Layout(() if self.single else box.shape, self.scalar)

    @classmethod
    def owner(cls, shape, dtype, size, root=0):
        layout = Layout(shape, dtype)
        return cls(layout.scalar, ShardMap.root(layout.shape or (1,), size, root), not layout.rank)

    @classmethod
    def split(cls, shape, dtype, axis, lengths):
        return cls(dtype, ShardMap.split(shape, axis, lengths))

    @classmethod
    def balanced(cls, shape, dtype, size, axis=0):
        mesh = MeshLayout(("split",), (size,))
        return cls(dtype, ShardMap.tiled(shape, mesh, (axis,)))

    @classmethod
    def tiled(cls, shape, dtype, mesh, axes, *, partitions=None):
        return cls(dtype, ShardMap.tiled(shape, mesh, axes, partitions=partitions))

    def transpose(self, axes):
        """Change logical order while keeping the owner of every element."""
        if self.single:
            sequence(axes, "scalar permutation", 0, 0)
            return self
        return Field(self.scalar, self.mapping.transpose(axes))

    def permute(self, ranks):
        """Give new rank i the original box of ranks[i]."""
        row = sequence(ranks, "rank permutation", self.size, self.size)
        order = tuple(integer(i, "previous rank", self.size - 1) for i in row)
        if len(set(order)) != self.size:
            raise ValueError("expected a permutation of all ranks")
        boxes = tuple(self.mapping.boxes[i] for i in order)
        return Field(self.scalar, ShardMap(self.mapping.shape, boxes), self.single)

    def _encode(self):
        dtype = self.scalar.value.encode("ascii")
        return bytes((len(self.shape), len(dtype))) + dtype + self.mapping._encode()


@dataclass(frozen=True, slots=True)
class Local:
    """Fields visible at one rank. Empty ranks still join every collective."""

    placement: Placement
    rank: int

    def __post_init__(self):
        size = instance(self.placement, Placement, "placement").size
        object.__setattr__(self, "rank", integer(self.rank, "rank", size - 1))

    @property
    def layouts(self):
        result = {}
        for name, field in self.placement.items():
            layout = field.local(self.rank)
            if layout is not None:
                result[name] = layout
        return result

    @property
    def names(self):
        return tuple(self.layouts)

    @property
    def logical_bytes(self):
        return sum(spec.nbytes for spec in self.layouts.values())

    def box(self, name):
        return self.placement[name].mapping.local(self.rank)

    def packing(self, options=Packing()):
        """Plan fresh dense storage, omitting fields with zero local volume."""
        instance(options, Packing, "output packing")
        fields = self.layouts
        return PackingPlan(fields, options=options) if fields else None

    def check(self, schema):
        """Check only the named logical views. Aliases and signed strides are valid inputs."""
        fields = self.layouts
        if not fields:
            if schema is not None:
                raise ValueError("a rank without fields expects no schema")
            return
        if tuple(fields) != instance(schema, Schema, "local schema").names:
            raise ValueError("local field list differs from placement")
        for name, layout in fields.items():
            spec = schema[name]
            if spec.shape != layout.shape or spec.scalar != layout.scalar:
                raise ValueError(f"local shape or scalar format differs for {name}")

    def extract(self, arrays, *, bits=False):
        """Split global host arrays for this rank, producing independent dense pieces."""
        if type(bits) is not bool:
            raise TypeError("bits must be bool")
        sources = dict(sorted_items(arrays))
        if tuple(sources) != self.placement.names:
            raise ValueError("global array names differ from placement")
        result = {}
        for name, field in self.placement.items():
            value = sources[name]
            if type(value) is not np.ndarray or value.dtype.metadata is not None:
                raise TypeError(f"{name} must be a plain NumPy array")
            expected = field.scalar.bits if bits else field.scalar.dtype
            if value.shape != field.shape or value.dtype != expected:
                raise ValueError(f"global shape or dtype differs for {name}")
            box = self.box(name)
            if box.volume:
                region = value if field.single else value[box.slices]
                result[name] = region.copy(order="C")
        return result

    def upload(self, lease, arrays, *, options=Packing(), bits=False):
        """Create a live shard from local dense arrays on a software board."""
        from .shard import upload

        return upload(self, lease, arrays, options, bits)

    def bind(self, source=None):
        """Borrow an existing typed Bundle or Snapshot by retaining it."""
        from .shard import Shard

        return Shard(self, source)


@dataclass(frozen=True, slots=True, init=False)
class Placement(Mapping):
    """Complete field ownership, sorted by ASCII name with an exact binary identity."""

    size: int
    names: tuple[str, ...]
    _fields: Mapping[str, Field]

    def __init__(self, fields):
        values = dict(sorted_items(fields))
        sizes = {instance(item, Field, "field").size for item in values.values()}
        if len(sizes) != 1:
            raise ValueError("all partitions must have the same rank count")
        size = sizes.pop()
        # Bound signature construction and visits over all rank boxes.
        if len(values) * size > 32768:
            raise ValueError("too many rank boxes in placement")
        object.__setattr__(self, "size", size)
        object.__setattr__(self, "names", tuple(values))
        object.__setattr__(self, "_fields", MappingProxyType(values))

    def __getitem__(self, name):
        return self._fields[name]

    def __iter__(self):
        return iter(self.names)

    def __len__(self):
        return len(self.names)

    def __hash__(self):
        return hash(tuple(self.items()))

    @property
    def schema(self):
        """One dense, global logical type per field."""
        return Schema({name: field.layout for name, field in self.items()})

    @property
    def logical_bytes(self):
        return self.schema.logical_bytes

    def local(self, rank):
        return Local(self, rank)

    def root(self, rank=0):
        return Placement({name: Field.owner(field.shape, field.scalar, self.size, rank)
                          for name, field in self.items()})

    def permute(self, ranks):
        order = sequence(ranks, "rank permutation", self.size, self.size)
        return Placement({name: field.permute(order) for name, field in self.items()})

    @classmethod
    def partition(cls, schema, size, axes=None, *, root=0):
        """Partition selected fields evenly, placing unlisted fields at root.

        With no axis mapping, split all nonscalar fields along their
        first axis. A scalar always resides at the selected root.
        """
        instance(schema, Schema, "schema")
        size = integer(size, "ranks", _abi.MAX_RANKS, 1)
        root = integer(root, "root", size - 1)
        if axes is None:
            axes = {name: 0 for name, spec in schema.items() if spec.rank}
        instance(axes, Mapping, "axis map")
        if len(axes) > len(schema) or set(axes) - set(schema):
            raise ValueError("unknown sharded tensor name")
        fields = {}
        for name, layout in schema.items():
            if name in axes:
                if not layout.rank:
                    raise ValueError(f"scalar {name} cannot be split")
                axis = axis_index(axes[name], layout.rank)
                fields[name] = Field.balanced(layout.shape, layout.scalar, size, axis)
            else:
                fields[name] = Field.owner(layout.shape, layout.scalar, size, root)
        return cls(fields)

    def encode(self):
        """Exact identity including all names, coordinates, extents and scalar formats."""
        parts = [struct.pack("<4sHH", b"PLM1", self.size, len(self))]
        for name, field in self.items():
            parts.extend((bytes((len(name),)), name.encode("ascii"), field._encode()))
        return b"".join(parts)
