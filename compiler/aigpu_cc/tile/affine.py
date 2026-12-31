# SPDX-License-Identifier: Apache-2.0
"""Integral affine indexing over finite loop boxes with checked 64-bit bounds."""

from __future__ import annotations

from dataclasses import dataclass
import itertools
import math
import re
from typing import Iterator, Mapping

from ..ir import InvalidIR, TensorType
from ..ir.types import MAX_ADDRESS, integer


MINIMUM = -(1 << 63)
MAXIMUM = (1 << 63) - 1
MAX_TERMS = 32
_NAME = re.compile("[a-z][a-z0-9_]{0,30}")


def _variable(key: str):
    if type(key) is not str or not _NAME.fullmatch(key):
        raise InvalidIR(f"invalid loop variable {key!r}")


def _checked(number: int) -> int:
    return integer(number, "affine integer", MINIMUM, MAXIMUM)


@dataclass(frozen=True, slots=True)
class Interval:
    """Closed integer interval, including both endpoints."""

    lower: int
    upper: int

    def __post_init__(self):
        _checked(self.lower)
        _checked(self.upper)
        if self.upper < self.lower:
            raise InvalidIR("empty loop interval")

    @property
    def extent(self) -> int:
        return self.upper - self.lower + 1

    def contains(self, other: Interval) -> bool:
        return self.lower <= other.lower and other.upper <= self.upper

    def intersect(self, other: Interval) -> Interval | None:
        start = max(self.lower, other.lower)
        end = min(self.upper, other.upper)
        return None if start > end else Interval(start, end)

    def scaled(self, factor: int) -> Interval:
        a, b = _checked(factor) * self.lower, factor * self.upper
        return Interval(min(a, b), max(a, b))

    def plus(self, other: Interval) -> Interval:
        return Interval(self.lower + other.lower, self.upper + other.upper)


@dataclass(frozen=True, slots=True)
class Box:
    """Ordered loop nest. Empty rank is one point."""

    axes: tuple[tuple[str, Interval], ...]

    def __post_init__(self):
        if type(self.axes) is not tuple or len(self.axes) > MAX_TERMS:
            raise InvalidIR("malformed loop nest")
        for axis in self.axes:
            if type(axis) is not tuple or len(axis) != 2 or type(axis[1]) is not Interval:
                raise InvalidIR("expected a named loop interval")
            _variable(axis[0])
        if len(dict(self.axes)) != len(self.axes):
            raise InvalidIR("repeated loop variable")

    @classmethod
    def of(cls, extents: Mapping[str, int]) -> Box:
        return cls(tuple((k, Interval(0, integer(v, k, 1, MAXIMUM) - 1)) for k, v in extents.items()))

    def __getitem__(self, key: str) -> Interval:
        for name, interval in self.axes:
            if key == name:
                return interval
        raise InvalidIR(f"free loop variable {key!r}")

    @property
    def variables(self) -> tuple[str, ...]:
        return tuple(k for k, _ in self.axes)

    @property
    def elements(self) -> int:
        return math.prod(i.extent for _, i in self.axes)

    def validate(self, point: Mapping[str, int]):
        if set(point) != set(self.variables):
            raise InvalidIR("loop variable set differs from the domain")
        for name, limits in self.axes:
            integer(point[name], name, limits.lower, limits.upper)

    def replace(self, key: str, limits: Interval) -> Box:
        if not self[key].contains(limits):
            raise InvalidIR("restricted loop exceeds parent interval")
        return Box(tuple((name, limits if key == name else old) for name, old in self.axes))

    def project(self, names: tuple[str, ...]) -> Box:
        return Box(tuple((key, self[key]) for key in names))

    def clipped(self, origin: Mapping[str, int], extent: Mapping[str, int]) -> Box | None:
        """Intersect a possibly partial tile with the full domain."""
        if set(origin) != set(extent) or not set(origin).issubset(self.variables):
            raise InvalidIR("inconsistent tile origin and extent")
        axes = []
        for key, bounds in self.axes:
            if key in origin:
                first = _checked(origin[key])
                stop = first + integer(extent[key], key, 1, MAXIMUM) - 1
                bounds = bounds.intersect(Interval(first, stop))
                if bounds is None:
                    return None
            axes.append((key, bounds))
        return Box(tuple(axes))

    def enumerate(self, limit: int = 65536) -> Iterator[dict[str, int]]:
        if self.elements > integer(limit, "loop enumeration budget", 1, MAXIMUM):
            raise InvalidIR("loop nest exceeds enumeration budget")
        spans = tuple(range(i.lower, i.upper + 1) for _, i in self.axes)
        for point in itertools.product(*spans):
            yield dict(zip(self.variables, point))

    def describe(self) -> list[dict]:
        return [{"name": k, "first": i.lower, "last": i.upper} for k, i in self.axes]


