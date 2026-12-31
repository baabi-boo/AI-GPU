# SPDX-License-Identifier: Apache-2.0
"""Bit-exact diagnostics on logical tensor values, mappings and physical storage."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .._base import bounded, checked, number
from ..config import ImageLimits
from ..images import _name
from ..tensor import Layout, Limits, Snapshot


@dataclass(frozen=True, slots=True)
class Field:
    """A binding's physical relationships within one coherent image."""

    layout: Layout
    aliases: tuple[str, ...]
    offset: int
    bytes: int
    address: int | None
    access: int
    domain: int
    sealed: bool
    allocation_bytes: int


@dataclass(frozen=True, slots=True)
class Difference:
    """The mismatch count is undefined for missing, reshaped or recoded tensors."""

    name: str
    before: Field | None
    after: Field | None
    different_values: int | None
    different_bytes: int | None
    first: tuple[int, ...] | None

    @property
    def metadata_changed(self):
        return self.before != self.after

    @property
    def matching_values(self):
        return self.different_values == 0


@dataclass(frozen=True, slots=True)
class Comparison:
    """Logical comparison only. Unbound padding and page residency are outside this report."""

    source: int
    target: int
    fields: tuple[Difference, ...]
    compared_bytes: int

    @property
    def matching_values(self):
        return all(item.matching_values for item in self.fields)

    @property
    def matching_metadata(self):
        return not any(item.metadata_changed for item in self.fields)

    @property
    def changed(self):
        return tuple(item.name for item in self.fields if item.metadata_changed or not item.matching_values)


def describe(snapshot):
    """Inspect the layout and alias sets without allocating any dense values."""
    with checked(snapshot, Snapshot).native() as data:
        views = data.views()
        objects = {}
        aliases = {}
        for view in views:
            if view.object not in objects:
                objects[view.object] = data.object(view.object)
                aliases[view.object] = []
            aliases[view.object].append(view.name)
        names = {key: tuple(items) for key, items in aliases.items()}
        result = {}
        for view in views:
            storage = objects[view.object]
            result[view.name] = Field(snapshot.schema[view.name], names[view.object], view.offset,
                                      view.bytes, view.address, int(view.access), int(storage.domain),
                                      storage.sealed, storage.logical_bytes)
        return result


def _selected(before, after, names):
    known = before.keys() | after.keys()
    if names is None:
        return tuple(sorted(known))
    if type(names) is str:
        names = (names,)
    sequence = bounded(names, 2 * ImageLimits().bindings)
    if not sequence:
        raise ValueError("expected a nonempty set of tensor names")
    for name in sequence:
        _name(name)
        if name not in known:
            raise KeyError(name)
    if len(set(sequence)) != len(sequence):
        raise ValueError("duplicate tensor name")
    return sequence


def _comparable(left, right):
    return (left is not None and right is not None
            and left.layout.shape == right.layout.shape
            and left.layout.scalar == right.layout.scalar)


def _delta(name, before, after, a, b, limits):
    """Compare unsigned bytes so signed zero and NaN payload differences survive."""
    width = before.layout.scalar.width
    first = a.read(name, bits=True, limits=limits).reshape(-1).view(np.uint8)
    second = b.read(name, bits=True, limits=limits).reshape(-1).view(np.uint8)
    count = 0
    changed = 0
    index = None
    # Both staging arrays are bounded by the user's operation limits.
    # Bound the comparison scratch space independently of either shape.
    for begin in range(0, first.size, 1 << 20):
        part = slice(begin, begin + (1 << 20))
        diff = first[part] != second[part]
        changed += int(np.count_nonzero(diff))
        if not changed:
            continue
        cells = diff.reshape(-1, width).any(axis=1)
        count += int(np.count_nonzero(cells))
        if index is None:
            index = begin // width + int(np.argmax(cells))
    coordinate = None
    if index is not None:
        coordinate = tuple(int(x) for x in np.unravel_index(index, before.layout.shape))
    return Difference(name, before, after, count, changed, coordinate)


def compare(source, target, left, right, names, max_bytes, limits):
    """Check aggregate logical volume before expanding any affine views."""
    before, after = describe(left), describe(right)
    sequence = _selected(before, after, names)
    ceiling = number(max_bytes, "comparison bytes", 1 << 30, 1)
    checked(limits, Limits)
    count = 0
    for name in sequence:
        a, b = before.get(name), after.get(name)
        if _comparable(a, b):
            limits.admit(a.layout)
            limits.admit(b.layout)
            count += a.layout.nbytes
            if count > ceiling:
                raise ValueError("comparison exceeds aggregate byte budget")
    fields = []
    for name in sequence:
        a, b = before.get(name), after.get(name)
        if _comparable(a, b):
            fields.append(_delta(name, a, b, left, right, limits))
        else:
            fields.append(Difference(name, a, b, None, None, None))
    return Comparison(source, target, tuple(fields), count)
