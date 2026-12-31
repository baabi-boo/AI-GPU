# SPDX-License-Identifier: Apache-2.0
"""Ownership and version guards for a rank's logical inputs and outputs."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager

import numpy as np

from aigpu_drm import ImageLimits, Lease
from aigpu_drm.tensor import Bundle, Limits, Snapshot

from .._util import instance, integer
from .placement import Local


class Shard:
    """One rank of one placement, backed by a bundle, a snapshot or no fields.

    Closed shards cannot be used as empty inputs. An empty shard can
    be retained or closed just like a populated one.
    """

    def __init__(self, local, source=None):
        self._local = instance(local, Local, "local placement")
        if source is not None and not isinstance(source, (Bundle, Snapshot)):
            raise TypeError("expected a tensor bundle or snapshot")
        local.check(source.schema if source is not None else None)
        self._material = source.retain() if source is not None else None
        self._closed = False

    @property
    def local(self):
        return self._local

    @property
    def closed(self):
        return self._closed

    @property
    def empty(self):
        return self._material is None

    @property
    def frozen(self):
        return isinstance(self._material, Snapshot)

    def _check(self):
        if self._closed:
            raise RuntimeError("shard is closed")

    def close(self):
        self._closed = True
        if self._material is not None:
            self._material.close()

    def retain(self):
        self._check()
        return Shard(self.local, self._material)

    def __copy__(self):
        return self.retain()

    def __enter__(self):
        self._check()
        return self

    def __exit__(self, *args):
        self.close()

    def bundle(self):
        """Extract an independent live bundle, rejecting empty and frozen ranks."""
        self._check()
        if not isinstance(self._material, Bundle):
            raise ValueError("this shard has no live tensor bundle")
        return self._material.retain()

    def versions(self):
        """Sample optimistic guards once per allocation, or return an empty map."""
        self._check()
        if self.empty or self.frozen:
            return {}
        return self._material.versions()

    @contextmanager
    def capture(self, *, versions=None, limits=ImageLimits()):
        """Borrow one coherent immutable checkpoint. None denotes the empty rank."""
        self._check()
        if versions is not None:
            instance(versions, Mapping, "versions")
            if (self.empty or self.frozen) and len(versions):
                raise ValueError("empty and frozen shards do not accept version guards")
        settings = instance(limits, ImageLimits, "image limits")._record()
        if self.empty:
            yield None
        elif self.frozen:
            with self._material.retain() as image:
                info = image.info()
                if (info.storage_bytes > settings.storage_bytes or info.bindings > settings.bindings
                        or info.archive_bytes > settings.encoded_bytes):
                    raise ValueError("frozen shard exceeds image limits")
                yield image
        else:
            with self._material.snapshot(expected=versions, limits=limits) as image:
                yield image

    def freeze(self, *, versions=None, limits=ImageLimits()):
        """Capture and retain an input independent of subsequent writes and driver lifetime."""
        with self.capture(versions=versions, limits=limits) as image:
            return Shard(self.local, image)

    def arrays(self, *, versions=None, bits=False, limits=Limits(), max_bytes=128 << 20):
        """Read all present logical fields consistently, without populating cold pages."""
        if type(bits) is not bool:
            raise TypeError("bits must be bool")
        instance(limits, Limits, "transfer limits")
        integer(max_bytes, "aggregate size", 1 << 30, 1)
        with self.capture(versions=versions) as image:
            return {} if image is None else image.arrays(bits=bits, limits=limits, max_bytes=max_bytes)


def upload(local, lease, arrays, options, bits):
    """Allocate private result storage only after every source tensor passes validation."""
    instance(arrays, Mapping, "local arrays")
    if type(bits) is not bool:
        raise TypeError("bits must be bool")
    if lease is not None:
        instance(lease, Lease, "destination lease")
    plan = local.packing(options)
    if plan is None:
        if len(arrays):
            raise ValueError("empty rank requires an empty array mapping")
        return local.bind()
    with Bundle.from_plan(instance(lease, Lease, "destination lease"), plan, arrays, bits=bits) as data:
        return local.bind(data)


def dense(shape, scalar):
    """New private storage for a result, preserving opaque complex128 elements."""
    return np.empty(shape, dtype=scalar.bits)


def bit_view(array, shape, scalar):
    """Interpret a packed one-dimensional int8 segment with no numeric conversion."""
    return array.view(scalar.bits).reshape(shape)