@dataclass(frozen=True, slots=True)
class Affine:
    """Canonical coefficient vector with no zero terms."""

    terms: tuple[tuple[str, int], ...] = ()
    constant: int = 0

    def __post_init__(self):
        _checked(self.constant)
        if type(self.terms) is not tuple or len(self.terms) > MAX_TERMS:
            raise InvalidIR("malformed affine expression")
        previous = ""
        for term in self.terms:
            if type(term) is not tuple or len(term) != 2:
                raise InvalidIR("malformed coefficient")
            name, coefficient = term
            _variable(name)
            if previous >= name or _checked(coefficient) == 0:
                raise InvalidIR("noncanonical affine terms")
            previous = name

    @classmethod
    def variable(cls, name: str) -> Affine:
        return cls(((name, 1),))

    @classmethod
    def of(cls, value: int | str | Affine) -> Affine:
        if type(value) is Affine:
            return value
        if type(value) is str:
            return cls.variable(value)
        return cls(constant=_checked(value))

    def coefficient(self, key: str) -> int:
        return dict(self.terms).get(key, 0)

    def __add__(self, other: Affine | int) -> Affine:
        rhs = self.of(other)
        terms = dict(self.terms)
        for key, value in rhs.terms:
            terms[key] = terms.get(key, 0) + value
        vector = tuple((name, value) for name, value in sorted(terms.items()) if value)
        return Affine(vector, self.constant + rhs.constant)

    __radd__ = __add__

    def __sub__(self, other: Affine | int) -> Affine:
        return self + self.of(other) * -1

    def __rsub__(self, other: int) -> Affine:
        return self.of(other) - self

    def __mul__(self, factor: int) -> Affine:
        if not _checked(factor):
            return Affine()
        return Affine(tuple((k, c * factor) for k, c in self.terms), self.constant * factor)

    __rmul__ = __mul__

    def substitute(self, values: Mapping[str, int | Affine]) -> Affine:
        """Simultaneous substitution, useful for tiling and partial evaluation."""
        result = Affine(constant=self.constant)
        for key, coefficient in self.terms:
            result += self.of(values.get(key, key)) * coefficient
        return result

    def evaluate(self, point: Mapping[str, int]) -> int:
        value = self.constant
        for key, coefficient in self.terms:
            if key not in point:
                raise InvalidIR(f"missing loop coordinate {key!r}")
            value = _checked(value + _checked(_checked(point[key]) * coefficient))
        return value

    def bounds(self, domain: Box) -> Interval:
        result = Interval(self.constant, self.constant)
        for name, factor in self.terms:
            result = result.plus(domain[name].scaled(factor))
        return result

    def describe(self) -> dict:
        return {"constant": self.constant, "coefficients": dict(self.terms)}


@dataclass(frozen=True, slots=True)
class Access:
    """A logical indexing map and its physical element address."""

    spec: TensorType
    indices: tuple[Affine, ...]

    def __post_init__(self):
        if (type(self.spec) is not TensorType or type(self.indices) is not tuple
                or len(self.indices) != self.spec.rank or any(type(i) is not Affine for i in self.indices)):
            raise InvalidIR("index map rank or type mismatch")

    @classmethod
    def broadcast(cls, spec: TensorType, domain: Box, names: tuple[str, ...]) -> Access:
        if spec.rank > len(names):
            raise InvalidIR("operand has higher rank than its iteration space")
        indices = []
        for dim, name in zip(spec.shape, names[len(names) - spec.rank:]):
            bounds = domain[name]
            if bounds.lower != 0 or dim not in (1, bounds.extent):
                raise InvalidIR(f"cannot broadcast axis {name!r} into domain")
            indices.append(Affine() if dim == 1 else Affine.variable(name))
        return cls(spec, tuple(indices))

    @property
    def offset(self) -> Affine:
        return sum((index * stride for index, stride in zip(self.indices, self.spec.strides)), Affine())

    def verify(self, domain: Box):
        for i, (index, extent) in enumerate(zip(self.indices, self.spec.shape)):
            if not Interval(0, extent - 1).contains(index.bounds(domain)):
                raise InvalidIR(f"access escapes axis {i}")
        words = self.offset.bounds(domain)
        if words.lower < 0 or words.upper >= self.spec.numel:
            raise InvalidIR("physical access escapes storage")

    def byte_interval(self, domain: Box) -> Interval:
        self.verify(domain)
        elements = self.offset.bounds(domain)
        width = self.spec.dtype.bytes
        return Interval(elements.lower * width, elements.upper * width + width - 1)

    def coordinates(self, point: Mapping[str, int]) -> tuple[int, ...]:
        index = tuple(entry.evaluate(point) for entry in self.indices)
        self.spec.byte_offset(index)
        return index

    def byte_offset(self, point: Mapping[str, int]) -> int:
        return self.spec.byte_offset(self.coordinates(point))

    def substitute(self, values: Mapping[str, int | Affine]) -> Access:
        return Access(self.spec, tuple(index.substitute(values) for index in self.indices))

    def injective(self, domain: Box) -> bool:
        """Sufficient mixed-radix proof, including reversed and padded view axes."""
        self.verify(domain)
        occupied = 0
        offset = self.offset
        axes = sorted((abs(offset.coefficient(k)), limits.extent)
                      for k, limits in domain.axes if limits.extent > 1)
        for stride, extent in axes:
            if stride <= occupied:
                return False
            occupied += stride * (extent - 1)
        return True

    def covers(self, domain: Box) -> bool:
        """An injective map between equal finite sets must also be onto."""
        return domain.elements == self.spec.numel and self.injective(domain)

    def footprint(self, domain: Box) -> int:
        """Exact bytes for projected permutations, allowing broadcast axes."""
        live = set()
        for index in self.indices:
            if not index.terms:
                continue
            if len(index.terms) != 1:
                raise InvalidIR("footprint requires a projected permutation")
            live.add(index.terms[0][0])
        self.verify(domain)
        count = math.prod(domain[key].extent for key in live)
        return integer(count * self.spec.dtype.bytes, "access footprint", 1, MAX_ADDRESS)

    def describe(self) -> dict:
        return {
            "shape": list(self.spec.shape),
            "dtype": self.spec.dtype.value,
            "layout": self.spec.layout.value,
            "indices": [i.describe() for i in self.indices],
            "element_offset": self.offset.describe(),
        }
