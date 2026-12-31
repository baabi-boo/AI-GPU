# SPDX-License-Identifier: Apache-2.0
"""Typed views over one private memory namespace with coherent capture."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import ExitStack, contextmanager

from .._base import checked, number
from ..config import Access
from ..device import Lease
from ..images import Binding
from .packing import Packing, PackingPlan
from .schema import Schema, sorted_items
from .tensor import Tensor


class Bundle:
    """Fixed named tensor bindings over one lease.

    The bundle retains the complete storage references supplied by each
    tensor. Aliases, including distinct mappings of the same object, are
    allowed. Capture includes all storage bytes, even outside the views.
    """

    def __init__(self, lease, tensors):
        with ExitStack() as refs:
            self._lease = refs.enter_context(checked(lease, Lease).retain())
            self._tensors = {}
            for name, tensor in sorted_items(tensors):
                view = refs.enter_context(checked(tensor, Tensor).retain())
                with view.storage() as storage:
                    if not self._lease.owns(storage):
                        raise ValueError(f"foreign lease for tensor {name}")
                self._tensors[name] = view
            self._schema = Schema({name: t.layout for name, t in self._tensors.items()})
            refs.pop_all()

    @classmethod
    def from_arrays(cls, lease, arrays, *, options=Packing()):
        """Plan and upload a group of numeric arrays into shared slabs."""
        sources = dict(sorted_items(arrays))
        plan = PackingPlan.for_arrays(sources, options=options)
        return cls.from_plan(lease, plan, sources)

    @classmethod
    def from_plan(cls, lease, plan, arrays, *, bits=False):
        """Instantiate one packing. A failed upload releases all unpublished storage."""
        checked(lease, Lease)
        checked(plan, PackingPlan)
        packed = plan.pack(arrays, bits=bits)
        options = plan.options
        with ExitStack() as refs:
            owner = refs.enter_context(lease.retain())
            tensors = {}
            for slab, data in zip(plan.slabs, packed):
                region = refs.enter_context(owner.allocate(slab.bytes, options.domain, mapped=options.mapped))
                region.write(data)
                if options.seal:
                    if options.mapped:
                        region.protect(Access.READ)
                    region.seal()
                for name in slab.names:
                    tensors[name] = refs.enter_context(Tensor(region, plan.schema[name]))
            return cls(owner, tensors)

    @property
    def closed(self):
        return self._lease.closed

    def close(self):
        self._lease.close()
        for tensor in self._tensors.values():
            tensor.close()

    def __enter__(self):
        self._lease.__enter__()
        return self

    def __exit__(self, *args):
        self.close()

    def retain(self):
        return type(self)(self._lease, self._tensors)

    def __copy__(self):
        return self.retain()

    def __len__(self):
        return len(self._schema)

    def __iter__(self):
        return iter(self._schema)

    @property
    def schema(self):
        return self._schema

    def lease(self):
        """Extract an independent lease, including from a restored group."""
        return self._lease.retain()

    def at(self, name):
        """Extract an independently owned tensor. Writes affect every live alias."""
        with self.lease():
            return self._tensors[name].retain()

    def aliases(self, name):
        """List names with a common storage allocation, regardless of their logical strides."""
        with self.at(name) as current:
            handle = current.info.object
            return tuple(key for key, tensor in self._tensors.items() if tensor.info.object == handle)

    def versions(self):
        """Read one optimistic guard per allocation, reusing it across all names.

        Concurrent mutation of earlier objects can invalidate this
        sample. Supply it to snapshot(expected=...) for validation.
        """
        guards = {}
        result = {}
        for name, tensor in self._tensors.items():
            info = tensor.info
            result[name] = guards.setdefault(info.object, info.version)
        return result

    @contextmanager
    def bindings(self, expected=None):
        """Borrow native checkpoint bindings, optionally checking a subset of guards."""
        versions = {}
        if expected is not None:
            checked(expected, Mapping)
            if len(expected) > len(self):
                raise ValueError("too many version guards")
            for key, guard in expected.items():
                if key not in self._tensors:
                    raise KeyError(key)
                versions[key] = number(guard, "expected version", minimum=1)
        with ExitStack() as refs:
            refs.enter_context(self.lease())
            result = {}
            for name, tensor in self._tensors.items():
                storage = refs.enter_context(tensor.storage())
                result[name] = Binding(storage, versions.get(name, 0))
            yield result

    def snapshot(self, *, expected=None, limits=None):
        """Capture every backing allocation under one native lease lock."""
        from .archive import Snapshot

        with self.bindings(expected) as bindings, self.lease() as lease:
            with lease.checkpoint(bindings, limits=limits) as image:
                return Snapshot(self.schema, image)
