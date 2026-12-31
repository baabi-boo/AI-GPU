# SPDX-License-Identifier: Apache-2.0
"""Rectangular host tensor shards and direct variable-size redistributions."""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import accumulate
from math import prod
import struct

import numpy as np

from . import _abi, _shapes
from ._util import array, axis_index, instance, integer, scalar_format, sequence
from .group import Group
from .mesh import MeshLayout
from .records import Statistics
from .request import Request
from .transport import Call, Report

_INDEX = np.iinfo(np.intp).max


def _shape(values):
    axes = sequence(values, "tensor shape", _abi.MAX_DIMENSIONS, 1)
    bounds = tuple(integer(n, "extent", _INDEX) for n in axes)
    integer(prod(bounds), "tensor elements", _INDEX)
    return bounds


def _coordinates(values, dimensions):
    origin = sequence(values, "box origin", dimensions, dimensions)
    return tuple(integer(n, "coordinate", _INDEX) for n in origin)


def _axes(values, count, dimensions):
    axes = sequence(values, "axis order", count, count)
    order = tuple(axis_index(n, dimensions) for n in axes)
    if len(set(order)) != count:
        raise ValueError("tensor axes must be distinct")
    return order


def _ordered(values, axes):
    return tuple(values[i] for i in axes)


def _parts(lengths, extent, count=None):
    if lengths is None and count is not None:
        width, remainder = divmod(extent, count)
        return tuple(width + int(i < remainder) for i in range(count))
    items = sequence(lengths, "axis lengths", count or _abi.MAX_RANKS, count or 1)
    values = tuple(integer(n, "axis length", extent) for n in items)
    if sum(values) != extent:
        raise ValueError("axis lengths must exactly cover the dimension")
    return values


@dataclass(frozen=True, slots=True)
class Box:
    """Half-open, unit-stride box in global or shard-relative coordinates."""
    origin: tuple[int, ...]
    shape: tuple[int, ...]

    def __post_init__(self):
        shape = _shape(self.shape)
        origin = _coordinates(self.origin, len(shape))
        object.__setattr__(self, "shape", shape)
        object.__setattr__(self, "origin", origin)
        if any(upper > _INDEX for upper in self.stop):
            raise ValueError("box end exceeds the array index range")

    @property
    def dimensions(self):
        return len(self.shape)

    @property
    def volume(self):
        return prod(self.shape)

    @property
    def stop(self):
        return tuple(lo + length for lo, length in zip(self.origin, self.shape))

    @property
    def slices(self):
        return tuple(slice(lo, hi) for lo, hi in zip(self.origin, self.stop))

    def _check(self, other):
        if self.dimensions != instance(other, Box, "box").dimensions:
            raise ValueError("incompatible box dimensions")

    def intersection(self, other):
        """Return a positive-volume overlap, or None for disjoint or empty boxes."""
        self._check(other)
        lo = tuple(map(max, self.origin, other.origin))
        hi = tuple(map(min, self.stop, other.stop))
        if any(left >= right for left, right in zip(lo, hi)):
            return None
        return Box(lo, tuple(right - left for left, right in zip(lo, hi)))

    def relative_to(self, parent):
        self._check(parent)
        if any(lo < bound for lo, bound in zip(self.origin, parent.origin)):
            raise ValueError("box begins outside its parent")
        if any(hi > bound for hi, bound in zip(self.stop, parent.stop)):
            raise ValueError("box ends outside its parent")
        return Box(tuple(lo - bound for lo, bound in zip(self.origin, parent.origin)), self.shape)

    def transpose(self, order):
        axes = _axes(order, self.dimensions, self.dimensions)
        return Box(_ordered(self.origin, axes), _ordered(self.shape, axes))


