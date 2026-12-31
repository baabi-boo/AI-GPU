# SPDX-License-Identifier: Apache-2.0
"""Canonical tensor names, logical type schemas and storage compatibility."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Mapping
from dataclasses import dataclass

from .._base import bounded, checked
from ..config import ImageLimits
from ..images import Image, _name
from .layout import Layout


def sorted_items(values):
    entries = bounded(checked(values, Mapping).items(), ImageLimits().bindings)
    if not entries:
        raise ValueError("expected a nonempty tensor mapping")
    result = []
    for name, value in entries:
        if type(name) is not str:
            raise TypeError("expected a plain string tensor name")
        _name(name)
        result.append((name, value))
    result.sort(key=lambda item: item[0])
    if any(a[0] == b[0] for a, b in zip(result, result[1:])):
        raise ValueError("duplicate tensor name")
    return tuple(result)


@dataclass(frozen=True, slots=True, init=False)
class Schema(Mapping):
    """Immutable mapping in ASCII name order.

    Storage identities, protection and aliasing are checked through the
    native checkpoint. Only layouts relative to each named binding are
    described here. This permits restoration at new virtual addresses.
    """

    names: tuple[str, ...]
    layouts: tuple[Layout, ...]

    def __init__(self, fields):
        items = sorted_items(fields)
        object.__setattr__(self, "names", tuple(key for key, _ in items))
        object.__setattr__(self, "layouts", tuple(checked(layout, Layout) for _, layout in items))

    def __len__(self):
        return len(self.names)

    def __iter__(self):
        return iter(self.names)

    def __getitem__(self, name):
        checked(name, str)
        index = bisect_left(self.names, name)
        if index >= len(self) or name != self.names[index]:
            raise KeyError(name)
        return self.layouts[index]

    @property
    def logical_bytes(self):
        """Sum of visible element bytes, counting all aliases."""
        return sum(layout.nbytes for layout in self.layouts)

    def validate(self, image):
        """Require a one-to-one association with native bindings."""
        views = checked(image, Image).views()
        if self.names != tuple(v.name for v in views):
            raise ValueError("tensor names disagree with native checkpoint")
        for view, layout in zip(views, self.layouts):
            if view.offset % layout.scalar.width:
                raise ValueError(f"misaligned tensor storage for {view.name}")
            if layout.bounds[1] > view.bytes:
                raise ValueError(f"layout exceeds checkpoint binding {view.name}")

    def require_same(self, other):
        """Give the first mismatch in canonical order for a failed typed update."""
        checked(other, Schema)
        if self.names != other.names:
            raise ValueError("different tensor names")
        for name, first, second in zip(self.names, self.layouts, other.layouts):
            if first != second:
                raise ValueError(f"different tensor layout for {name}")
