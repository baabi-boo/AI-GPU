# SPDX-License-Identifier: Apache-2.0
"""Portable sparse checkpoints, exact-base deltas and bounded journal histories."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
import ctypes as ct
from dataclasses import dataclass
import re

from . import _abi as a
from ._base import Owned, bounded, checked, flag, number, optional
from .config import Access, Advice, Domain, FaultPolicy, ImageLimits, Location, Quota, Storage, Window
from .device import File, Lease
from .region import Region


@dataclass(frozen=True)
class Binding:
    """Guard a backing version at capture. Zero omits the check."""

    region: Region
    expected: int = 0


@dataclass(frozen=True)
class ImageView:
    name: str
    object: int
    offset: int
    bytes: int
    address: int | None
    access: Access

    @classmethod
    def _load(cls, item):
        return cls(item.name.decode("ascii"), item.object, item.offset, item.bytes,
                   item.address or None, Access(item.mode))


@dataclass(frozen=True)
class ImageObject:
    domain: Domain
    sealed: bool
    logical_bytes: int
    storage_bytes: int
    pages: int


@dataclass(frozen=True)
class ImagePage:
    location: Location
    advice: Advice
    encoded_bytes: int


@dataclass(frozen=True)
class Revision:
    """Zero dependency means a full image. Otherwise bytes measures the stored delta."""

    number: int
    dependency: int
    checksum: int
    bytes: int
    expanded_bytes: int
    depth: int

    @classmethod
    def _load(cls, value):
        return cls(value.number, value.dependency, value.checksum, value.bytes,
                   value.expanded_bytes, value.depth)


@dataclass(frozen=True)
class Log:
    latest: int
    retained_bytes: int
    entries: tuple[Revision, ...]


def _name(value):
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}", checked(value, str)):
        raise ValueError("invalid checkpoint binding name")
    return str.encode(value, "ascii")


def _guard(expected):
    return None if expected is None else a.U64(number(expected, "expected"))


@contextmanager
def _bindings(owner, bindings, *refs):
    """Validate names and hold every region alive through one native call."""
    items = bounded(checked(bindings, Mapping).items(), ImageLimits().bindings)
    table = (a.Binding * len(items))()
    regions = []
    for index, (name, value) in enumerate(items):
        bind = value if isinstance(value, Binding) else Binding(value)
        regions.append(checked(bind.region, Region))
        table[index].name = _name(name)
        table[index].expected = number(bind.expected, "expected")
    count = len(refs) + 1
    with owner._pin(*refs, *regions) as handles:
        for cell, handle in zip(table, handles[count:]):
            cell.region = handle
        yield (*handles[:count], len(table), table)


def capture(lease, bindings, limits):
    """Snapshot a group under one lease lock without changing page residency."""
    with _bindings(lease, bindings) as args:
        return lease._api.create(Image, "DrmImageCreate", *args, optional(limits, ImageLimits))


class Image(Owned):
    """Self-contained immutable checkpoint with named physical and mapped views."""

    def info(self, storage=Storage.EXACT):
        """Compute the footprint for the requested restoration policy."""
        return self._query(a.ImageInfo, "DrmImageGet", checked(storage, Storage))

    def view(self, index):
        return ImageView._load(self._query(a.ImageView, "DrmImageViewAt", number(index, "index")))

    def views(self):
        return tuple(self.view(i) for i in range(self.info().bindings))

    def object(self, index):
        item = self._query(a.ImageObject, "DrmImageObjectAt", number(index, "object"))
        return ImageObject(Domain(item.domain), bool(item.sealed), item.logical_bytes,
                           item.storage_bytes, item.pages)

    def page(self, object_id, index):
        item = self._query(a.ImagePage, "DrmImagePageAt", number(object_id, "object"),
                           number(index, "index"))
        return ImagePage(Location(item.location), Advice._load(item.advice), item.encoded_bytes)

    def _lookup(self, handle, name):
        """The codec requires strictly increasing ASCII names."""
        low = 0
        high = self._api.query(a.ImageInfo, "DrmImageGet", handle, Storage.EXACT).bindings
        while low < high:
            middle = (low + high) // 2
            view = self._api.query(a.ImageView, "DrmImageViewAt", handle, middle)
            if view.name == name:
                return view
            if view.name < name:
                low = middle + 1
            else:
                high = middle
        raise KeyError(name.decode("ascii"))

    def read(self, name, offset=0, size=None):
        """Read a bounded range without allocating a driver context or faulting pages."""
        key = _name(name)
        with self._pin() as (handle,):
            view = self._lookup(handle, key)
            start = number(offset, "offset", view.bytes)
            remaining = view.bytes - start
            length = remaining if size is None else number(size, "size", remaining)
            data = (a.U8 * length)()
            self._api.call("DrmImageRead", handle, key, start, data, length)
            return bytes(data)

    def encode(self):
        return self._read_bytes("DrmImageEncode")

    def since(self, base):
        """Compute a delta against a structurally compatible checkpoint."""
        with self._pin(checked(base, Image)) as (target, initial):
            return self._api.create(Delta, "DrmDeltaCreate", initial, target)

    def apply(self, delta, *, limits=None):
        """Reconstruct an image. A mismatch leaves this base intact."""
        with self._pin(checked(delta, Delta)) as (source, changes):
            return self._api.create(Image, "DrmDeltaApply", source, changes, optional(limits, ImageLimits))

    def restore(self, file, quota=Quota(), *, storage=Storage.EXACT, relocate=None,
                policy=FaultPolicy.MANUAL, readback=True):
        """Acquire a fresh context and atomically publish a restored group on success."""
        window = optional(relocate, Window)
        options = a.RestoreOptions(checked(storage, Storage), checked(policy, FaultPolicy),
                                   flag(readback, "readback"), ct.pointer(window) if window is not None else None)
        placement = checked(quota, Quota)._record()
        with self._pin(checked(file, File)) as (image, target):
            return self._api.create(Restored, "DrmImageRestore", image, target, placement, options)


class Delta(Owned):
    """Page changes and checksums. CRC-32 detects accidents, without authentication."""

    @property
    def info(self):
        return self._query(a.DeltaInfo, "DrmDeltaGet")

    def encode(self):
        return self._read_bytes("DrmDeltaEncode")


class Restored(Owned):
    """A restored context. Each extracted lease and region is independently owned."""

    def lease(self):
        return self._create(Lease, "DrmRestoredLease")

    def at(self, name):
        return self._create(Region, "DrmRestoredRegion", _name(name))


class Record(Owned):
    """Immutable export retaining its bytes even after journal compaction or pruning."""

    @property
    def info(self):
        return Revision._load(self._query(a.Revision, "DrmRecordGet"))

    def encode(self):
        return self._read_bytes("DrmRecordEncode")


class Journal(Owned):
    """Linear bounded history. Append accepts a latest-revision comparison, including zero."""

    def append(self, image, *, expected=None):
        with self._pin(checked(image, Image)) as (journal, value):
            result = self._api.query(a.Revision, "DrmJournalAppend", journal, value, _guard(expected))
            return Revision._load(result)

    def apply(self, delta, *, expected):
        """Append using the specified base revision, which must still be the latest."""
        with self._pin(checked(delta, Delta)) as (journal, value):
            result = self._api.query(a.Revision, "DrmJournalApply", journal, value,
                                     number(expected, "expected", minimum=1))
            return Revision._load(result)

    def history(self):
        """Read the index from a single snapshot, independent of concurrent appends."""
        with self._create(Owned, "DrmJournalLog") as snapshot:
            info = snapshot._query(a.LogInfo, "DrmLogGet")
            entries = tuple(Revision._load(snapshot._query(a.Revision, "DrmLogAt", i))
                            for i in range(info.entries))
            return Log(info.latest, info.retained_bytes, entries)

    def read(self, revision=0):
        """Expand a retained revision. Zero selects the latest at the time of this call."""
        return self._create(Image, "DrmJournalRead", number(revision, "revision"))

    def record(self, revision=0):
        """Export a stored delta or full image. Zero selects the latest entry."""
        return self._create(Record, "DrmJournalRecord", number(revision, "revision"))

    def compact(self, revision=0):
        """Place a full image at the new history boundary."""
        self._call("DrmJournalCompact", number(revision, "revision"))

    def command(self, bridge, bindings, *, expected=None):
        """Build a replayable capture command. Guards are tested when it dispatches."""
        from .host import Bridge, Command

        with _bindings(checked(bridge, Bridge), bindings, self) as args:
            return self._api.create(Command, "DrmCommandCapture", *args, _guard(expected))