@dataclass(frozen=True, slots=True)
class ShardMap:
    """A disjoint cover of a tensor, with exactly one (possibly empty) box per rank."""
    shape: tuple[int, ...]
    boxes: tuple[Box, ...]

    def __post_init__(self):
        shape = _shape(self.shape)
        domain = Box((0,) * len(shape), shape)
        boxes = sequence(self.boxes, "rank boxes", minimum=1)
        for rank, box in enumerate(boxes):
            instance(box, Box, "rank box").relative_to(domain)
            for previous in boxes[:rank]:
                if box.intersection(previous) is not None:
                    raise ValueError("different ranks claim the same tensor elements")
        if sum(box.volume for box in boxes) != domain.volume:
            raise ValueError("rank boxes leave gaps in the tensor")
        object.__setattr__(self, "boxes", boxes)
        object.__setattr__(self, "shape", shape)

    @property
    def size(self):
        return len(self.boxes)

    def local(self, rank):
        return self.boxes[integer(rank, "rank", self.size - 1)]

    def extract(self, tensor, rank):
        """Copy one contiguous rank tensor from a dense global array."""
        value = array(tensor, "global input", shape=self.shape)
        return value[self.local(rank).slices].copy(order="C")

    @classmethod
    def split(cls, shape, axis, lengths):
        """Assign contiguous slices in rank order along one tensor axis."""
        bounds = _shape(shape)
        dim = axis_index(axis, len(bounds))
        values = _parts(lengths, bounds[dim])
        layout = MeshLayout(("rank",), (len(values),))
        return cls.tiled(bounds, layout, (dim,), partitions=(values,))

    @classmethod
    def root(cls, shape, size, root=0):
        """Give the full tensor to one rank, and empty first axes to all others."""
        bounds = _shape(shape)
        count = integer(size, "rank count", _abi.MAX_RANKS, 1)
        leader = integer(root, "root", count - 1)
        return cls.split(bounds, 0, (bounds[0] if rank == leader else 0 for rank in range(count)))

    @classmethod
    def tiled(cls, shape, layout, axes, *, partitions=None):
        """Map each mesh dimension onto a distinct tensor axis.

        Partition entries use mesh dimension order. A None entry balances
        that dimension, assigning excess elements to its first coordinates.
        """
        geometry = instance(layout, MeshLayout, "layout")
        bounds = _shape(shape)
        count = len(geometry.shape)
        dims = _axes(axes, count, len(bounds))
        values = (None,) * count if partitions is None else sequence(
            partitions, "mesh axis partitions", count, count)
        lengths = tuple(_parts(items, bounds[dim], extent)
                        for items, dim, extent in zip(values, dims, geometry.shape))
        starts = tuple(tuple(accumulate(parts, initial=0)) for parts in lengths)
        regions = []
        for rank in range(geometry.size):
            origin, shape = [0] * len(bounds), list(bounds)
            for i, position in enumerate(geometry.coordinates(rank)):
                dim = dims[i]
                origin[dim] = starts[i][position]
                shape[dim] = lengths[i][position]
            regions.append(Box(origin, shape))
        return cls(bounds, tuple(regions))

    def transpose(self, order):
        axes = _axes(order, len(self.shape), len(self.shape))
        return ShardMap(_ordered(self.shape, axes), tuple(box.transpose(axes) for box in self.boxes))

    def _encode(self):
        values = list(self.shape)
        for box in self.boxes:
            values.extend(box.origin)
            values.extend(box.shape)
        return struct.pack(f"<{len(values)}Q", *values)


@dataclass(frozen=True, slots=True)
class Block:
    """One nonempty source/destination intersection in transposed coordinates."""
    sender: int
    receiver: int
    shared: Box
    source: Box
    destination: Box


@dataclass(frozen=True, slots=True)
class ShardWork:
    """Local array bytes, excluding controller metadata and native CCL workspaces."""
    packed: int
    received: int
    retained: int

    @property
    def outbound(self):
        """Logical payload leaving this rank, before any link forwarding."""
        return self.packed - self.retained

    @property
    def inbound(self):
        return self.received - self.retained

    @property
    def staging(self):
        """Packed input plus flat and reconstructed private output arrays."""
        return self.packed + 2 * self.received


@dataclass(frozen=True, slots=True)
class RedistributionResult:
    output: np.ndarray
    work: ShardWork
    totals: Statistics
    geometry: Report
    exchange: Report
    ready: Report


def _project(senders, receivers):
    outgoing = [[] for _ in range(senders.size)]
    incoming = [[] for _ in range(receivers.size)]
    counts = [[0] * receivers.size for _ in range(senders.size)]
    # The nested loop fixes destination order within each packet source
    # and source order at each receiver, as required by all_to_all_v.
    for i, source in enumerate(senders.boxes):
        for j, dest in enumerate(receivers.boxes):
            shared = source.intersection(dest)
            if shared is None:
                continue
            copy = Block(i, j, shared, shared.relative_to(source), shared.relative_to(dest))
            outgoing[i].append(copy)
            incoming[j].append(copy)
            counts[i][j] = shared.volume
    for i, box in enumerate(senders.boxes):
        if sum(counts[i]) != box.volume:
            raise ValueError("outgoing blocks do not cover local shard")
    for j, box in enumerate(receivers.boxes):
        if sum(row[j] for row in counts) != box.volume:
            raise ValueError("incoming blocks do not cover local shard")
    return tuple(map(tuple, outgoing)), tuple(map(tuple, incoming)), tuple(map(tuple, counts))


