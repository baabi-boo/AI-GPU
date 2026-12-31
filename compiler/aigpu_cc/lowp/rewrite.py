# SPDX-License-Identifier: Apache-2.0
"""Explicitly approximate conversion from ordinary TensorIR to packed contractions."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass

from ..frontend.weights import WeightBinding, tensor_data
from ..ir import Builder, Graph, InvalidIR, Node, Tensor, fingerprint
from .calibration import Report, calibrate
from .checkpoint import Archive
from .rewrite_spec import Operand, Options, Product, Rule, Selection, plan


@dataclass(frozen=True, slots=True)
class Pair:
    """SSA names of a packed operand and corresponding scales."""

    values: str
    scales: str


@dataclass(frozen=True, slots=True)
class Change:
    """Original and transformed graphs plus the complete new calling convention."""

    selection: Selection
    graph: Graph
    pairs: tuple[Pair, ...]
    reports: tuple[tuple[int, Report], ...]

    @property
    def external(self):
        """Return exact checkpoint read bindings for any non-embedded packed inputs."""
        if self.selection.options.embed:
            return {}
        bindings = {}
        for arg, pair in zip(self.selection.operands, self.pairs, strict=True):
            entry = arg.external
            if entry is None:
                continue
            keys = entry.matrix.keys
            bindings[pair.values] = WeightBinding(keys.values, sha256=entry.values_sha256)
            bindings[pair.scales] = WeightBinding(keys.scales, sha256=entry.scales_sha256)
        return bindings

    def describe(self):
        return {
            **self.selection.describe(),
            "rewritten_sha256": fingerprint(self.graph),
            "pairs": [asdict(p) for p in self.pairs],
            "constant_calibration": [
                {"operand": index, **report.describe()} for index, report in self.reports
            ],
            "external": {
                name: {"key": binding.key, "sha256": binding.sha256}
                for name, binding in self.external.items()
            },
            "inputs": [v.name for v in self.graph.inputs],
            "outputs": self.graph.outputs,
        }

    def parameters(self, archive: Archive | None = None):
        """Read only the additional U8 argument pairs, validating the pinned catalog."""
        external = self.external
        if not external:
            if archive is not None:
                raise InvalidIR("the rewritten graph has no external packed arguments")
            return {}
        if type(archive) is not Archive or archive.catalog.digest() != self.selection.catalog_sha256:
            raise InvalidIR("supply the original packed checkpoint")
        result = {}
        for arg, names in zip(self.selection.operands, self.pairs, strict=True):
            if arg.external is None:
                continue
            packed = archive.load(arg.external.matrix.name, max_bytes=arg.blocks.nbytes)
            result[names.values] = packed.values
            result[names.scales] = packed.scales
        return result

    def replay_inputs(self, original: Mapping[str, Tensor], *, archive: Archive | None = None):
        """Rebind a baseline batch without accidentally comparing unrelated weight revisions."""
        import hashlib

        supplied = self.selection.graph.bindings(original)
        for arg in self.selection.operands:
            if arg.external is None:
                continue
            raw = tensor_data(supplied[arg.original]).data
            if hashlib.sha256(raw).hexdigest() != arg.external.source_sha256:
                raise InvalidIR(f"{arg.original}: baseline differs from the checkpoint source")
        removed = self.selection.removed
        args = {name: tensor for name, tensor in original.items() if name not in removed}
        args.update(self.parameters(archive))
        self.graph.bindings(args)
        return args


class _Emitter:
    def __init__(self, selection: Selection, archive: Archive | None):
        self.selection = selection
        self.archive = archive
        self.original = selection.graph
        self.builder = Builder(self.original.name)
        self.counter = 0
        self.pairs = {}
        self.reports = []

    def _new(self):
        while True:
            name = f"microscale_{self.counter}"
            self.counter += 1
            if name not in self.original.values:
                return name

    def _constant(self, index: int, arg: Operand):
        options = self.selection.options
        original = self.original.values[arg.original]
        measured = calibrate(original.value, arg.blocks.format, arg.blocks.axis,
                             max_work=options.max_calibration_work, search=options.search)
        self.reports.append((index, measured.report))
        return measured.packed

    def _pair(self, index: int) -> Pair:
        if index in self.pairs:
            return self.pairs[index]
        arg = self.selection.operands[index]
        names = Pair(self._new(), self._new())
        geometry = arg.blocks
        if arg.origin == "dynamic":
            attrs = {"axis": geometry.axis, "format": geometry.format.value}
            self.builder.op("block_scale", arg.original, name=names.scales, **attrs)
            self.builder.op("block_quantize", arg.original, names.scales, name=names.values, **attrs)
        elif arg.external is not None and not self.selection.options.embed:
            self.builder.input(names.values, geometry.values)
            self.builder.input(names.scales, geometry.scales)
        else:
            if arg.constant:
                data = self._constant(index, arg)
            else:
                data = self.archive.load(arg.external.matrix.name, max_bytes=geometry.nbytes)
            self.builder.constant(names.values, data.values)
            self.builder.constant(names.scales, data.scales)
        self.pairs[index] = names
        return names

    def _product(self, node: Node, product: Product):
        left = self._pair(product.left)
        right = self._pair(product.right)
        activation = node.options["activation"]
        bias = len(node.inputs) == 3
        name = self._new() if bias or activation != "none" else node.name
        current = self.builder.op("dot_scaled", left.values, left.scales, right.values, right.scales,
                                  name=name, **product.dot.attributes())
        if bias:
            name = self._new() if activation != "none" else node.name
            current = self.builder.op("add", current, node.inputs[2], name=name)
        if activation != "none":
            current = self.builder.op(activation, current, name=node.name)
        if self.builder.type(current) != node.type or current != node.name:
            raise InvalidIR("packed epilogue changed the product signature")

    def build(self):
        omit = self.selection.removed
        for arg in self.original.inputs:
            if arg.name not in omit:
                self.builder.input(arg.name, arg.type)
        for arg in self.original.constants:
            self.builder.constant(arg.name, arg.value)
        products = {p.node: p for p in self.selection.products}
        for node in self.original.nodes:
            if node.name in products:
                self._product(node, products[node.name])
            else:
                self.builder.op(node.kind, *node.inputs, name=node.name, **node.options)
        graph = self.builder.finish(*self.original.outputs)
        final = graph.slice(graph.outputs, keep_inputs=True)
        names = tuple(self.pairs[index] for index in range(len(self.selection.operands)))
        return Change(self.selection, final, names, tuple(self.reports))


def rewrite(graph: Graph, rules: tuple[Rule, ...] | list[Rule], *, options: Options = Options(),
            archive: Archive | None = None, weights: Mapping[str, str] | None = None) -> Change:
    """Replace only named live products. Dynamic, constant and checkpoint pairs share SSA values."""
    if archive is not None and type(archive) is not Archive:
        raise InvalidIR("expected an open packed checkpoint")
    selected = plan(graph, rules, options=options, catalog=archive.catalog if archive else None, weights=weights)
    return _Emitter(selected, archive).build()
