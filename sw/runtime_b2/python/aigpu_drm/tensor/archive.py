# SPDX-License-Identifier: Apache-2.0
"""Coherent typed checkpoints and exact-base deltas for grouped tensor state."""

from __future__ import annotations

from contextlib import ExitStack

from .._base import checked, flag, number
from ..config import FaultPolicy, Quota, Storage
from ..device import Runtime
from ..images import Delta, Image
from . import wire
from .bundle import Bundle
from .schema import Schema
from .spans import Limits
from .tensor import Tensor
from .transfer import frozen_array


class _Archive:
    _native = None
    _kind = None

    def __init__(self, schema, native):
        self._schema = checked(schema, Schema)
        self._data = checked(native, self._native).retain()

    def __enter__(self):
        self._data.__enter__()
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self._data.close()

    def retain(self):
        return type(self)(self._schema, self._data)

    def __copy__(self):
        return self.retain()

    @property
    def closed(self):
        return self._data.closed

    @property
    def schema(self):
        return self._schema

    def native(self):
        """Return an independent reference to the underlying native archive."""
        return self._data.retain()

    def encode(self):
        """Canonical little-endian wire bytes with an outer CRC-32."""
        return wire.encode(self._kind, self._schema, self._data.encode())


class Change(_Archive):
    """A page delta bound to an exact logical tensor schema."""

    _native = Delta
    _kind = wire.Kind.DELTA

    @classmethod
    def decode(cls, runtime, source, *, limits=None):
        checked(runtime, Runtime)
        schema, payload = wire.decode(wire.Kind.DELTA, source, limits)
        with runtime.delta(payload, limits=limits) as delta:
            return cls(schema, delta)

    @property
    def info(self):
        return self._data.info


class Snapshot(_Archive):
    """One immutable snapshot with named slices and backing metadata."""

    _native = Image
    _kind = wire.Kind.IMAGE

    def __init__(self, schema, image):
        checked(schema, Schema).validate(image)
        super().__init__(schema, image)

    @classmethod
    def decode(cls, runtime, source, *, limits=None):
        """Validate the complete typed envelope, page archive and view alignment."""
        checked(runtime, Runtime)
        schema, payload = wire.decode(wire.Kind.IMAGE, source, limits)
        with runtime.image(payload, limits=limits) as image:
            return cls(schema, image)

    def info(self, storage=Storage.EXACT):
        """Native storage charges, excluding the typed envelope."""
        return self._data.info(storage)

    def read(self, name, *, bits=False, limits=Limits()):
        """Read a dense copy without acquiring a board or populating residency."""
        with self.native() as image:
            return frozen_array(image, name, self.schema[name], bits, limits)

    def arrays(self, *, bits=False, limits=Limits(), max_bytes=128 << 20):
        """Return all names as independent arrays after aggregate size admission."""
        budget = number(max_bytes, "max_bytes", 1 << 30, 1)
        if self.schema.logical_bytes > budget:
            raise ValueError("decoded group exceeds aggregate byte limit")
        checked(limits, Limits)
        raw = flag(bits, "bits")
        for layout in self.schema.layouts:
            limits.admit(layout)
            if not raw:
                # Reject unavailable optional dtypes before allocating any arrays.
                _ = layout.dtype
        with self.native() as image:
            return {name: frozen_array(image, name, spec, bits, limits)
                    for name, spec in self.schema.items()}

    def restore(self, file, quota=Quota(), *, storage=Storage.EXACT, relocate=None,
                policy=FaultPolicy.MANUAL, readback=True):
        """Restore storage and mappings in a new lease and rebuild every affine alias."""
        with ExitStack() as refs:
            group = refs.enter_context(self._data.restore(file, quota, storage=storage, relocate=relocate,
                                                          policy=policy, readback=readback))
            lease = refs.enter_context(group.lease())
            tensors = {}
            for name, layout in self.schema.items():
                with group.at(name) as region:
                    tensors[name] = refs.enter_context(Tensor(region, layout))
            return Bundle(lease, tensors)

    def since(self, base):
        """Require both logical and native storage compatibility before diffing pages."""
        self.schema.require_same(checked(base, Snapshot).schema)
        with self._data.since(base._data) as changes:
            return Change(self.schema, changes)

    def apply(self, change, *, limits=None):
        """Produce a new snapshot only after base, page and result checks succeed."""
        self.schema.require_same(checked(change, Change).schema)
        with self._data.apply(change._data, limits=limits) as image:
            return Snapshot(self.schema, image)
