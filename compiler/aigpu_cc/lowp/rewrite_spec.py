# SPDX-License-Identifier: Apache-2.0
"""Explicit model quantization requests and shape-only admission checks."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass

from ..ir import Constant, Graph, Input, InvalidIR, Node
from ..ir.graph import MAX_USES, MAX_VALUES
from ..ir.types import MAX_ADDRESS, check_name, integer
from .calibration import Search
from .formats import Format
from .geometry import Blocks, Dot
from .manifest import Catalog, Entry


@dataclass(frozen=True, slots=True)
class Rule:
    """Quantize one named floating matrix product, preserving any bias and activation."""

    node: str
    lhs: Format
    rhs: Format

    def __post_init__(self):
        check_name(self.node)
        object.__setattr__(self, "lhs", Format.parse(self.lhs))
        object.__setattr__(self, "rhs", Format.parse(self.rhs))

    def problem(self, graph: Graph) -> Dot:
        node = graph.values.get(self.node)
        if type(node) is not Node or node.kind != "matmul" or not node.type.dtype.floating:
            raise InvalidIR(f"{self.node}: expected a live floating matmul")
        left, right = (graph.types[x] for x in node.inputs[:2])
        a = Blocks(left.shape, self.lhs, -2 if node.options["transpose_a"] else -1)
        b = Blocks(right.shape, self.rhs, -1 if node.options["transpose_b"] else -2)
        return Dot(a, b)

    def describe(self):
        return {"node": self.node, "lhs": self.lhs.value, "rhs": self.rhs.value}


@dataclass(frozen=True, slots=True)
class Options:
    """Calibration applies to selected constants. Dynamic values compute covering scales."""

    search: Search = Search()
    max_packed_bytes: int = 256 << 20
    max_calibration_work: int = 500_000_000
    embed: bool = False

    def __post_init__(self):
        if type(self.search) is not Search or type(self.embed) is not bool:
            raise InvalidIR("expected a calibration search and boolean embed")
        integer(self.max_packed_bytes, "packed byte budget", 1, MAX_ADDRESS)
        integer(self.max_calibration_work, "calibration work", 1, (1 << 63) - 1)


@dataclass(frozen=True, slots=True)
class Operand:
    original: str
    blocks: Blocks
    constant: bool
    external: Entry | None = None

    @property
    def origin(self):
        if self.constant:
            return "constant"
        if self.external is not None:
            return "checkpoint"
        return "dynamic"

    def describe(self):
        return {
            **self.blocks.describe(),
            "operand": self.original,
            "origin": self.origin,
            "checkpoint": None if self.external is None else self.external.matrix.name,
        }


@dataclass(frozen=True, slots=True)
class Product:
    node: str
    left: int
    right: int
    dot: Dot

    def describe(self):
        return {"node": self.node, "left": self.left, "right": self.right, **self.dot.attributes()}


@dataclass(frozen=True, slots=True)
class Selection:
    """All referenced packed operands in first-use order, counted once per distinct encoding."""

    graph: Graph
    options: Options
    operands: tuple[Operand, ...]
    products: tuple[Product, ...]
    catalog_sha256: str | None

    @property
    def nbytes(self):
        return sum(arg.blocks.nbytes for arg in self.operands)

    @property
    def work(self):
        return sum(self.options.search.work(arg.blocks) for arg in self.operands if arg.constant)

    @property
    def removed(self):
        return frozenset(arg.original for arg in self.operands if arg.external is not None)

    def check_limits(self):
        if self.work > self.options.max_calibration_work:
            raise InvalidIR(f"selected constants need {self.work} candidate elements, exceeds calibration work")
        if self.nbytes > self.options.max_packed_bytes:
            raise InvalidIR(f"packed operand bytes {self.nbytes} exceed the byte budget")
        # The builder temporarily holds the original constants as well as
        # their packed forms. Check that peak before doing numeric work.
        definitions = len(self.graph.values) - len(self.removed) + 2*len(self.operands)
        uses = sum(len(n.inputs) for n in self.graph.nodes)
        uses += 3*sum(op.origin == "dynamic" for op in self.operands)
        for item in self.products:
            original = self.graph.values[item.node]
            extra = int(len(original.inputs) == 3) + int(original.options["activation"] != "none")
            definitions += extra
            uses += 2 + extra
        if definitions > MAX_VALUES or uses > MAX_USES:
            raise InvalidIR("packed rewrite exceeds TensorIR capacity")

    def describe(self):
        return {
            "options": asdict(self.options),
            "products": [p.describe() for p in self.products],
            "operands": [arg.describe() for arg in self.operands],
            "removed_inputs": sorted(self.removed),
            "catalog_sha256": self.catalog_sha256,
            "packed_bytes": self.nbytes,
            "calibration_elements": self.work,
        }


def _external(graph: Graph, selected: dict[str, Rule], catalog: Catalog | None, weights):
    if not isinstance(weights, Mapping):
        raise InvalidIR("weights must map input names to catalog keys")
    if not weights:
        if catalog is not None:
            raise InvalidIR("provide checkpoint bindings with the catalog")
        return {}
    if type(catalog) is not Catalog:
        raise InvalidIR("checkpoint bindings require a catalog")
    entries = {e.matrix.name: e for e in catalog.entries}
    result = {}
    for name, key in weights.items():
        check_name(name)
        value = graph.values.get(name)
        if type(value) is not Input or not graph.uses[name] or name in graph.outputs:
            raise InvalidIR(f"{name}: bind only live graph inputs used exclusively as product operands")
        if type(key) is not str or key not in entries:
            raise InvalidIR(f"{name}: missing catalog tensor {key!r}")
        entry = entries[key]
        if value.type.shape != entry.matrix.blocks.shape or value.type.dtype != entry.matrix.source.dtype:
            raise InvalidIR(f"{name}: original checkpoint shape or dtype differs from input")
        for use in graph.uses[name]:
            node = graph.values[use]
            if use not in selected or name in node.inputs[2:]:
                raise InvalidIR(f"{name}: input is required by an unpacked operand of {use}")
        result[name] = entry
    return result


def plan(graph: Graph, rules: tuple[Rule, ...] | list[Rule], *, options: Options = Options(),
         catalog: Catalog | None = None, weights: Mapping[str, str] | None = None) -> Selection:
    if type(graph) is not Graph or type(options) is not Options:
        raise InvalidIR("expected graph and microscale options")
    if type(rules) not in (tuple, list) or not rules or not all(type(r) is Rule for r in rules):
        raise InvalidIR("select at least one matrix product")
    table = {rule.node: rule for rule in rules}
    if len(table) != len(rules):
        raise InvalidIR("duplicate matrix rewrite request")
    active = graph.slice(graph.outputs, keep_inputs=True)
    problems = {name: rule.problem(active) for name, rule in table.items()}
    bindings = _external(active, table, catalog, {} if weights is None else weights)
    if options.embed and not bindings:
        raise InvalidIR("embed requires checkpoint-backed operands")
    operands = {}
    products = []

    def index(name, blocks):
        key = name, blocks
        if key not in operands:
            external = bindings.get(name)
            if external is not None and blocks != external.matrix.blocks:
                raise InvalidIR(f"{name}: prepacked format, shape or contraction axis differs")
            constant = type(active.values[name]) is Constant
            operands[key] = (len(operands), Operand(name, blocks, constant, external))
        return operands[key][0]

    for op in active.nodes:
        if op.name not in problems:
            continue
        dot = problems[op.name]
        a = index(op.inputs[0], dot.lhs)
        b = index(op.inputs[1], dot.rhs)
        products.append(Product(op.name, a, b, dot))
    result = Selection(active, options, tuple(arg for _, arg in operands.values()), tuple(products),
                       catalog.digest() if catalog is not None else None)
    if options.search != Search() and not any(op.constant for op in result.operands):
        raise InvalidIR("constant calibration selected without a constant operand")
    result.check_limits()
    return result
