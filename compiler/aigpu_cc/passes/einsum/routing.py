# SPDX-License-Identifier: Apache-2.0
"""Trace individual summands without materializing broadcast or diagonal tensors."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math

from ...ir import InvalidIR
from ...ir.types import integer

from .equation import Equation


def _decode(ordinal, shape):
    coordinates = [0]*len(shape)
    for i in reversed(range(len(shape))):
        ordinal, coordinates[i] = divmod(ordinal, shape[i])
    return tuple(coordinates)


def _linear(index, strides):
    return sum(i*s for i, s in zip(index, strides))


@dataclass(frozen=True, slots=True)
class Address:
    """Original logical indices and physical location within the input payload."""

    argument: int
    coordinate: tuple[int, ...]
    element: int
    byte: int


@dataclass(frozen=True, slots=True)
class Summand:
    """One multiplication in the unoptimized definition of the result."""

    output: tuple[int, ...]
    reduction: tuple[int, ...]
    factors: tuple[Address, ...]

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Strides:
    """An absent/singleton axis has zero stride. Diagonals sum their strides."""

    output: tuple[int, ...]
    reduction: tuple[int, ...]

    @classmethod
    def for_term(cls, term, equation):
        stride = {}
        for label, width, step in zip(term.labels, term.type.shape, term.type.strides):
            if width != 1:
                stride[label] = stride.get(label, 0)+step
        return cls(tuple(stride.get(k, 0) for k in equation.output.labels),
                   tuple(stride.get(k, 0) for k in equation.reduction))


@dataclass(frozen=True, slots=True, init=False)
class Routing:
    """A row-major output loop and an independent mixed-radix reduction loop."""

    equation: Equation
    reduction: tuple[int, ...]
    strides: tuple[Strides, ...]

    def __init__(self, equation):
        if type(equation) is not Equation:
            raise InvalidIR("expected an equation")
        object.__setattr__(self, "equation", equation)
        shape = tuple(equation.sizes[k] for k in equation.reduction)
        object.__setattr__(self, "reduction", shape)
        object.__setattr__(self, "strides", tuple(Strides.for_term(t, equation) for t in equation.terms))

    def _result(self, offset):
        spec = self.equation.output.type
        integer(offset, "result ordinal", 0, spec.numel-1)
        return _decode(offset, spec.shape)

    def trace(self, offset, summand=0):
        """Resolve a result ordinal and summand to physical bytes of the original arrays."""
        output = self._result(offset)
        integer(summand, "summand", 0, self.equation.summands-1)
        reduction = _decode(summand, self.reduction)
        coordinates = dict(zip(self.equation.output.labels, output))
        coordinates.update(zip(self.equation.reduction, reduction))
        factors = []
        for i, term in enumerate(self.equation.terms):
            index = tuple(coordinates[k] if width > 1 else 0
                          for k, width in zip(term.labels, term.type.shape))
            byte = term.type.byte_offset(index)
            factors.append(Address(i, index, byte//term.type.dtype.bytes, byte))
        return Summand(output, reduction, tuple(factors))

    def offsets(self, offset, *, start=0, stop=None):
        """Stream physical factor indices using bounded carry propagation.

        A slice may start arbitrarily deep inside an exponentially large
        reduction. No iteration over the preceding summands is needed.
        """
        result = self._result(offset)
        size = math.prod(self.reduction)
        integer(start, "summand start", 0, size)
        stop = size if stop is None else integer(stop, "summand stop", start, size)
        if start == stop:
            return
        index = list(_decode(start, self.reduction))
        values = [_linear(result, spec.output)+_linear(index, spec.reduction) for spec in self.strides]
        active = [(i, n, tuple(spec.reduction[i] for spec in self.strides))
                  for i, n in enumerate(self.reduction) if n != 1]
        for position in range(start, stop):
            yield tuple(values)
            if position+1 == stop:
                break
            for axis, extent, strides in reversed(active):
                carry = index[axis]+1 == extent
                delta = 1-extent if carry else 1
                for i, stride in enumerate(strides):
                    values[i] += stride*delta
                index[axis] += delta
                if not carry:
                    break

    def describe(self):
        return {
            "expression": self.equation.expression,
            "result_order": self.equation.output.labels,
            "reduction_order": self.equation.reduction,
            "reduction_shape": self.reduction,
            "factor_strides": [asdict(item) for item in self.strides],
        }
