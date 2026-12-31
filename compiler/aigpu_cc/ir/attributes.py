# SPDX-License-Identifier: Apache-2.0
"""Strict immutable scalar and dimension attributes."""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import TypeAlias

from .types import DType, InvalidIR, Layout, MAX_DIM, MAX_RANK, axis_index, check_name, integer


Attr: TypeAlias = int | bool | float | str | tuple[int, ...]
Attributes: TypeAlias = tuple[tuple[str, Attr], ...]


def freeze_attribute(value) -> Attr:
    if isinstance(value, (DType, Layout)):
        return value.value
    if type(value) in (list, tuple):
        if len(value) > 2 * MAX_RANK:
            raise InvalidIR("too many dimensions in attribute")
        return tuple(integer(i, "dimension argument", -MAX_DIM, MAX_DIM) for i in value)
    if type(value) is bool:
        return value
    if type(value) is int:
        return integer(value, "integer attribute", -(1 << 63), (1 << 63) - 1)
    if type(value) is float:
        if math.isfinite(value):
            return value
        raise InvalidIR("floating attributes must be finite")
    if type(value) is str and value.isascii() and value.isprintable() and len(value) <= 127:
        return value
    raise InvalidIR(f"unsupported attribute value {value!r}")


def freeze(attrs: Mapping[str, Attr] | Attributes) -> Attributes:
    if isinstance(attrs, Mapping):
        attrs = tuple(attrs.items())
    if type(attrs) is not tuple or len(attrs) > 32:
        raise InvalidIR("expected up to 32 name/value pairs")
    items = {}
    for entry in attrs:
        if type(entry) is not tuple or len(entry) != 2:
            raise InvalidIR("expected attribute pair")
        name = check_name(entry[0], "attribute")
        if name in items:
            raise InvalidIR(f"duplicate attribute {name!r}")
        items[name] = freeze_attribute(entry[1])
    return tuple(sorted(items.items()))


class AttrReader:
    """Every supplied key must be consumed by the selected operation."""

    def __init__(self, attrs: Attributes):
        self.pending = dict(attrs)
        self.normalized: dict[str, Attr] = {}

    def _read(self, key, default):
        if key in self.pending:
            return self.pending.pop(key)
        if default is None:
            raise InvalidIR(f"missing attribute {key!r}")
        return default

    def flag(self, key: str, default: bool = False) -> bool:
        value = self._read(key, default)
        if type(value) is not bool:
            raise InvalidIR(f"{key} must be boolean")
        self.normalized[key] = value
        return value

    def option(self, key: str, choices, default=None) -> str:
        value = self._read(key, default)
        if type(value) is not str or value not in choices:
            raise InvalidIR(f"{key} must be one of {tuple(choices)}")
        self.normalized[key] = value
        return value

    def int(self, key: str, minimum: int, maximum: int, default: int | None = None) -> int:
        value = integer(self._read(key, default), key, minimum, maximum)
        self.normalized[key] = value
        return value

    def number(self, key: str, default=None, *, positive=False) -> float:
        value = self._read(key, default)
        if type(value) not in (int, float) or abs(value) > 3.4028234663852886e38:
            raise InvalidIR(f"{key} must be a finite FP32 number")
        if positive and value < 2.0 ** -149:
            raise InvalidIR(f"{key} must be at least the smallest positive FP32 subnormal")
        self.normalized[key] = float(value)
        return float(value)

    def dims(self, key: str, *, default=None, size=None, minimum=-MAX_DIM,
             maximum=MAX_DIM) -> tuple[int, ...]:
        value = self._read(key, default)
        if type(value) is not tuple:
            raise InvalidIR(f"{key} must be a tuple of integers")
        if size is not None and len(value) != size:
            raise InvalidIR(f"{key} must have length {size}")
        for dim in value:
            integer(dim, key, minimum, maximum)
        self.normalized[key] = value
        return value

    def axis(self, rank: int, key="axis", default=-1) -> int:
        value = axis_index(self._read(key, default), rank)
        self.normalized[key] = value
        return value

    def axes(self, rank: int, *, default=None, ordered=False) -> tuple[int, ...]:
        axes = self.dims("axes", default=default)
        result = tuple(axis_index(i, rank) for i in axes)
        if len(set(result)) != len(result):
            raise InvalidIR(f"duplicate axes in {axes}")
        if not ordered:
            result = tuple(sorted(result))
        self.normalized["axes"] = result
        return result

    def finish(self) -> Attributes:
        if self.pending:
            raise InvalidIR(f"unexpected attributes {sorted(self.pending)}")
        return freeze(self.normalized)
