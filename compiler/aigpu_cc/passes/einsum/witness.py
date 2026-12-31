# SPDX-License-Identifier: Apache-2.0
"""Project one logical summand through the chosen contraction tree to matrix operand addresses."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ...ir import InvalidIR, TensorType

from .plan import Plan
from .routing import Routing, Summand


@dataclass(frozen=True, slots=True)
class Location:
    """A tensor-local address. Aliases and arena placement are backend decisions."""

    coordinate: tuple[int, ...]
    byte: int

    @classmethod
    def at(cls, spec: TensorType, coordinate):
        return cls(coordinate, spec.byte_offset(coordinate))


@dataclass(frozen=True, slots=True)
class Product:
    """One product in a matrix reduction, after explicit casts and operand permutations."""

    b: int
    m: int
    n: int
    k: int
    left: Location
    right: Location
    output: Location


@dataclass(frozen=True, slots=True)
class Visit:
    mask: int
    result: Location
    reduced: tuple[tuple[str, int], ...]
    product: Product | None


@dataclass(frozen=True, slots=True)
class Witness:
    path_sha256: str
    summand: Summand
    visits: tuple[Visit, ...]

    def describe(self):
        return asdict(self)


def _matrix_point(spec, prefix, first, second, transpose):
    batch = tuple(x if extent != 1 else 0 for x, extent in zip(prefix, spec.shape[:-2], strict=True))
    tail = (second, first) if transpose else (first, second)
    return Location.at(spec, batch+tail)


def _product(recipe, coords, extents):
    matrix = recipe.matrix
    if matrix is None:
        return None

    def flatten(labels):
        value = 0
        for key in labels:
            value = value*extents[key]+coords[key]
        return value

    b = flatten(matrix.batch)
    m = flatten(matrix.rows)
    n = flatten(matrix.columns)
    k = flatten(matrix.inner)
    op, = (action for action in recipe.actions if action.kind == "matmul")
    types = recipe.arguments+tuple(action.type for action in recipe.actions)
    a, c = (types[i] for i in op.inputs)
    attrs = dict(op.attrs)
    batch = tuple(coords[key] for key in matrix.batch)
    if op.type.rank-2 < len(batch):
        batch = (b,)
    return Product(b, m, n, k,
                   _matrix_point(a, batch, m, k, attrs["transpose_a"]),
                   _matrix_point(c, batch, k, n, attrs["transpose_b"]),
                   Location.at(op.type, batch+(m, n)))


def witness(plan: Plan, offset, summand=0, *, choice=0):
    """Identify every local reduction term feeding one selected output summand.

    Earlier reductions contribute sums, so the identified products
    generally represent groups of logical summands. The returned byte
    offsets address the indicated local tensor within a single recipe.
    """
    if type(plan) is not Plan:
        raise InvalidIR("expected a contraction plan")
    equation = plan.equation
    selected = plan.select(choice)
    route = Routing(equation).trace(offset, summand)
    all_coords = dict(zip(equation.output.labels, route.output))
    all_coords.update(zip(equation.reduction, route.reduction))
    visits = []
    for item in selected.ordered():
        result = item.recipe.output
        active = result.labels+item.recipe.reduced
        extents = {k: equation.extent(k, item.mask) for k in active}
        coords = {k: all_coords[k] if extents[k] > 1 else 0 for k in active}
        address = Location.at(result.type, tuple(coords[k] for k in result.labels))
        eliminated = tuple((k, coords[k]) for k in item.recipe.reduced)
        matrix = _product(item.recipe, coords, extents)
        visits.append(Visit(item.mask, address, eliminated, matrix))
    return Witness(plan.digest(choice), route, tuple(visits))
