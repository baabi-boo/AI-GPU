# SPDX-License-Identifier: Apache-2.0
"""Finite dimension domains and checked signed arithmetic for graph specialization."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator, Mapping, TypeAlias

from ..ir import InvalidIR
from ..ir.types import MAX_DIM, check_name, integer


_MIN_I64 = -(1 << 63)
_MAX_I64 = (1 << 63) - 1
MAX_DEPTH = 24
MAX_TERMS = 127


def _scalar(number, role: str) -> int:
    return integer(number, role, _MIN_I64, _MAX_I64)


class _Operators:
    __slots__ = ()

    def __add__(self, other):
        return Expression("add", self, other)

    def __radd__(self, other):
        return Expression("add", other, self)

    def __sub__(self, other):
        return Expression("sub", self, other)

    def __rsub__(self, other):
        return Expression("sub", other, self)

    def __mul__(self, other):
        return Expression("mul", self, other)

    def __rmul__(self, other):
        return Expression("mul", other, self)

    def __floordiv__(self, other):
        return Expression("floor_div", self, other)

    def __rfloordiv__(self, other):
        return Expression("floor_div", other, self)

    def __mod__(self, other):
        return Expression("mod", self, other)

    def __rmod__(self, other):
        return Expression("mod", other, self)

    def ceildiv(self, divisor):
        return Expression("ceil_div", self, divisor)

    def min(self, other):
        return Expression("min", self, other)

    def max(self, other):
        return Expression("max", self, other)

    def __bool__(self):
        raise TypeError("a symbolic dimension cannot control Python execution")


@dataclass(frozen=True, slots=True)
class Dim(_Operators):
    name: str
    minimum: int
    maximum: int
    step: int = 1

    def __post_init__(self):
        check_name(self.name, "dimension")
        integer(self.minimum, "minimum", 1, MAX_DIM)
        integer(self.maximum, "maximum", self.minimum, MAX_DIM)
        integer(self.step, "step", 1, MAX_DIM)

    @property
    def domain(self) -> range:
        return range(self.minimum, self.maximum + 1, self.step)

    def check(self, value: int) -> int:
        integer(value, self.name, self.minimum, self.maximum)
        if value not in self.domain:
            raise InvalidIR(f"{self.name}={value} must equal {self.minimum} plus a multiple of {self.step}")
        return value


@dataclass(frozen=True, slots=True)
class Expression(_Operators):
    op: str
    left: Term
    right: Term
    terms: int = field(init=False, repr=False)
    depth: int = field(init=False, repr=False)

    def __post_init__(self):
        if type(self.op) is not str or self.op not in {
            "add", "sub", "mul", "floor_div", "ceil_div", "mod", "min", "max",
        }:
            raise InvalidIR(f"unknown dimension operator {self.op!r}")
        for term in (self.left, self.right):
            if type(term) not in (Dim, Expression):
                _scalar(term, "dimension literal")
        if type(self.left) is int and type(self.right) is int:
            raise InvalidIR("dimension expressions require a symbolic operand")
        count = 1 + sum(t.terms if type(t) is Expression else 1 for t in (self.left, self.right))
        depth = 1 + max(t.depth if type(t) is Expression else 1 for t in (self.left, self.right))
        if count > MAX_TERMS or depth > MAX_DEPTH:
            raise InvalidIR("dimension expression exceeds complexity limits")
        object.__setattr__(self, "terms", count)
        object.__setattr__(self, "depth", depth)


Term: TypeAlias = int | Dim | Expression
Formula: TypeAlias = Term | tuple[Term, ...]


def symbols(term: Term) -> Iterator[Dim]:
    if type(term) is Dim:
        yield term
    elif type(term) is Expression:
        yield from symbols(term.left)
        yield from symbols(term.right)
    else:
        _scalar(term, "dimension literal")


def evaluate_term(term: Term, values: Mapping[str, int]) -> int:
    if type(term) is Dim:
        if term.name not in values:
            raise InvalidIR(f"no value for dimension {term.name!r}")
        return term.check(values[term.name])
    if type(term) is not Expression:
        return _scalar(term, "dimension literal")
    left = evaluate_term(term.left, values)
    right = evaluate_term(term.right, values)
    if term.op in ("mod", "floor_div", "ceil_div") and right <= 0:
        raise InvalidIR("dimension arithmetic requires positive divisors")
    if term.op == "add":
        value = left + right
    elif term.op == "sub":
        value = left - right
    elif term.op == "mul":
        value = left * right
    elif term.op == "ceil_div":
        value = -(-left // right)
    elif term.op == "floor_div":
        value = left // right
    elif term.op == "mod":
        value = left % right
    elif term.op == "min":
        value = min(left, right)
    elif term.op == "max":
        value = max(left, right)
    else:
        raise InvalidIR("unrecognized dimension operator")
    return _scalar(value, "dimension expression result")


def evaluate_formula(formula: Formula, values: Mapping[str, int]):
    if type(formula) is tuple:
        return tuple(evaluate_term(t, values) for t in formula)
    return evaluate_term(formula, values)


def term_record(term: Term):
    if type(term) is Dim:
        return term.name
    if type(term) is Expression:
        return {"op": term.op, "left": term_record(term.left), "right": term_record(term.right)}
    return _scalar(term, "dimension literal")


def parse_term(record, dimensions: Mapping[str, Dim], *, depth: int = 1) -> Term:
    if depth > MAX_DEPTH:
        raise InvalidIR("dimension expression exceeds depth limit")
    if type(record) is str:
        if record not in dimensions:
            raise InvalidIR(f"undeclared dimension {record!r}")
        return dimensions[record]
    if type(record) is int:
        return _scalar(record, "dimension literal")
    if type(record) is not dict or set(record) != {"op", "left", "right"}:
        raise InvalidIR("expected a dimension, integer or arithmetic expression")
    return Expression(record["op"],
                      parse_term(record["left"], dimensions, depth=depth + 1),
                      parse_term(record["right"], dimensions, depth=depth + 1))
