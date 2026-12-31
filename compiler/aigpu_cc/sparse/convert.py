# SPDX-License-Identifier: Apache-2.0
"""Explicit static weight conversion for either side of a TensorIR matmul."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum

from ..ir import Constant, Graph, InvalidIR, Layout, Node, Tensor, TensorType, fingerprint
from ..ir.types import check_name
from .calibration import Fit, FitPolicy, calibrate
from .codec import Mode, Packed, pack, select
from .geometry import Geometry


class Side(str, Enum):
    LEFT = "left"
    RIGHT = "right"


def _side(value):
    try:
        return Side(value)
    except (ValueError, TypeError) as exc:
        raise InvalidIR("expected left or right weight placement") from exc


def _orient(spec: TensorType, transpose: bool):
    if not transpose:
        return spec
    prefix, m, n = spec.shape[:-2], *spec.shape[-2:]
    layout = Layout.COLUMN if spec.layout is Layout.ROW else Layout.ROW
    return TensorType((*prefix, n, m), spec.dtype, layout)


@dataclass(frozen=True, slots=True)
class Projection:
    """A live product and its rank-two constant matrix.

    The orientation view swaps the last two axes and the layout together,
    so finding the feature rows entails no widening or copy. For a right
    weight, the transposed result is restored before bias and activation.
    """

    graph: Graph
    node: str
    side: Side = Side.RIGHT
    operation: Node = field(init=False)
    matrix: Tensor = field(init=False)
    feature_type: TensorType = field(init=False)

    def __post_init__(self):
        if type(self.graph) is not Graph:
            raise InvalidIR("expected a checked graph to compress")
        check_name(self.node, "projection")
        object.__setattr__(self, "side", _side(self.side))
        op = self.graph.values.get(self.node)
        if type(op) is not Node or op.kind != "matmul" or self.node not in self.graph.reachable():
            raise InvalidIR(f"{self.node}: expected a live matmul operation")
        object.__setattr__(self, "operation", op)
        value = self.graph.values[self.weight]
        if type(value) is not Constant or value.type.rank != 2:
            raise InvalidIR(f"{self.node}: {self.side.value} weight must be a rank-two constant")
        swap = not op.options["transpose_b"] if self.right else op.options["transpose_a"]
        oriented = _orient(value.type, swap)
        geometry = Geometry(oriented)
        samples = _orient(self.graph.types[self.features], not self.transpose_b)
        if geometry.length != samples.shape[-1]:
            raise InvalidIR("weight and activation feature counts differ")
        object.__setattr__(self, "matrix", Tensor(oriented, value.value.data))
        object.__setattr__(self, "feature_type", samples)

    @classmethod
    def find(cls, graph: Graph, node: str | None = None, *, side: Side | str = Side.RIGHT):
        if type(graph) is not Graph:
            raise InvalidIR("expected a checked graph to compress")
        if node is None:
            live = graph.reachable()
            names = [n.name for n in graph.nodes if n.name in live and n.kind == "matmul"]
            if len(names) != 1:
                raise InvalidIR("expected exactly one live matmul or an explicit projection name")
            node = names[0]
        return cls(graph, node, side)

    @property
    def right(self):
        return self.side is Side.RIGHT

    @property
    def transpose_b(self):
        opts = self.operation.options
        return not opts["transpose_a"] if self.right else opts["transpose_b"]

    @property
    def weight(self):
        return self.operation.inputs[int(self.right)]

    @property
    def features(self):
        return self.operation.inputs[int(not self.right)]

    @property
    def geometry(self):
        return Geometry(self.matrix.type)

    @property
    def feature_graph(self):
        return self.graph.slice((self.features,), keep_inputs=True)

    def vectors(self, activation: Tensor):
        if type(activation) is not Tensor or activation.type != self.graph.types[self.features]:
            raise InvalidIR(f"expected activations matching {self.features}")
        return Tensor(self.feature_type, activation.data)

    def describe(self):
        return {
            "source_sha256": fingerprint(self.graph), "operation": self.node, "side": self.side.value,
            "weight": self.weight, "activations": self.features, "row_view": str(self.feature_type),
            "transpose_b": self.transpose_b, "transpose_out": self.right,
            "geometry": self.geometry.describe(),
        }

    def compress(self, *, mode: Mode | str = Mode.EXACT, importance: Tensor | None = None,
                 layout: Layout | str = Layout.ROW):
        compressed = pack(self.matrix, mode=mode, importance=importance, layout=layout)
        return Conversion(self, compressed, Mode(mode).value)

    def fixed(self, masks: Tensor, *, layout: Layout | str = Layout.ROW):
        return Conversion(self, select(self.matrix, masks, layout=layout), "fixed")

    def fit(self, activations: tuple[Tensor, ...], *, policy: FitPolicy = FitPolicy(),
            layout: Layout | str = Layout.ROW):
        if (type(policy) is not FitPolicy or type(activations) is not tuple
                or not 1 <= len(activations) <= policy.max_vectors):
            raise InvalidIR("expected a nonempty bounded tuple of calibration activations")
        samples = tuple(self.vectors(t) for t in activations)
        result = calibrate(self.matrix, samples, policy=policy, layout=layout)
        return Conversion(self, result.packed, "calibrated", result)


def _names(graph):
    """Use short fresh definitions independent of the original SSA name length."""
    serial = 0
    while True:
        values = f"sparse_values_{serial}"
        masks = f"sparse_masks_{serial}"
        if values not in graph.values and masks not in graph.values:
            return values, masks
        serial += 1


def _rewrite(p, packed):
    graph = p.graph.slice(p.graph.outputs, keep_inputs=True)
    left, tags = _names(p.graph)
    args = (left, tags, p.features, *p.operation.inputs[2:])
    attrs = {
        "transpose_b": p.transpose_b, "transpose_out": p.right,
        "activation": p.operation.options["activation"],
    }
    replacement = replace(p.operation, kind="dot_sparse", inputs=args, attrs=attrs)
    nodes = tuple(replacement if n.name == p.node else n for n in graph.nodes)
    constants = graph.constants
    if p.weight not in graph.outputs and graph.uses[p.weight] == (p.node,):
        constants = tuple(c for c in constants if c.name != p.weight)
    constants += (Constant(left, packed.values), Constant(tags, packed.masks))
    return replace(graph, constants=constants, nodes=nodes)


@dataclass(frozen=True, slots=True)
class Conversion:
    """A checked replacement plus the live graph and its actual constant storage."""

    projection: Projection
    packed: Packed
    mode: str
    fit: Fit | None = None
    graph: Graph = field(init=False)

    def __post_init__(self):
        if type(self.projection) is not Projection or type(self.packed) is not Packed:
            raise InvalidIR("expected a projection and compressed operands")
        expected = self.projection.matrix.type
        if self.packed.geometry.source.relayout(expected.layout) != expected:
            raise InvalidIR("compressed operands do not match this projection")
        if self.mode not in ("fixed", "calibrated", *(m.value for m in Mode)):
            raise InvalidIR("unknown compression mode")
        if self.mode == "calibrated":
            if (type(self.fit) is not Fit or self.fit.packed != self.packed
                    or self.fit.source_sha256 != self.projection.matrix.digest()):
                raise InvalidIR("calibration result does not match this projection")
        elif self.fit is not None:
            raise InvalidIR("only a calibrated projection takes a fit")
        if self.mode == "exact" and self.packed.unpack(layout=expected.layout) != self.projection.matrix:
            raise InvalidIR("exact conversion must preserve all weight bits")
        object.__setattr__(self, "graph", _rewrite(self.projection, self.packed))

    @property
    def bytes_saved(self):
        live = self.projection.graph.reachable()
        initial = sum(c.type.nbytes for c in self.projection.graph.constants if c.name in live)
        return initial-sum(c.type.nbytes for c in self.graph.constants)

    def describe(self):
        node = self.graph.values[self.projection.node]
        return {
            "projection": self.projection.describe(), "mode": self.mode,
            "converted_sha256": fingerprint(self.graph), "packed": self.packed.describe(),
            "values": node.inputs[0], "masks": node.inputs[1],
            "weight_retained": self.projection.weight in self.graph.values,
            "constant_bytes_saved": self.bytes_saved,
            "calibration": self.fit.describe() if self.fit is not None else None,
        }
