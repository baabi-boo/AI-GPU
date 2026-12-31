# SPDX-License-Identifier: Apache-2.0
"""Portable launch geometries driven only by host constexpr parameters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from aigpu_cc.ir.types import MAX_ADDRESS, check_name, integer

from ..contracts import Grid, positive, require
from .config import settings


def _terms(values, what):
    if type(values) in (str, int):
        values = (values,)
    require(type(values) in (list, tuple) and 1 <= len(values) <= 8,
            f"expected one to eight {what} factors")
    return tuple(check_name(value, what) if type(value) is str else positive(value, what)
                 for value in values)


def _resolve(values, constants):
    product = 1
    for factor in values:
        if type(factor) is str:
            require(factor in constants, f"unknown grid parameter {factor!r}")
            factor = positive(constants[factor], f"grid parameter {factor}")
        product = integer(product * factor, "grid product", 1, MAX_ADDRESS)
    return product


@dataclass(frozen=True, slots=True)
class Axis:
    """ceil(product(extent) / product(block)), optionally capped for a persistent loop."""

    extent: tuple[int | str, ...] | int | str
    block: tuple[int | str, ...] | int | str = 1
    cap: int | str | None = None

    def __post_init__(self):
        object.__setattr__(self, "extent", _terms(self.extent, "extent"))
        object.__setattr__(self, "block", _terms(self.block, "block size"))
        if self.cap is not None:
            if type(self.cap) is str:
                check_name(self.cap, "program limit")
            else:
                positive(self.cap, "program limit")

    def evaluate(self, constants: Mapping[str, object]) -> int:
        numerator = _resolve(self.extent, constants)
        divisor = _resolve(self.block, constants)
        result = 1 + (numerator - 1) // divisor
        if self.cap is not None:
            result = min(result, _resolve((self.cap,), constants))
        return positive(result, "grid extent")

    def describe(self) -> dict:
        return {"extent": list(self.extent), "block": list(self.block), "cap": self.cap}

    @classmethod
    def parse(cls, value) -> Axis:
        if type(value) in (int, str):
            return cls(value)
        return cls(**settings(value, cls, required=("extent",)))


@dataclass(frozen=True, slots=True)
class Geometry:
    """A pure grid callback supported by both Python launches and the file interface."""

    axes: tuple[Axis, ...]

    def __post_init__(self):
        require(type(self.axes) in (tuple, list) and 1 <= len(self.axes) <= 3
                and all(type(axis) is Axis for axis in self.axes),
                "expected one through three grid axes")
        object.__setattr__(self, "axes", tuple(self.axes))

    def __call__(self, constants: Mapping[str, object]) -> Grid:
        require(isinstance(constants, Mapping), "expected a constexpr mapping")
        return Grid(*(axis.evaluate(constants) for axis in self.axes))

    def describe(self) -> list:
        return [axis.describe() for axis in self.axes]

    @classmethod
    def parse(cls, record) -> Geometry:
        require(type(record) in (tuple, list) and 1 <= len(record) <= 3,
                "expected a bounded list of grid axes")
        return cls(tuple(Axis.parse(item) for item in record))
