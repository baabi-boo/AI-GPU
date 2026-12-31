# SPDX-License-Identifier: Apache-2.0
"""Einstein summation signatures with static repeated axes and broadcast dimensions."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import hashlib
import math
from string import ascii_letters
from types import MappingProxyType
from typing import Mapping

from ...ir import DType, InvalidIR, TensorType
from ...ir.codec import encode_json, type_record
from ...ir.types import MAX_RANK, integer


MAX_INPUTS = 16
MAX_TEXT = 4096
_DOTS = "..."


def _labels(text):
    prefix, marker, suffix = text.partition(_DOTS)
    names = prefix+suffix
    if any(ch not in ascii_letters for ch in names):
        raise InvalidIR(f"invalid subscript {text!r}")
    if len(names) > MAX_RANK:
        raise InvalidIR("subscript exceeds tensor rank limit")
    return tuple(prefix)+((marker,) if marker else ())+tuple(suffix)


def _split(expression):
    if type(expression) is not str or not expression.isascii() or len(expression) > MAX_TEXT:
        raise InvalidIR(f"expected an ASCII equation of at most {MAX_TEXT} characters")
    compact = "".join(expression.split())
    lhs, arrow, rhs = compact.partition("->")
    inputs = lhs.split(",")
    integer(len(inputs), "operand count", 1, MAX_INPUTS)
    return tuple(_labels(t) for t in inputs), _labels(rhs) if arrow else None


def _width(labels, rank):
    if _DOTS not in labels:
        if len(labels) != rank:
            raise InvalidIR("operand rank does not match its subscript")
        return 0
    n = rank-(len(labels)-1)
    if n < 0:
        raise InvalidIR("operand has fewer axes than named subscripts")
    return n


def _expand(labels, dots):
    return tuple(axis for label in labels for axis in (dots if label == _DOTS else (label,)))


def _name(term):
    return "".join(term)


@dataclass(frozen=True, slots=True)
class Term:
    """A label for every logical axis. Repeated labels form one diagonal."""

    labels: tuple[str, ...]
    type: TensorType

    def __post_init__(self):
        if type(self.labels) is not tuple or type(self.type) is not TensorType or len(self.labels) != self.type.rank:
            raise InvalidIR("one label is required for each tensor dimension")
        for i, axis in enumerate(self.labels):
            if type(axis) is not str or not (len(axis) == 1 and axis in ascii_letters or
                                             len(axis) == 2 and axis[0] == "@" and axis[1] in "01234567"):
                raise InvalidIR("invalid axis label")
            if self.type.shape[self.labels.index(axis)] != self.type.shape[i]:
                raise InvalidIR(f"repeated axis {axis!r} must have equal extents within an operand")

    @property
    def unique(self):
        return tuple(dict.fromkeys(self.labels))

    @property
    def diagonal(self):
        return tuple(label for label in self.unique if self.labels.count(label) > 1)

    def size(self, label):
        return self.type.shape[self.labels.index(label)]

    def shape(self, order):
        return tuple(self.size(k) for k in order)

    def positions(self, label):
        return tuple(i for i, k in enumerate(self.labels) if k == label)

    def describe(self):
        return {"axes": self.labels, "type": type_record(self.type), "diagonals": self.diagonal}


@dataclass(frozen=True, slots=True, init=False)
class Equation:
    """An immutable hypergraph, for which each label joins one or more input axes.

    Ellipsis axes align from the right across operands. Explicit
    results may reduce them. Implicit results keep the ellipsis and
    all ASCII names that occur exactly once, in sorted order.
    """

    expression: str
    terms: tuple[Term, ...]
    ellipsis: tuple[str, ...]
    output: Term
    reduction: tuple[str, ...]
    sizes: Mapping[str, int] = field(repr=False, compare=False)
    presence: Mapping[str, int] = field(repr=False, compare=False)
    nonsingleton: Mapping[str, int] = field(repr=False, compare=False)

    def __init__(self, expression: str, operands):
        declarations, target = _split(expression)
        if type(operands) not in (tuple, list) or len(declarations) != len(operands):
            raise InvalidIR("operand count does not match the equation")
        types = tuple(operands)
        if not all(type(t) is TensorType and t.dtype.floating for t in types):
            raise InvalidIR("Einstein contractions require floating TensorType operands")
        widths = [_width(a, t.rank) for a, t in zip(declarations, types)]
        dots = tuple(f"@{i}" for i in range(max(widths)))
        terms = tuple(Term(_expand(labels, dots[len(dots)-n:]), spec)
                      for labels, n, spec in zip(declarations, widths, types))
        sizes = {}
        presence = {}
        nonsingleton = {}
        frequencies = Counter()
        for index, term in enumerate(terms):
            frequencies.update(term.labels)
            for label, size in zip(term.labels, term.type.shape):
                prior = sizes.get(label, 1)
                if size != 1 and prior not in (1, size):
                    raise InvalidIR(f"incompatible extents {prior} and {size} for axis {label!r}")
                sizes[label] = max(size, prior)
                bit = 1 << index
                presence[label] = presence.get(label, 0) | bit
                nonsingleton[label] = nonsingleton.get(label, 0) | (bit if size > 1 else 0)
        if target is None:
            names = sorted(k for k, count in frequencies.items() if k not in dots and count == 1)
            explicit = ((_DOTS,) if dots else ())+tuple(names)
        else:
            explicit = target
        output = _expand(explicit, dots)
        if len(set(output)) != len(output):
            raise InvalidIR("result axes must be unique")
        unknown = set(output)-set(sizes)
        if unknown:
            raise InvalidIR(f"result axis {min(unknown)!r} is absent from every operand")
        result = Term(output, TensorType(tuple(sizes[k] for k in output), DType.FP32))
        reduced = tuple(label for label in sizes if label not in output)
        spelling = ",".join(_name(t) for t in declarations)+"->"+_name(explicit)
        for key, value in (("expression", spelling), ("terms", terms), ("ellipsis", dots),
                           ("output", result), ("reduction", reduced)):
            object.__setattr__(self, key, value)
        for key, value in (("sizes", sizes), ("presence", presence), ("nonsingleton", nonsingleton)):
            object.__setattr__(self, key, MappingProxyType(value))

    @property
    def full(self):
        return (1 << len(self.terms))-1

    @property
    def summands(self):
        return math.prod(self.sizes[k] for k in self.reduction)

    @property
    def products(self):
        return self.summands*self.output.type.numel

    def boundary(self, mask):
        """Labels needed outside this input subset or in the final answer."""
        integer(mask, "operand mask", 1, self.full)
        return tuple(k for k in self.output.labels+self.reduction
                     if self.presence[k] & mask and (k in self.output.labels or self.presence[k] & ~mask))

    def extent(self, label, mask):
        """Retain singleton storage until a non-singleton tensor actually joins the group."""
        integer(mask, "operand mask", 1, self.full)
        if label not in self.sizes or not self.presence[label] & mask:
            raise InvalidIR("axis absent from operand subset")
        return self.sizes[label] if self.nonsingleton[label] & mask else 1

    def describe(self):
        return {
            "expression": self.expression, "terms": [t.describe() for t in self.terms],
            "ellipsis": self.ellipsis, "output": self.output.describe(),
            "reduction": self.reduction, "sizes": dict(self.sizes),
            "summands_per_output": self.summands, "products": self.products,
        }

    def digest(self):
        return hashlib.sha256(encode_json(self.describe())).hexdigest()
