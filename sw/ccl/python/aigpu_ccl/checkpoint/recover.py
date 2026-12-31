# SPDX-License-Identifier: Apache-2.0
"""Walk the stored byte ranges required by a new rectangular ownership map."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from math import prod

import numpy as np

from aigpu_drm.store import Corrupt

from ..elastic import Ownership
from ..elastic.schedule import Block
from ..elastic.streams import _sections
from .frames import opened


@dataclass(frozen=True, slots=True)
class Access:
    """Files and frames needed by one destination rank, excluding catalog and manifest."""

    owner: int
    copied: int
    index: int
    payload: int
    decoded: int
    selected: int
    available: int
    compressed: int

    @property
    def bytes(self):
        return self.index + self.payload

    @property
    def skipped(self):
        return self.available - self.selected


@dataclass(frozen=True, slots=True)
class Cost:
    """Rank-local restore work. Multiple destination owners may need the same frame."""

    rank: int
    files: tuple[Access, ...]

    @property
    def logical(self):
        return sum(part.copied for part in self.files)

    @property
    def bytes(self):
        return sum(part.bytes for part in self.files)

    @property
    def decoded(self):
        return sum(part.decoded for part in self.files)

    @property
    def selected(self):
        return sum(part.selected for part in self.files)

    @property
    def skipped(self):
        return sum(part.skipped for part in self.files)

    @property
    def excess(self):
        return self.decoded - self.logical


@dataclass(frozen=True, slots=True)
class _Located:
    """A local source field with one nonempty destination intersection."""

    start: int
    end: int
    shape: tuple[int, ...]
    block: Block

    @property
    def bounds(self):
        shape = self.shape
        first = self.block.read.origin + (0,)
        stop = self.block.read.stop + (shape[-1],)
        target = self.block.write.origin + (0,)
        return tuple(zip(shape, first, stop, target))


@dataclass(frozen=True, slots=True)
class _Copy:
    name: str
    offset: int
    size: int
    shape: tuple[int, ...]
    source: tuple[slice, ...]
    target: tuple[slice, ...]
    count: int

    def apply(self, data, arrays):
        flat = np.frombuffer(data, np.int8, count=self.size, offset=self.offset)
        view = flat.reshape(self.shape)
        np.copyto(arrays[self.name][self.target], view[self.source], casting="no")


def _locate(local, channel):
    blocks = {block.name: block for block in channel.blocks}
    offset = 0
    result = []
    for name, spec in local.layouts.items():
        stop = offset + spec.nbytes
        if name in blocks:
            shape = (spec.shape or (1,)) + (spec.scalar.width,)
            result.append(_Located(offset, stop, shape, blocks[name]))
        offset = stop
    return result


def _intersect(bounds, section):
    """Translate one dense section into frame-relative and destination-relative slices."""
    shape, source, target = [], [], []
    count = 1
    for (extent, lo, hi, base), cut in zip(bounds, section, strict=True):
        first = cut.start if cut.start is not None else 0
        stop = cut.stop if cut.stop is not None else extent
        lower = max(first, lo)
        upper = min(stop, hi)
        if upper <= lower:
            return None
        shape.append(stop - first)
        source.append(slice(lower - first, upper - first))
        target.append(slice(lower - lo + base, upper - lo + base))
        count *= upper - lower
    return tuple(shape), tuple(source), tuple(target), count


def _sections_in_frame(item, frame):
    """Map an interval of raw bytes, including cuts in the middle of a scalar.

    The byte axis keeps real, complex and optional scalar types on
    exactly the same path. This also lets adjacent fields share a
    frame without introducing any alignment padding on disk.
    """
    start = max(item.start, frame.start)
    stop = min(item.end, frame.end)
    offset = start - frame.start
    bounds = item.bounds
    for section in _sections(item.shape, start - item.start, stop - item.start):
        shape = tuple(axis if cut.start is None else cut.stop - cut.start
                      for cut, axis in zip(section, item.shape, strict=True))
        size = prod(shape)
        overlap = _intersect(bounds, section)
        if overlap is not None:
            yield _Copy(item.block.name, offset, size, *overlap)
        offset += size
    if offset != stop - frame.start:
        raise RuntimeError("incomplete owner frame decomposition")


def _frames(reader, fields):
    # Both lists are in dense owner byte order. Advance over past
    # fields once instead of testing every field against every frame.
    first = 0
    for frame in reader.frames():
        while first < len(fields) and fields[first].end <= frame.start:
            first += 1
        cursor = first
        copies = []
        while cursor < len(fields) and fields[cursor].start < frame.end:
            copies.extend(_sections_in_frame(fields[cursor], frame))
            cursor += 1
        if copies:
            yield frame, copies


def transfer(reader, owner, fields, expected, arrays):
    selected = stored = decoded = compressed = copied = 0
    digest = hashlib.sha256() if arrays is not None else None
    for frame, copies in _frames(reader, fields):
        selected += 1
        stored += frame.size
        decoded += frame.logical
        compressed += int(frame.compressed)
        if arrays is not None:
            data = reader.read(frame)
            digest.update(data)
            for item in copies:
                item.apply(data, arrays)
            del data
        copied += sum(item.count for item in copies)
    if selected == reader.count and digest is not None and digest.digest() != reader.part.digest:
        raise Corrupt("owner payload digest mismatch")
    if copied != expected:
        raise RuntimeError("incomplete transfer from checkpoint owner")
    return Access(owner, copied, reader.overhead, stored, decoded, selected, reader.count, compressed)


def _views(local, values):
    result = {}
    for name, spec in local.layouts.items():
        raw = values[name].reshape(-1).view(np.int8)
        shape = (spec.shape or (1,)) + (spec.scalar.width,)
        result[name] = raw.reshape(shape)
    return result


class Restore:
    """Common read planner for live restores and offline access predictions."""

    def __init__(self, manifest, placement, limits):
        self.manifest = manifest
        self.ownership = Ownership(manifest.schema.storage, placement, limits=limits)

    def demand(self, rank):
        """Peak one-frame read/decode allowance, excluding result arrays and metadata."""
        sizes = (part.logical for source, part in enumerate(self.manifest.parts)
                 if self.ownership.counts[source][rank])
        width = min(self.manifest.encoding.frame, max(sizes, default=0))
        # Include transient buffers for short reads and decompression.
        return 4 * width

    def walk(self, directory, rank, values=None):
        layout = self.ownership.destination.local(rank)
        arrays = _views(layout, values) if values is not None else None
        files = []
        for source, row in enumerate(self.ownership.counts):
            if not row[rank]:
                continue
            local = self.ownership.source.local(source)
            channel = self.ownership.channels[source, rank]
            with opened(directory, self.manifest, source) as reader:
                fields = _locate(local, channel)
                files.append(transfer(reader, source, fields, row[rank], arrays))
        result = Cost(rank, tuple(files))
        if result.logical != layout.logical_bytes:
            raise RuntimeError("incomplete checkpoint restore")
        return result
