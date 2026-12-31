# SPDX-License-Identifier: Apache-2.0
"""Tensor views retaining one lease-backed region across slices and transposes."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager

import numpy as np

from .._base import checked
from ..cache import Cache
from ..config import Access, Domain, PAGE_BYTES
from ..device import Lease
from ..region import Region
from . import transfer
from .layout import Layout
from .scalar import checked_array
from .spans import Footprint, Limits


class Tensor:
    """An affine tensor over private software board memory.

    A returned array is always a copy. Each derived tensor keeps an
    independent reference to the same storage region. Keep host data
    stable while a transfer is reading it.
    """

    def __init__(self, region, layout):
        info = checked(region, Region).info
        if checked(layout, Layout).bounds[1] > info.bytes:
            raise ValueError("tensor extends past storage region")
        if info.offset % layout.scalar.width:
            raise ValueError("misaligned tensor storage region")
        self._layout = layout
        self._storage = region.retain()

    @classmethod
    def empty(cls, lease, shape, dtype, *, domain=Domain.SYSTEM, mapped=True):
        """Allocate packed, zero-initialized storage on a lease."""
        layout = Layout(shape, dtype)
        with checked(lease, Lease).allocate(layout.nbytes, domain, mapped=mapped) as region:
            return cls(region, layout)

    @classmethod
    def from_array(cls, lease, array, *, domain=Domain.SYSTEM, mapped=True,
                   bits_as=None, limits=Limits()):
        """Upload an unmasked NumPy array. bits_as explicitly selects raw element encoding."""
        source = checked_array(array)
        kind = source.dtype if bits_as is None else bits_as
        layout = Layout(source.shape, kind)
        checked(limits, Limits).admit(layout)
        transfer.check_shape(source, layout, bits=bits_as is not None)
        with cls.empty(lease, layout.shape, layout.scalar, domain=domain, mapped=mapped) as tensor:
            tensor.write(source, bits=bits_as is not None, limits=limits)
            return tensor.retain()

    def __enter__(self):
        self._storage.__enter__()
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self._storage.close()

    @property
    def closed(self):
        return self._storage.closed

    def __copy__(self):
        return self.retain()

    def retain(self):
        return type(self)(self._storage, self._layout)

    @property
    def layout(self):
        return self._layout

    @property
    def shape(self):
        return self._layout.shape

    @property
    def dtype(self):
        return self._layout.dtype

    @property
    def nbytes(self):
        return self._layout.nbytes

    @property
    def info(self):
        """Current backing region, including addresses relative to its allocation."""
        return self._storage.info

    @property
    def version(self):
        return self.info.version

    def storage(self):
        """An independent reference to the full storage region supplied at construction."""
        return self._storage.retain()

    def contiguous_region(self):
        """Return exactly the occupied region for a row-major tensor."""
        if not self.layout.contiguous:
            raise ValueError("contiguous region requires row-major layout")
        return self._storage.slice(self.layout.offset, self.nbytes)

    def writable(self, *, limits=Limits()):
        """Check element uniqueness and the current mapping permissions."""
        info = self.info
        return (info.access is Access.READ_WRITE and not info.sealed
                and (self.layout.unique or self.footprint(limits).unique))

    def footprint(self, limits=Limits()):
        return Footprint(self.layout, limits)

    def overlaps(self, other, *, limits=Limits()):
        """Compare physical byte sets, including through two virtual mappings."""
        if not self._storage.overlaps(checked(other, Tensor)._storage):
            return False
        delta = other.info.offset - self.info.offset
        return self.footprint(limits).intersects(other.footprint(limits), delta=delta)

    @contextmanager
    def page_regions(self, *, backing=None, limits=Limits()):
        """Borrow maximal page runs touched by this tensor.

        The driver requires page-aligned ranges or the complete logical
        allocation tail. Pass a containing backing region if the tensor's
        own storage begins or ends in the middle of a selected page.
        """
        with self.storage() as storage, ExitStack() as stack:
            owner = storage
            if backing is not None:
                owner = stack.enter_context(checked(backing, Region).retain())
                if not owner.contains(storage):
                    raise ValueError("page backing does not contain tensor storage")
            info = owner.info
            ranges = self.footprint(limits).pages(storage.info.offset)
            if len(ranges) > 65536:
                raise ValueError("too many tensor page ranges")
            refs = []
            for pages in ranges:
                first = pages.start * PAGE_BYTES - info.offset
                if first < 0:
                    raise ValueError("page selection requires an earlier backing offset")
                last = min(info.bytes, pages.end * PAGE_BYTES - info.offset)
                refs.append(stack.enter_context(owner.slice(first, last - first)))
            yield tuple(refs)

    def survey(self, cache, *, backing=None, limits=Limits()):
        """Snapshot all managed pages touched by this view, deduplicating aliases."""
        with self.page_regions(backing=backing, limits=limits) as refs:
            return checked(cache, Cache).survey(*refs)

    def read(self, *, expected=0, bits=False, limits=Limits()):
        """Transfer a dense array using the active page policy."""
        with self.storage() as storage:
            return transfer.read(storage, self.layout, faulting=True, expected=expected, bits=bits,
                                 limits=limits)

    def inspect(self, *, expected=0, bits=False, limits=Limits()):
        """Read backing data without taking faults, including absent and evicted pages."""
        with self.storage() as storage:
            return transfer.read(storage, self.layout, faulting=False, expected=expected, bits=bits,
                                 limits=limits)

    def read_into(self, output, *, expected=0, bits=False, limits=Limits()):
        """Copy into a dense writable host target only after the transfer succeeds."""
        target = transfer.check_shape(output, self.layout, bits=bits, writable=True)
        np.copyto(target, self.read(expected=expected, bits=bits, limits=limits), casting="no")

    def write(self, array, *, expected=0, bits=False, limits=Limits()):
        """Write distinct elements in physical order, leaving gaps intact.

        A later failure can leave an uploaded prefix. TransferError
        identifies the confirmed bytes and first unsatisfied offset.
        """
        with self.storage() as storage:
            return transfer.write(storage, self.layout, array, expected=expected, bits=bits, limits=limits)

    def view(self, layout):
        """Rebind any validated byte layout relative to the same storage region."""
        return type(self)(self._storage, layout)

    def __getitem__(self, index):
        return self.view(self.layout[index])

    def transpose(self, axes=None):
        return self.view(self.layout.transpose(axes))

    def moveaxis(self, source, destination):
        return self.view(self.layout.moveaxis(source, destination))

    def flip(self, *axes):
        return self.view(self.layout.flip(*axes))

    def broadcast_to(self, shape):
        return self.view(self.layout.broadcast_to(shape))

    def reshape(self, shape):
        return self.view(self.layout.reshape(shape))

    def diagonal(self, offset=0, axis1=-2, axis2=-1):
        return self.view(self.layout.diagonal(offset, axis1, axis2))

    def unfold(self, axis, size, *, step=1, dilation=1):
        return self.view(self.layout.unfold(axis, size, step=step, dilation=dilation))

    def split(self, axis, sizes):
        """Return owned aliases. A failed split releases all partial references."""
        parts = []
        try:
            for layout in self.layout.split(axis, sizes):
                parts.append(self.view(layout))
        except BaseException:
            for tensor in parts:
                tensor.close()
            raise
        return tuple(parts)
