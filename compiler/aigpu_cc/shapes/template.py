# SPDX-License-Identifier: Apache-2.0
"""Runtime shape matching and complete reinference of typed static SSA variants."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
import hashlib
import itertools
import math
from types import MappingProxyType
from typing import Iterator

from ..ir import Graph, Input, InvalidIR, Node, Tensor, TensorType, from_record, infer, to_record
from ..ir.codec import MAX_DOCUMENT, decode_json, encode_json
from ..ir.types import MAX_DIM, MAX_RANK, axis_index, check_name, integer
from .expressions import (
    Dim, Expression, Formula, Term, evaluate_formula, evaluate_term, parse_term,
    symbols, term_record,
)


FORMAT = "aigpu.shape-template.v1"
MAX_SYMBOLS = 64
MAX_RULES = 65_536
MAX_GRID = 65_536


@dataclass(frozen=True, slots=True)
class Axis:
    name: str
    axis: int
    term: Dim | Expression


@dataclass(frozen=True, slots=True)
class Attribute:
    node: str
    key: str
    formula: Formula


def _declare(dimensions, term: Term):
    for dim in symbols(term):
        if dimensions.setdefault(dim.name, dim) != dim:
            raise InvalidIR(f"conflicting dimension domains for {dim.name!r}")
        if len(dimensions) > MAX_SYMBOLS:
            raise InvalidIR(f"shape template exceeds {MAX_SYMBOLS} dimensions")


def _match_direct(axes: tuple[Axis, ...], types: Mapping[str, TensorType]) -> dict[str, int]:
    values = {}
    for rule in axes:
        if type(rule.term) is Dim:
            size = rule.term.check(types[rule.name].shape[rule.axis])
            if values.setdefault(rule.term.name, size) != size:
                raise InvalidIR(f"conflicting extents for dimension {rule.term.name!r}")
    return values


def _attribute_rule(graph: Graph, name: str, key: str, formula: Formula) -> Attribute:
    check_name(name)
    check_name(key, "attribute")
    node = graph.values.get(name)
    if not isinstance(node, Node) or key not in node.options:
        raise InvalidIR(f"unknown node attribute {name}.{key}")
    original = node.options[key]
    if type(original) is tuple:
        if type(formula) is not tuple or len(formula) != len(original):
            raise InvalidIR(f"{name}.{key}: expected a tuple of {len(original)} terms")
        if not any(type(term) in (Dim, Expression) for term in formula):
            raise InvalidIR(f"{name}.{key}: expected at least one symbolic term")
    elif type(original) is not int or type(formula) not in (Dim, Expression):
        raise InvalidIR(f"{name}.{key}: expected an integer attribute with a symbolic term")
    return Attribute(name, key, formula)


def _mapping(value, role):
    if not isinstance(value, Mapping):
        raise InvalidIR(f"expected a mapping for {role}")
    return value


def _group_rules(attributes, values):
    updates = {}
    for rule in attributes:
        try:
            result = evaluate_formula(rule.formula, values)
        except InvalidIR as exc:
            raise InvalidIR(f"{rule.node}.{rule.key}: {exc}") from exc
        updates.setdefault(rule.node, {})[rule.key] = result
    return updates


@dataclass(frozen=True, slots=True, init=False)
class ShapeTemplate:
    """Parameterize concrete input axes and integer attributes of a verified witness.

    Every symbol must appear unmodified on an input axis. This makes binding
    unique from argument types alone. Derived axis expressions impose extra
    equality constraints without any implicit equation solving.
    """

    witness: Graph
    dimensions: tuple[Dim, ...]
    axes: tuple[Axis, ...]
    attributes: tuple[Attribute, ...]
    defaults: Mapping[str, int]

    def __init__(self, witness: Graph, inputs: Mapping[str, Mapping[int, Dim | Expression]], *,
                 attributes: Mapping[str, Mapping[str, Formula]] | None = None):
        if type(witness) is not Graph:
            raise InvalidIR("shape specialization requires a TensorIR witness graph")
        dimensions = {}
        axes = []
        seen = set()
        for name, table in _mapping(inputs, "inputs").items():
            check_name(name)
            if not isinstance(witness.values.get(name), Input):
                raise InvalidIR(f"expected an input for dimension rule {name!r}")
            for key, term in _mapping(table, "axes").items():
                axis = axis_index(key, witness.types[name].rank)
                if (name, axis) in seen:
                    raise InvalidIR(f"duplicate shape rule {name}[{axis}]")
                seen.add((name, axis))
                if type(term) not in (Dim, Expression):
                    raise InvalidIR(f"{name}[{axis}]: expected a symbolic dimension")
                _declare(dimensions, term)
                axes.append(Axis(name, axis, term))
        if not axes:
            raise InvalidIR("a shape template requires at least one input dimension")
        rules = []
        if attributes is not None:
            for name, table in _mapping(attributes, "attributes").items():
                for key, formula in _mapping(table, "node attributes").items():
                    rule = _attribute_rule(witness, name, key, formula)
                    for term in (formula if type(formula) is tuple else (formula,)):
                        _declare(dimensions, term)
                    rules.append(rule)
        if len(axes) + len(rules) > MAX_RULES:
            raise InvalidIR("too many shape rules")
        axes.sort(key=lambda a: (a.name, a.axis))
        rules.sort(key=lambda r: (r.node, r.key))
        defaults = _match_direct(tuple(axes), witness.types)
        if set(dimensions) != set(defaults):
            missing = set(dimensions) - set(defaults)
            raise InvalidIR(f"each dimension requires a direct input axis: {sorted(missing)}")
        object.__setattr__(self, "witness", witness)
        object.__setattr__(self, "dimensions", tuple(dimensions[k] for k in sorted(dimensions)))
        object.__setattr__(self, "axes", tuple(axes))
        object.__setattr__(self, "attributes", tuple(rules))
        object.__setattr__(self, "defaults", MappingProxyType(dict(sorted(defaults.items()))))
        if self.specialize(defaults) != witness:
            raise InvalidIR("shape rules do not reproduce the supplied witness graph")

    def values(self, assignment: Mapping[str, int]) -> dict[str, int]:
        supplied = _mapping(assignment, "dimensions")
        expected = set(self.defaults)
        if set(supplied) != expected:
            raise InvalidIR(f"expected exactly dimensions {sorted(expected)}")
        return {dim.name: dim.check(supplied[dim.name]) for dim in self.dimensions}

    def key(self, assignment: Mapping[str, int]) -> tuple[int, ...]:
        return tuple(self.values(assignment).values())

    def _inputs(self, values) -> tuple[Input, ...]:
        shapes = {arg.name: list(arg.type.shape) for arg in self.witness.inputs}
        for rule in self.axes:
            name = f"{rule.name}[{rule.axis}]"
            size = evaluate_term(rule.term, values)
            shapes[rule.name][rule.axis] = integer(size, name, 1, MAX_DIM)
        return tuple(Input(arg.name, replace(arg.type, shape=tuple(shapes[arg.name])))
                     for arg in self.witness.inputs)

    def input_types(self, assignment: Mapping[str, int]) -> dict[str, TensorType]:
        return {arg.name: arg.type for arg in self._inputs(self.values(assignment))}

    def match(self, supplied: Mapping[str, Tensor | TensorType]) -> dict[str, int]:
        """Reject static-axis, derived-axis, dtype and layout mismatches before dispatch."""
        supplied = _mapping(supplied, "arguments")
        if set(supplied) != {arg.name for arg in self.witness.inputs}:
            raise InvalidIR("argument names differ from template inputs")
        types = {}
        for arg in self.witness.inputs:
            value = supplied[arg.name]
            spec = value.type if isinstance(value, Tensor) else value
            if not isinstance(spec, TensorType) or spec.rank != arg.type.rank:
                raise InvalidIR(f"{arg.name}: expected a rank-{arg.type.rank} tensor or tensor type")
            types[arg.name] = spec
        values = self.values(_match_direct(self.axes, types))
        for expected in self._inputs(values):
            if types[expected.name] != expected.type:
                raise InvalidIR(f"{expected.name}: expected {expected.type}, got {types[expected.name]}")
        return values

    def specialize(self, assignment: Mapping[str, int]) -> Graph:
        """Reinfer all result types and attributes. Invalid variants raise InvalidIR."""
        values = self.values(assignment)
        inputs = self._inputs(values)
        updates = _group_rules(self.attributes, values)
        types = {v.name: v.type for v in inputs + self.witness.constants}
        nodes = []
        for node in self.witness.nodes:
            opts = node.options
            opts.update(updates.get(node.name, {}))
            args = tuple(types[s] for s in node.inputs)
            try:
                output, attrs = infer(node.kind, args, opts)
            except InvalidIR as exc:
                raise InvalidIR(f"{node.name} at {values}: {exc}") from exc
            types[node.name] = output
            nodes.append(Node(node.name, node.kind, node.inputs, output, attrs))
        return replace(self.witness, inputs=inputs, nodes=tuple(nodes))

    @property
    def variants(self) -> int:
        return math.prod(len(dim.domain) for dim in self.dimensions)

    def grid(self, *, limit: int = 256) -> Iterator[dict[str, int]]:
        """Enumerate a complete bounded grid, checking its size before forming products."""
        integer(limit, "grid limit", 1, MAX_GRID)
        if self.variants > limit:
            raise InvalidIR(f"{self.variants} specializations exceed grid limit of {limit}")
        for point in itertools.product(*(d.domain for d in self.dimensions)):
            yield dict(zip(self.defaults, point))

    def record(self) -> dict:
        rules = []
        for rule in self.attributes:
            if type(rule.formula) is tuple:
                formula = [term_record(t) for t in rule.formula]
            else:
                formula = term_record(rule.formula)
            rules.append({"node": rule.node, "key": rule.key, "formula": formula})
        return {
            "format": FORMAT,
            "witness": to_record(self.witness),
            "dimensions": [asdict(dim) for dim in self.dimensions],
            "axes": [{"name": r.name, "axis": r.axis, "term": term_record(r.term)} for r in self.axes],
            "attributes": rules,
        }

    def dumps(self) -> bytes:
        data = encode_json(self.record())
        if len(data) > MAX_DOCUMENT:
            raise InvalidIR("shape template exceeds document size limit")
        return data

    def fingerprint(self) -> str:
        return hashlib.sha256(self.dumps()).hexdigest()

    @classmethod
    def loads(cls, data: bytes | str) -> ShapeTemplate:
        record = decode_json(data)
        keys = {"format", "witness", "dimensions", "axes", "attributes"}
        _fields(record, keys, "shape template")
        if record["format"] != FORMAT:
            raise InvalidIR("unsupported shape template format")
        witness = from_record(record["witness"])
        dimensions = {}
        for entry in _array(record, "dimensions", MAX_SYMBOLS):
            _fields(entry, {"name", "minimum", "maximum", "step"}, "dimension")
            dim = Dim(**entry)
            if dim.name in dimensions:
                raise InvalidIR("duplicate dimension")
            dimensions[dim.name] = dim
        inputs = {}
        for rule in _array(record, "axes", MAX_RULES):
            _fields(rule, {"name", "axis", "term"}, "axis rule")
            name = check_name(rule["name"])
            axis = integer(rule["axis"], "axis", 0, MAX_RANK - 1)
            table = inputs.setdefault(name, {})
            if axis in table:
                raise InvalidIR("duplicate axis rule")
            table[axis] = parse_term(rule["term"], dimensions)
        attrs = {}
        for rule in _array(record, "attributes", MAX_RULES):
            _fields(rule, {"node", "key", "formula"}, "attribute rule")
            name = check_name(rule["node"])
            key = check_name(rule["key"], "attribute")
            table = attrs.setdefault(name, {})
            if key in table:
                raise InvalidIR("duplicate attribute rule")
            raw = rule["formula"]
            if type(raw) is list:
                if len(raw) > 2 * MAX_RANK:
                    raise InvalidIR("too many terms in shape attribute")
                table[key] = tuple(parse_term(t, dimensions) for t in raw)
            else:
                table[key] = parse_term(raw, dimensions)
        result = cls(witness, inputs, attributes=attrs)
        if set(result.defaults) != set(dimensions):
            raise InvalidIR("unused dimension declarations")
        return result


def _fields(record, keys, role):
    if type(record) is not dict or set(record) != keys:
        raise InvalidIR(f"{role} requires exactly {sorted(keys)}")


def _array(record, key, bound):
    items = record[key]
    if type(items) is not list or len(items) > bound:
        raise InvalidIR(f"expected an array of up to {bound} {key}")
    return items