def _pack(value, blocks):
    packed = np.empty(value.size, dtype=value.dtype)
    start = 0
    for block in blocks:
        end = start + block.source.volume
        section = packed[start:end].reshape(block.source.shape)
        np.copyto(section, value[block.source.slices], casting="no")
        start = end
    return packed


def _unpack(shape, packed, blocks):
    value = np.empty(shape, dtype=packed.dtype)
    start = 0
    for block in blocks:
        end = start + block.destination.volume
        section = packed[start:end].reshape(block.destination.shape)
        np.copyto(value[block.destination.slices], section, casting="no")
        start = end
    return value


@dataclass(frozen=True, slots=True)
class Redistribution:
    """Compile a direct transpose and reshard for equal-size process groups.

    The optional axis permutation applies to the global input before the
    destination boxes are selected. No full activation is materialized
    unless requested by a rank's layout.
    """
    source: ShardMap
    destination: ShardMap
    order: tuple[int, ...] | None = None
    outgoing: tuple[tuple[Block, ...], ...] = field(init=False, repr=False)
    incoming: tuple[tuple[Block, ...], ...] = field(init=False, repr=False)
    counts: tuple[tuple[int, ...], ...] = field(init=False, repr=False)

    def __post_init__(self):
        source = instance(self.source, ShardMap, "source")
        dest = instance(self.destination, ShardMap, "destination")
        if source.size != dest.size:
            raise ValueError("source and target require the same number of ranks")
        dims = len(source.shape)
        axes = tuple(range(dims)) if self.order is None else _axes(self.order, dims, dims)
        transposed = source.transpose(axes)
        if transposed.shape != dest.shape:
            raise ValueError("output shape differs from transposed input")
        outgoing, incoming, counts = _project(transposed, dest)
        object.__setattr__(self, "order", axes)
        object.__setattr__(self, "outgoing", outgoing)
        object.__setattr__(self, "incoming", incoming)
        object.__setattr__(self, "counts", counts)

    @property
    def size(self):
        return self.source.size

    def inverse(self):
        """Construct the reverse redistribution, including inverse transposition."""
        order = tuple(self.order.index(i) for i in range(len(self.order)))
        return Redistribution(self.destination, self.source, order)

    def work(self, rank, dtype):
        scalar_format(dtype)
        width = np.dtype(dtype).itemsize
        src = self.source.local(rank)
        dst = self.destination.local(rank)
        return ShardWork(src.volume * width, dst.volume * width, self.counts[rank][rank] * width)

    def request(self, dtype):
        return Request("all_to_all", dtype, (0,), lengths=self.counts)

    def _signature(self, dtype):
        header = struct.pack("<4sBBB", b"SHD1", _shapes._storage(dtype), self.size,
                             len(self.order))
        return header + bytes(self.order) + self.source._encode() + self.destination._encode()

    def run(self, group, source, *, output=None, buffer_bytes=1 << 30, call=Call()):
        """Pack only needed intersections and publish after all ranks reconstruct.

        Each rank supplies its own dense local input. A caller-provided
        output may alias that input. Each round uses the same call options.
        """
        with instance(group, Group, "group")._transaction() as comm:
            if group.size != self.size:
                raise ValueError("process group does not match tensor placement")
            rank = group.rank
            src = self.source.local(rank)
            dst = self.destination.local(rank)
            value = array(source, "shard input", shape=src.shape)
            if output is not None:
                array(output, "shard output", shape=dst.shape, dtype=value.dtype, writable=True)
            budget = self.work(rank, value.dtype)
            if budget.staging > integer(buffer_bytes, "buffer_bytes"):
                raise ValueError("redistribution exceeds local array budget")
            description = self._signature(value.dtype)
            agreement = group.session._gather(comm, description, call)
            if any(record != description for record in agreement.records):
                raise ValueError("ranks disagree on tensor placement, order or dtype")
            request = self.request(value.dtype)
            with group._program(request) as program:
                packed = _pack(value.transpose(self.order), self.outgoing[rank])
                result = program._execute(comm, rank, packed, None, call)
            private = _unpack(dst.shape, result.output, self.incoming[rank])
            ready = group.session._barrier(comm, call)
            if output is None:
                output = private
            else:
                np.copyto(output, private, casting="no")
            return RedistributionResult(output, budget, result.totals, agreement.report,
                                        result.report, ready)
