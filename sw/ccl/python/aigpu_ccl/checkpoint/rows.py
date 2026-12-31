# SPDX-License-Identifier: Apache-2.0
"""Read selected first-axis rows directly from their owner frames."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Mapping
from dataclasses import dataclass
from math import prod
from types import MappingProxyType

import numpy as np

from aigpu_drm.tensor import Layout
from aigpu_drm.tensor.schema import sorted_items

from .._util import instance, integer, sequence
from ..elastic.schedule import Block
from ..managed import Budget
from ..shards import Box
from . import frames, manifest
from .catalog import Revision
from .recover import Access, _Located, transfer


@dataclass(frozen=True, slots=True)
class RowLimits:
    """Bound row metadata independently from logical arrays and decoder buffers."""

    requests: int = 65536
    intersections: int = 131072

    def __post_init__(self):
        for key in ("requests", "intersections"):
            object.__setattr__(self, key, integer(getattr(self, key), key, 1 << 20, 1))


@dataclass(frozen=True, slots=True)
class RowCost:
    """Read demand for one set of fields, excluding the catalog and manifest."""

    entry: Revision
    rows: int
    unique: int
    intersections: int
    runs: int
    files: tuple[Access, ...]
    logical: int
    arrays: int

    @property
    def bytes(self):
        """File I/O including indices, stored frames, and adjacent data within those frames."""
        return sum(item.bytes for item in self.files)

    @property
    def selected(self):
        return sum(item.selected for item in self.files)

    @property
    def copied(self):
        return sum(item.copied for item in self.files)

    @property
    def decoded(self):
        return sum(item.decoded for item in self.files)

    @property
    def duplicates(self):
        """Bytes copied from earlier positions in the output with no additional file I/O."""
        return self.logical - self.copied


@dataclass(frozen=True, slots=True, eq=False)
class Rows:
    """Detached dense arrays and the row IDs in their original requested order."""

    cost: RowCost
    indices: Mapping[str, tuple[int, ...]]
    arrays: Mapping[str, np.ndarray]

    def __getitem__(self, name):
        return self.arrays[name]


class _Field:
    """One output. Build the sorted file query and a local duplicate expansion."""

    def __init__(self, field, indices, budget):
        rows = field.mapping.shape[0]
        self.indices = tuple(integer(i, "row index", rows - 1) for i in indices)
        self.layout = Layout((len(indices), *field.shape[1:]), field.scalar)
        budget.tensor.admit(self.layout)
        self.source = field.mapping
        self.first = {}
        for position, row in enumerate(self.indices):
            self.first.setdefault(row, position)
        self.keys = tuple(sorted(self.first))

    def runs(self, start, stop):
        """Coalesce adjacent input rows only when they also remain adjacent on output."""
        pos = start
        while pos < stop:
            first = self.keys[pos]
            dst = self.first[first]
            pos += 1
            count = 1
            while pos < stop:
                row = self.keys[pos]
                if row != first + count or self.first[row] != dst + count:
                    break
                count += 1
                pos += 1
            yield first, dst, count

    def locate(self, rank, name, offset, remaining):
        """Translate each coalesced row span into one dense substream of its owner file."""
        box = self.source.local(rank)
        start = bisect_left(self.keys, box.origin[0])
        stop = bisect_left(self.keys, box.stop[0])
        if stop - start > remaining:
            raise ValueError("row selection exceeds owner intersection limit")
        trailing = box.shape[1:]
        width = self.layout.scalar.width
        stride = prod(trailing) * width
        sections = []
        for row, dst, count in self.runs(start, stop):
            shape = (count, *trailing)
            read = Box((0,) * len(shape), shape)
            write = Box((dst, *box.origin[1:]), shape)
            length = stride * count
            at = offset + (row - box.origin[0]) * stride
            block = Block(name, read, write, at, length)
            sections.append(_Located(at, at + length, (*shape, width), block))
        return stop - start, sections

    def expand(self, array):
        """Copy within the raw storage view so noncanonical boolean bits also survive."""
        for index, row in enumerate(self.indices):
            source = self.first[row]
            if index != source:
                np.copyto(array[index:index + 1], array[source:source + 1], casting="no")


class _Query:
    def __init__(self, record, requests, limits, budget):
        self.record = record
        placement = record.schema.storage
        self.fields = {}
        self.unique = self.count = self.logical = 0
        for key, indices in requests:
            if key not in placement:
                raise ValueError(f"no checkpoint field named {key!r}")
            selected = _Field(placement[key], indices, budget)
            self.fields[key] = selected
            self.count += len(indices)
            self.unique += len(selected.keys)
            self.logical += selected.layout.nbytes
        self.intersections = self.runs = 0
        self.owners = {}
        width = 0
        for rank, part in enumerate(record.parts):
            if part.logical:
                self._owner(placement.local(rank), limits.intersections)
                if rank in self.owners:
                    width = max(width, min(part.logical, record.encoding.frame))
        self.arrays = self.logical + 4 * width
        budget.admit(self.arrays)

    def _owner(self, local, limit):
        fields = []
        offset = 0
        for key, spec in local.layouts.items():
            if key in self.fields:
                query = self.fields[key]
                count, ranges = query.locate(local.rank, key, offset, limit - self.intersections)
                self.intersections += count
                self.runs += len(ranges)
                fields.extend(ranges)
            offset += spec.nbytes
        if fields:
            self.owners[local.rank] = fields

    def _read(self, directory, views):
        expected = sum(len(field.keys) * (field.layout.nbytes // len(field.indices))
                       for field in self.fields.values())
        files = []
        for owner, fields in self.owners.items():
            count = sum(field.end - field.start for field in fields)
            with frames.opened(directory, self.record, owner) as reader:
                files.append(transfer(reader, owner, fields, count, views))
        if sum(item.copied for item in files) != expected:
            raise RuntimeError("incomplete row selection")
        return tuple(files)

    def process(self, directory, entry, estimate, bits):
        views = None
        if not estimate:
            views, arrays, result_types = {}, {}, {}
            for key, field in self.fields.items():
                scalar = field.layout.scalar
                shape = field.layout.shape
                result_types[key] = scalar.bits if bits else scalar.dtype
                raw = np.empty(shape, dtype=scalar.bits)
                views[key] = raw.view(np.int8).reshape(*shape, scalar.width)
                arrays[key] = raw
        files = self._read(directory, views)
        cost = RowCost(entry, self.count, self.unique, self.intersections, self.runs, files,
                       self.logical, self.arrays)
        if estimate:
            return cost
        indices = {}
        for key, field in self.fields.items():
            indices[key] = field.indices
            field.expand(arrays[key])
            arrays[key] = arrays[key].view(result_types[key])
        return Rows(cost, MappingProxyType(indices), MappingProxyType(arrays))


def gather(point, request, limits, budget, *, estimate=False, bits=False):
    if type(bits) is not bool:
        raise TypeError("bits must be bool")
    remaining = instance(limits, RowLimits, "row limits").requests
    instance(budget, Budget, "row budget")
    # Consume caller iterators before locking to permit selection from
    # other vaults and avoid nested lock ownership in user callbacks.
    fields = []
    for name, indices in sorted_items(request):
        entries = sequence(indices, "requested rows", remaining, 1)
        fields.append((name, tuple(integer(i, "row index") for i in entries)))
        remaining -= len(entries)
    with point._pin() as (directory, _):
        record = manifest.load(directory, point.entry)
        query = _Query(record, fields, limits, budget)
        return query.process(directory, point.entry, estimate, bits)
