# SPDX-License-Identifier: Apache-2.0
"""Factor an Einstein domain into bounded regular tiles, retaining exact tails."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from itertools import product
from math import prod

from aigpu_sdk.windows import Window

from ..ir import InvalidIR, TensorType
from ..ir.codec import type_record
from ..ir.types import integer
from ..passes import einsum as es


@dataclass(frozen=True, slots=True)
class Axis:
    name: str
    size: int
    width: int

    @property
    def count(self):
        return (self.size-1)//self.width+1

    @property
    def tail(self):
        return self.size % self.width

    def split(self):
        """One or two (extent, number of uses) pairs."""
        full = self.width, self.size//self.width
        return (full, (self.tail, 1)) if self.tail else (full,)


@dataclass(frozen=True, slots=True)
class Port:
    """One logical tensor in a tiled request, including its reduction axes.

    'axes' contains one coordinate per rank, so a diagonal repeats the
    coordinate. A missing or broadcast dimension has no position in the
    result and causes multiple updates to the same packed window.
    """

    name: str
    term: es.Term
    axes: tuple[int, ...]
    omitted: tuple[int, ...]
    visits: int

    @classmethod
    def project(cls, grid, name, term):
        axes = tuple(grid.names.index(k) for k in term.labels)
        used = {i for i, size in zip(axes, term.type.shape) if size > 1}
        omitted = tuple(i for i, a in enumerate(grid.axes) if a.count > 1 and i not in used)
        return cls(name, term, axes, omitted, prod(grid.axes[i].count for i in omitted))

    @property
    def type(self):
        return self.term.type

    def window(self, tile: Tile):
        shape = self.type.shape
        start = tuple(0 if n == 1 else tile.origin[i] for n, i in zip(shape, self.axes))
        end = tuple(1 if n == 1 else tile.origin[i]+tile.extents[i] for n, i in zip(shape, self.axes))
        return Window(shape, start, end)

    def first(self, tile: Tile):
        return all(tile.origin[i] == 0 for i in self.omitted)

    def last(self, tile: Tile):
        return all(tile.final[i] for i in self.omitted)

    def describe(self, grid):
        return {
            "name": self.name,
            "type": type_record(self.type),
            "axes": self.term.labels,
            "revisits_over": tuple(grid.names[i] for i in self.omitted),
            "visits_per_window": self.visits,
            "distinct_windows": grid.count//self.visits,
        }


@dataclass(frozen=True, slots=True)
class Tile:
    index: int
    variant: int
    origin: tuple[int, ...]
    extents: tuple[int, ...]
    final: tuple[bool, ...]

    def describe(self):
        return {
            "index": self.index,
            "variant": self.variant,
            "origin": self.origin,
            "extents": self.extents,
            "terminal_axes": self.final,
        }


@dataclass(frozen=True, slots=True, init=False)
class Grid:
    """A mixed-radix traversal over a static global equation.

    Shape variants are numbered in the same order as their first use.
    Each axis has a full width and at most one smaller final extent.
    """

    equation: es.Equation
    axes: tuple[Axis, ...]
    names: tuple[str, ...]
    count: int
    variants: int

    def __init__(self, equation, widths, *, order=None):
        if type(equation) is not es.Equation:
            raise InvalidIR("expected global contraction equation")
        if not isinstance(widths, Mapping) or not all(
                type(k) is str and k in equation.sizes for k in widths):
            raise InvalidIR("tile widths must name existing labels")
        if order is None:
            order = equation.output.labels+equation.reduction
        if (type(order) not in (tuple, list) or len(order) != len(equation.sizes)
                or not all(type(k) is str for k in order) or set(order) != set(equation.sizes)):
            raise InvalidIR("loop order must be a permutation of all labels")
        axes = []
        for name in order:
            size = equation.sizes[name]
            width = integer(widths.get(name, size), f"width of {name}", 1, size)
            axes.append(Axis(name, size, width))
        object.__setattr__(self, "equation", equation)
        object.__setattr__(self, "axes", tuple(axes))
        object.__setattr__(self, "names", tuple(order))
        object.__setattr__(self, "count", prod(a.count for a in axes))
        object.__setattr__(self, "variants", 1 << sum(bool(a.tail) for a in axes))

    @property
    def widths(self):
        return {a.name: a.width for a in self.axes}

    def at(self, index):
        integer(index, "tile index", 0, self.count-1)
        position = index
        origin = []
        extents = []
        final = []
        variant = 0
        bit = 1
        for a in reversed(self.axes):
            position, digit = divmod(position, a.count)
            first = digit*a.width
            last = digit == a.count-1
            origin.append(first)
            extents.append(min(a.width, a.size-first))
            final.append(last)
            if a.tail:
                if last:
                    variant |= bit
                bit <<= 1
        return Tile(index, variant, tuple(reversed(origin)), tuple(reversed(extents)), tuple(reversed(final)))

    def index(self, point):
        """Find the tile containing an assignment of every label."""
        if not isinstance(point, Mapping) or set(point) != set(self.names):
            raise InvalidIR("expected exactly one coordinate per global label")
        index = 0
        for a in self.axes:
            coordinate = integer(point[a.name], f"{a.name} index", 0, a.size-1)
            index = index*a.count+coordinate//a.width
        return index

    def __iter__(self):
        return (self.at(i) for i in range(self.count))

    def catalog(self):
        """Yield a representative tile and exact multiplicity for each variant."""
        for key, shape in enumerate(product(*(a.split() for a in self.axes))):
            point = {a.name: 0 if n == a.width else a.size-n
                     for a, (n, _) in zip(self.axes, shape)}
            example = self.at(self.index(point))
            if example.variant != key:
                raise InvalidIR("internal tile classification mismatch")
            yield example, prod(count for _, count in shape)

    def local(self, index):
        tile = self.at(index)
        sizes = dict(zip(self.names, tile.extents))
        types = []
        for term in self.equation.terms:
            shape = tuple(1 if n == 1 else sizes[k] for k, n in zip(term.labels, term.type.shape))
            types.append(TensorType(shape, term.type.dtype, term.type.layout))
        return es.Equation(self.equation.expression, types)

    def ports(self, gradients):
        if type(gradients) is not bool:
            raise InvalidIR("gradients must be boolean")
        eq = self.equation
        inputs = [Port.project(self, f"x{i}", term) for i, term in enumerate(eq.terms)]
        outputs = [Port.project(self, "value", eq.output)]
        if gradients:
            inputs.append(Port.project(self, "seed", eq.output))
            for i, term in enumerate(eq.terms):
                gradient = es.Term(term.labels, term.type.cast("fp32"))
                outputs.append(Port.project(self, f"dx{i}", gradient))
        return tuple(inputs), tuple(outputs)

    def describe(self):
        return {
            "equation": self.equation.describe(),
            "order": self.names,
            "widths": self.widths,
            "tiles": self.count,
            "variants": self.variants,
        }
