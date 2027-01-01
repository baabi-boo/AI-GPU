# SPDX-License-Identifier: Apache-2.0
"""Emit a local contraction and merge all revisited blocks inside its graph."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..ir import Builder, Graph, InvalidIR, Layout, TensorType, fingerprint
from ..passes import einsum as es
from ..reference.evaluator import element_work

from .grid import Port, Tile


@dataclass(frozen=True, slots=True)
class Update:
    """Bind one projected result or cotangent to its scratch and boundary ports."""

    result: Port
    compensated: bool

    @property
    def name(self):
        return self.result.name

    @property
    def reduction(self):
        return self.result.visits > 1

    @property
    def planes(self):
        if self.compensated:
            return (self.name, f"error_{self.name}")
        return (self.name,)

    @property
    def prior(self):
        return tuple(f"prior_{p}" for p in self.planes) if self.reduction else ()

    @property
    def done(self):
        return f"done_{self.name}" if self.compensated else None

    def _compensate(self, b, previous, partial, rounded, spec):
        # Neumaier compensation preserves a small addend whichever
        # operand has the larger magnitude. Work in per-element FP32.
        flag = b.op("ge", b.op("abs", previous), b.op("abs", partial))
        left = b.op("add", b.op("sub", previous, rounded), partial)
        right = b.op("add", b.op("sub", partial, rounded), previous)
        lost = b.op("where", flag, left, right)
        prior = b.input(self.prior[1], spec)
        error = b.op("add", prior, lost, name=self.planes[1])
        # Interleaved updates become terminal at different times for
        # different derivatives. The host supplies a per-result bit.
        done = b.input(self.done, (), "bool")
        b.op("where", done, b.op("add", rounded, error), rounded, name=self.name)

    def append(self, b, partial, tile):
        spec = TensorType(self.result.window(tile).extents, "fp32")
        if b.type(partial).layout == Layout.COLUMN:
            partial = b.op("relayout", partial, layout="row")
        if b.type(partial) != spec:
            raise InvalidIR(f"local result for {self.name} does not match the global projection")
        if not self.reduction:
            b.op("copy", partial, name=self.name)
            return
        previous = b.input(self.prior[0], spec)
        if not self.compensated:
            b.op("add", previous, partial, name=self.name)
            return
        rounded = b.op("add", previous, partial)
        self._compensate(b, previous, partial, rounded, spec)


def updates(outputs, compensated):
    if type(compensated) is not bool:
        raise InvalidIR("compensated must be boolean")
    return tuple(Update(port, compensated and port.visits > 1) for port in outputs)


def _copy(program):
    b = Builder("einsum_tile")
    graph = program.graph
    names = {}
    if program.pullback is not None:
        names[program.pullback.seeds[program.ports[0]]] = "seed"
    for arg in graph.inputs:
        b.input(names.get(arg.name, arg.name), arg.type)
    for value in graph.constants:
        b.constant(value.name, value.value)
    for node in graph.nodes:
        operands = tuple(names.get(key, key) for key in node.inputs)
        b.op(node.kind, *operands, name=node.name, **node.options)
    return b, tuple(names.get(key, key) for key in program.ports)


@dataclass(frozen=True, slots=True)
class Variant:
    """A single typed module shared by every tile of a particular local shape."""

    representative: Tile
    count: int
    program: es.Program = field(repr=False)
    graph: Graph = field(repr=False)
    work: int

    @classmethod
    def build(cls, tile, count, program, inputs, targets):
        b, partials = _copy(program)
        for arg in inputs:
            window = arg.window(tile)
            expected = TensorType(window.extents, arg.type.dtype, arg.type.layout)
            if b.type(arg.name) != expected:
                raise InvalidIR(f"inconsistent tile input projection for {arg.name}")
        for update, partial in zip(targets, partials, strict=True):
            update.append(b, partial, tile)
        graph = b.finish(*(name for item in targets for name in item.planes))
        work = sum(element_work(node, tuple(graph.types[k] for k in node.inputs)) for node in graph.nodes)
        return cls(tile, count, program, graph, work)

    @property
    def index(self):
        return self.representative.variant

    @property
    def input_bytes(self):
        return sum(arg.type.nbytes for arg in self.graph.inputs)

    @property
    def output_bytes(self):
        return sum(self.graph.types[key].nbytes for key in self.graph.outputs)

    def describe(self):
        return {
            "variant": self.index,
            "extents": self.representative.extents,
            "first_tile": self.representative.index,
            "count": self.count,
            "graph_sha256": fingerprint(self.graph),
            "tree_sha256": self.program.plan.digest(),
            "operations": len(self.graph.nodes),
            "work": self.work,
            "input_bytes": self.input_bytes,
            "output_bytes": self.output_bytes,
        }
