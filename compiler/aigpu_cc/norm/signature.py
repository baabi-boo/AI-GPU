# SPDX-License-Identifier: Apache-2.0
"""Typed contract for one normalization, including its residual and output codec."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from functools import cached_property
import math

from ..ir import DType, Graph, InvalidIR, Node, Tensor, TensorType
from ..ir.attributes import AttrReader
from ..ir.neural import normalization, quantized
from ..ir.shape import check_arity, same_dtype
from ..ir.types import broadcast_shape, integer
from ..lowp.formats import Format
from ..lowp.geometry import Blocks


class Algorithm(str, Enum):
    """Arithmetic order is a semantic choice, independent of scratch placement."""

    ORDERED = "ordered"
    TREE = "tree"
    WIDE = "wide"

    @classmethod
    def parse(cls, value):
        try:
            return cls(value)
        except (TypeError, ValueError) as exc:
            raise InvalidIR("expected ordered, tree or wide normalization") from exc


class Output(str, Enum):
    FLOAT = "float"
    INTEGER = "integer"
    FIXED = "fixed"
    DYNAMIC = "dynamic"

    @property
    def packed(self):
        return self in (Output.FIXED, Output.DYNAMIC)


def check_segments(segments):
    integer(segments, "warps per normalization row", 1, 8)
    if segments & (segments-1):
        raise InvalidIR("normalization warps must be a power of two")
    return segments


@dataclass(frozen=True, slots=True)
class Bundle:
    """Two disjoint aligned planes within a single byte vector.

    The leading plane contains packed values. The second contains the
    learned-at-runtime scales. Padding always contains zero, even when
    the bundle is exposed directly as a graph result.
    """

    blocks: Blocks
    alignment: int = 64

    def __post_init__(self):
        if type(self.blocks) is not Blocks or self.blocks.axis != len(self.blocks.shape)-1:
            raise InvalidIR("fused normalization packs the last axis")
        integer(self.alignment, "plane alignment", 4, 1 << 20)
        if self.alignment & (self.alignment-1):
            raise InvalidIR("plane alignment must be a power of two")
        # Both planes must fit in one legal SSA value.
        self.type

    @property
    def scale_offset(self):
        size = self.blocks.values.nbytes
        return (size+self.alignment-1) & -self.alignment

    @property
    def padding(self):
        return self.scale_offset-self.blocks.values.nbytes

    @property
    def type(self):
        return TensorType((self.scale_offset+self.blocks.scales.nbytes,), DType.U8)

    def combine(self, values: Tensor, scales: Tensor) -> Tensor:
        if type(values) is not Tensor or values.type != self.blocks.values:
            raise InvalidIR("expected contiguous packed values in the normalization bundle")
        if type(scales) is not Tensor or scales.type != self.blocks.scales:
            raise InvalidIR("expected contiguous scales in the normalization bundle")
        return Tensor(self.type, values.data+bytes(self.padding)+scales.data)

    def split(self, data: Tensor):
        if type(data) is not Tensor or data.type != self.type:
            raise InvalidIR("normalization bundle does not match its planes")
        end = self.blocks.values.nbytes
        if any(data.data[end:self.scale_offset]):
            raise InvalidIR("normalization bundle contains nonzero alignment padding")
        return (Tensor(self.blocks.values, data.data[:end]),
                Tensor(self.blocks.scales, data.data[self.scale_offset:]))

    def describe(self):
        return {
            "alignment": self.alignment,
            "value_bytes": self.blocks.values.nbytes,
            "scale_bytes": self.blocks.scales.nbytes,
            "scale_offset": self.scale_offset,
            "padding_bytes": self.padding,
            "bundle_bytes": self.type.nbytes,
        }


def _source(inputs):
    if len(inputs) == 1:
        return inputs[0]
    dtype = same_dtype(inputs)
    return TensorType(broadcast_shape(*(spec.shape for spec in inputs)), dtype)


def infer(inputs: tuple[TensorType, ...], attrs: AttrReader):
    mode = attrs.option("mode", ("rms_norm", "layer_norm"))
    residual = attrs.flag("residual")
    affine = attrs.int("affine", 0, 2 if mode == "layer_norm" else 1, 0)
    output = Output(attrs.option("output", tuple(o.value for o in Output), Output.FLOAT.value))
    attrs.option("algorithm", tuple(a.value for a in Algorithm), Algorithm.ORDERED.value)
    check_segments(attrs.int("warps", 1, 8, 1))
    start = 1+residual
    stop = start+affine
    extras = {Output.FLOAT: (0, 0), Output.INTEGER: (1, 2),
              Output.FIXED: (1, 1), Output.DYNAMIC: (0, 0)}
    low, high = extras[output]
    check_arity(inputs, stop+low, stop+high)
    source = _source(inputs[:start])
    result = normalization(mode, (source, *inputs[start:stop]), attrs)
    if output is Output.FLOAT:
        return result
    if output is Output.INTEGER:
        return quantized("quantize", (result, *inputs[stop:]), attrs)
    blocks = Blocks(result.shape, attrs.option("format", tuple(f.value for f in Format)))
    if output is Output.FIXED:
        blocks.check_scales(inputs[stop])
        return blocks.values
    return Bundle(blocks, attrs.int("alignment", 4, 1 << 20, 64)).type


@dataclass(frozen=True)
class Problem:
    operation: Node
    inputs: tuple[TensorType, ...]

    def __post_init__(self):
        node = self.operation
        if type(node) is not Node or node.kind != "normalize_apply":
            raise InvalidIR("expected a fused normalization operation")
        if type(self.inputs) is not tuple or len(self.inputs) != len(node.inputs):
            raise InvalidIR("normalization argument count mismatch")
        types = dict(zip(node.inputs, self.inputs))
        if any(type(t) is not TensorType or t != types[k] for k, t in zip(node.inputs, self.inputs)):
            raise InvalidIR("inconsistent normalization operand type")
        if node.checked(types) != node:
            raise InvalidIR("normalization attributes are not canonical")

    @classmethod
    def from_graph(cls, graph: Graph, name: str):
        if type(graph) is not Graph or type(name) is not str or type(graph.values.get(name)) is not Node:
            raise InvalidIR("unknown fused normalization program")
        node = graph.values[name]
        return cls(node, tuple(graph.types[k] for k in node.inputs))

    @property
    def residual(self):
        return self.operation.options["residual"]

    @property
    def affine(self):
        return self.operation.options["affine"]

    @property
    def first_parameter(self):
        return 1+int(self.residual)

    @property
    def first_scale(self):
        return self.first_parameter+self.affine

    @property
    def parameters(self):
        return self.inputs[self.first_parameter:self.first_scale]

    @property
    def quantizers(self):
        return self.inputs[self.first_scale:]

    @property
    def mode(self):
        return self.operation.options["mode"]

    @property
    def center(self):
        return self.mode == "layer_norm"

    @property
    def epsilon(self):
        return self.operation.options["epsilon"]

    @property
    def algorithm(self):
        return Algorithm(self.operation.options["algorithm"])

    @property
    def warps(self):
        return self.operation.options["warps"]

    @property
    def output(self):
        return Output(self.operation.options["output"])

    @cached_property
    def source(self):
        return _source(self.inputs[:self.first_parameter])

    @property
    def axis(self):
        return self.operation.options["axis"]

    @property
    def prefix(self):
        return self.source.shape[:self.axis]

    @property
    def suffix(self):
        return self.source.shape[self.axis:]

    @property
    def rows(self):
        return math.prod(self.prefix)

    @property
    def width(self):
        return math.prod(self.suffix)

    @property
    def lines(self):
        """Independently packed feature vectors per normalization row."""
        return math.prod(self.suffix[:-1])

    @cached_property
    def blocks(self):
        if self.output.packed:
            return Blocks(self.source.shape, self.operation.options["format"])
        return None

    @cached_property
    def bundle(self):
        if self.output is Output.DYNAMIC:
            return Bundle(self.blocks, self.operation.options["alignment"])
        return None

    def describe(self):
        return {
            "operation": self.operation.name,
            "source": list(self.source.shape),
            "source_dtype": self.source.dtype.value,
            "result": list(self.operation.type.shape),
            "result_dtype": self.operation.type.dtype.value,
            "rows": self.rows, "features": self.width, "lines_per_row": self.lines,
            "blocks": self.blocks.describe() if self.blocks else None,
            "bundle": self.bundle.describe() if self.bundle else None,
            **self.operation.options,
        }
