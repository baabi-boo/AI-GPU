# SPDX-License-Identifier: Apache-2.0
"""Logical private memory views and version-guarded synchronous I/O."""

from __future__ import annotations

from dataclasses import dataclass

from . import _abi as a
from ._base import Owned, checked, number, optional, payload
from .config import Access, Domain, Window


@dataclass(frozen=True)
class View:
    context: int
    object: int
    domain: Domain
    version: int
    offset: int
    bytes: int
    storage_bytes: int
    address: int | None
    access: Access
    sealed: bool


class Region(Owned):
    """An allocation or subrange. No Python pointer aliases simulated memory."""

    @property
    def info(self):
        value = self._query(a.View, "DrmRegionInfo")
        obj = value.object
        return View(obj.context, obj.handle, Domain(obj.domain), obj.version, value.offset, value.bytes,
                    obj.bytes, value.address or None, Access(value.mode), not obj.access & 2)

    @property
    def size(self):
        return self.info.bytes

    def slice(self, offset, size=None):
        start = number(offset, "offset")
        if size is None:
            size = self.size - start
        return self._create(Region, "DrmRegionSlice", start, number(size, "size", minimum=1))

    def _relation(self, other):
        with self._pin(checked(other, Region)) as (a_, b):
            return self._api.query(a.U32, "DrmRegionRelation", a_, b).value

    def overlaps(self, other):
        return bool(self._relation(other) & 1)

    def contains(self, other):
        return bool(self._relation(other) & 2)

    def map(self, access=Access.READ_WRITE, *, window=None):
        return self._create(Region, "DrmRegionMap", checked(access, Access), optional(window, Window))

    def protect(self, access):
        self._call("DrmRegionProtect", checked(access, Access))

    def seal(self):
        """Permanently seal a whole allocation after removing writable aliases."""
        self._call("DrmRegionSeal")

    def _read(self, operation, expected):
        guard = number(expected, "expected")
        with self._pin() as (handle,):
            size = self._api.query(a.View, "DrmRegionInfo", handle).bytes
            data = (a.U8 * size)()
            self._api.call(operation, handle, data, size, guard)
            return bytes(data)

    def read(self, *, expected=0):
        """Transfer via the virtual or physical region, applying its fault policy."""
        return self._read("DrmRegionRead", expected)

    def inspect(self, *, expected=0):
        """Copy backing bytes without taking faults, setting marks or advancing LRU."""
        return self._read("DrmRegionInspect", expected)

    def write(self, source, *, expected=0):
        data = payload(source, maximum=self.size)
        self._call("DrmRegionWrite", data, len(data), number(expected, "expected"))

    def fill(self, pattern, *, expected=0):
        data = payload(pattern, maximum=16)
        self._call("DrmRegionFill", data, len(data), number(expected, "expected"))

    def prefetch(self, domain):
        self._call("DrmRegionPrefetch", checked(domain, Domain))

    def discard(self, *, expected=0):
        """Invalidate the entire page-aligned managed range, including saved backing."""
        self._call("DrmRegionDiscard", number(expected, "expected"))
