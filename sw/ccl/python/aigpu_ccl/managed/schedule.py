# SPDX-License-Identifier: Apache-2.0
"""Compile a heterogeneous tensor redistribution into exact peer byte intervals."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

import numpy as np

from aigpu_drm.images import _name

from .._util import axis_index, instance, integer, sequence
from ..request import Request
from ..shards import Box, Redistribution
from .placement import Placement
from .protocol import encode


@dataclass(frozen=True, slots=True)
class Select:
    """Bind one destination field to an input with an optional axis permutation."""

    name: str
    axes: tuple[int, ...] | None = None

    def __post_init__(self):
        if type(self.name) is not str:
            raise TypeError("a selection requires a plain string source name")
        _name(self.name)
        if self.axes is not None:
            items = sequence(self.axes, "order", 8)
            axes = tuple(axis_index(i, len(items)) for i in items)
            if len(set(axes)) != len(axes):
                raise ValueError("selection axes must form a permutation")
            object.__setattr__(self, "axes", axes)

    def resolve(self, source, destination):
        axes = self.axes if self.axes is not None else tuple(range(len(source.shape)))
        if len(axes) != len(source.shape):
            raise ValueError(f"incomplete permutation for {self.name}")
        if tuple(source.shape[i] for i in axes) != destination.shape:
            raise ValueError(f"incompatible target shape for {self.name}")
        if source.scalar != destination.scalar:
            raise ValueError(f"storage formats differ for {self.name}")
        return Select(self.name, axes)


def _selections(source, destination, selection):
    if selection is None:
        selection = {}
    instance(selection, Mapping, "selection")
    if len(selection) > len(destination) or set(selection) - set(destination):
        raise ValueError("selection names absent from the destination")
    result = {}
    for name, field in destination.items():
        requested = selection.get(name, Select(name))
        item = instance(requested, Select, "selection")
        if item.name not in source:
            raise ValueError(f"unknown field {item.name}")
        result[name] = item.resolve(source[item.name], field)
    return MappingProxyType(result)


@dataclass(frozen=True, slots=True)
class Movement:
    """A transport block. Input coordinates refer to the transposed local source."""

    source: str
    destination: str
    sender: int
    receiver: int
    read: Box
    write: Box
    sent_at: int
    received_at: int
    bytes: int

    @property
    def sent(self):
        return slice(self.sent_at, self.sent_at + self.bytes)

    @property
    def received(self):
        return slice(self.received_at, self.received_at + self.bytes)


@dataclass(frozen=True, slots=True)
class Footprint:
    """Logical byte volumes, excluding physical page charge and native CCL workspace."""

    read: int
    packed: int
    received: int
    retained: int

    @property
    def outbound(self):
        return self.packed - self.retained

    @property
    def inbound(self):
        return self.received - self.retained

    @property
    def arrays(self):
        """Charge each decoded source, the packed buffers and the unpacked local fields."""
        return self.read + self.packed + 2 * self.received


@dataclass(frozen=True, slots=True)
class Schedule:
    source: Placement
    destination: Placement
    selection: Mapping[str, Select]
    outgoing: tuple[tuple[Movement, ...], ...]
    incoming: tuple[tuple[Movement, ...], ...]
    counts: tuple[tuple[int, ...], ...]

    @property
    def size(self):
        return self.source.size

    @property
    def blocks(self):
        return sum(len(entries) for entries in self.outgoing)

    def work(self, rank):
        """Estimate the logical array sizes before touching any board or opening a session."""
        i = integer(rank, "rank", self.size - 1)
        names = {item.source for item in self.outgoing[i]}
        local = self.source.local(i).layouts
        return Footprint(sum(local[name].nbytes for name in names),
                         sum(self.counts[i]), sum(row[i] for row in self.counts), self.counts[i][i])

    def request(self):
        """A single byte-preserving all-to-all, even for heterogeneous storage types."""
        return Request("all_to_all", np.int8, (0,), lengths=self.counts)

    def signature(self):
        # Both placements are canonical. Use destination order for
        # bindings so mapping construction order cannot affect transport.
        assignment = []
        for item in self.selection.values():
            assignment.extend((item.name.encode("ascii"), bytes(item.axes)))
        return encode((self.source.encode(), self.destination.encode(), *assignment))

    @classmethod
    def compile(cls, source, destination, selection, *, pairs, blocks):
        size = instance(source, Placement, "source").size
        if instance(destination, Placement, "destination").size != size:
            raise ValueError("source and destination world sizes differ")
        limit = integer(blocks, "block limit", 1 << 20, 1)
        if len(destination) * size * size > integer(pairs, "intersection limit", 1 << 24, 1):
            raise ValueError("tensor intersection budget exceeded")
        selected = _selections(source, destination, selection)
        # Build one field plan at a time. Its dense rank matrix can
        # be released before the following tensor is inspected.
        groups = defaultdict(list)
        count = 0
        for name, item in selected.items():
            field = source[item.name]
            transform = Redistribution(field.mapping, destination[name].mapping, item.axes or (0,))
            for row in transform.outgoing:
                for block in row:
                    count += 1
                    if count > limit:
                        raise ValueError("transport block budget exceeded")
                    groups[block.sender, block.receiver].append((item.name, name, block))
        return cls._merge(source, destination, selected, groups)

    @classmethod
    def _merge(cls, source, destination, selected, groups):
        size = source.size
        outgoing = [[] for _ in range(size)]
        incoming = [[] for _ in range(size)]
        packed = [0] * size
        received = [0] * size
        lengths = [[0] * size for _ in range(size)]
        # Lexicographic peer order realizes destination-major sends
        # and source-major receives with one pass over the same records.
        for (sender, receiver), parts in sorted(groups.items()):
            for src, dst, block in parts:
                width = destination[dst].scalar.width
                length = block.shared.volume * width
                move = Movement(src, dst, sender, receiver, block.source, block.destination,
                                packed[sender], received[receiver], length)
                outgoing[sender].append(move)
                incoming[receiver].append(move)
                packed[sender] += length
                received[receiver] += length
                lengths[sender][receiver] += length
        for rank in range(size):
            if max(packed[rank], received[rank]) > np.iinfo(np.intp).max:
                raise ValueError("rank buffer exceeds host array indexing limits")
            if received[rank] != destination.local(rank).logical_bytes:
                raise ValueError("incomplete destination coverage")
        return cls(source, destination, selected, tuple(map(tuple, outgoing)),
                   tuple(map(tuple, incoming)), tuple(map(tuple, lengths)))
