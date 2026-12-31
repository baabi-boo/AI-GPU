# SPDX-License-Identifier: Apache-2.0
"""TensorIR inference and address mapping for a structured sparse contraction."""

from __future__ import annotations

from dataclasses import dataclass, field
import math

from ..ir import DType, InvalidIR, Node, Tensor, TensorType
from ..ir.attributes import AttrReader
from ..ir.neural import epilogue
from ..ir.shape import broadcast_into, check_arity
from ..ir.types import broadcast_shape, integer
from ..mx.problem import expand_batch, ordinal
from ..rv64x.matrix import MatrixType
from .geometry import Geometry
from .instruction import Instruction


def infer(inputs: tuple[TensorType, ...], attrs: AttrReader) -> TensorType:
    check_arity(inputs, 3, 4)
    values, masks, b = inputs[:3]
    if b.rank < 2 or b.dtype != values.dtype:
        raise InvalidIR("right operand must be a matrix with the same dtype as compressed values")
    k, n = b.shape[-2:]
    if attrs.flag("transpose_b"):
        k, n = n, k
    geometry = Geometry.checked(values, masks, k)
    m = values.shape[-2]
    batch = broadcast_shape(values.shape[:-2], b.shape[:-2])
    axes = (n, m) if attrs.flag("transpose_out") else (m, n)
    result = TensorType((*batch, *axes), b.dtype.accumulator)
    if b.dtype.integral:
        bound = max(abs(v) for v in b.dtype.bounds)**2
        if geometry.width*bound > DType.I32.bounds[1]:
            raise InvalidIR("sparse product may exceed signed 32-bit accumulation range")
    if len(inputs) == 4:
        bias = inputs[3]
        if bias.dtype != result.dtype:
            raise InvalidIR("sparse bias must have the accumulation dtype")
        broadcast_into(bias, result.shape)
    epilogue(attrs, result.dtype)
    return result


@dataclass(frozen=True, slots=True)
class Problem:
    """Multiply compressed A by dense B, optionally transposing the result before bias."""

    operation: Node
    inputs: tuple[TensorType, ...]
    geometry: Geometry = field(init=False)
    instruction: Instruction = field(init=False)

    def __post_init__(self):
        op = self.operation
        if type(op) is not Node or op.kind != "dot_sparse":
            raise InvalidIR("expected a dot_sparse operation")
        if (type(self.inputs) is not tuple or len(self.inputs) != len(op.inputs)
                or any(type(s) is not TensorType for s in self.inputs)):
            raise InvalidIR("sparse product input types and arity disagree")
        arguments = dict(zip(op.inputs, self.inputs))
        if tuple(arguments[key] for key in op.inputs) != self.inputs or op.checked(arguments) != op:
            raise InvalidIR("expected canonical sparse product types and attributes")
        geometry = Geometry.checked(*self.inputs[:2], self.k)
        object.__setattr__(self, "geometry", geometry)
        object.__setattr__(self, "instruction", Instruction(MatrixType.from_dtype(self.inputs[0].dtype)))

    @property
    def transpose_b(self):
        return self.operation.options["transpose_b"]

    @property
    def transpose_out(self):
        return self.operation.options["transpose_out"]

    @property
    def activation(self):
        return self.operation.options["activation"]

    @property
    def kind(self):
        return self.instruction.kind

    @property
    def batch(self):
        return self.operation.type.shape[:-2]

    @property
    def batch_axes(self):
        return tuple(f"b{i}" for i in range(len(self.batch)))

    @property
    def batches(self):
        return math.prod(self.batch)

    @property
    def m(self):
        return self.inputs[0].shape[-2]

    @property
    def n(self):
        return self.inputs[2].shape[-2 if self.transpose_b else -1]

    @property
    def k(self):
        return self.inputs[2].shape[-1 if self.transpose_b else -2]

    @property
    def bias(self):
        return self.inputs[3] if len(self.inputs) == 4 else None

    @property
    def products(self):
        return self.operation.type.numel*self.geometry.width

    @property
    def work(self):
        return self.products*3 + self.inputs[1].numel + self.operation.type.numel*(1+(self.bias is not None))

    def output(self, batch, row, column):
        integer(row, "sparse row", 0, self.m-1)
        integer(column, "sparse column", 0, self.n-1)
        outer = expand_batch(batch, self.batch)
        return (*outer, column, row) if self.transpose_out else (*outer, row, column)

    def cell(self, coordinates):
        if type(coordinates) is not tuple:
            raise InvalidIR("expected an output coordinate tuple")
        self.operation.type.byte_offset(coordinates)
        row, column = coordinates[-2:]
        if self.transpose_out:
            row, column = column, row
        return ordinal(coordinates[:-2], self.batch), row, column

    def source(self, port, batch, line, offset):
        """Address left values, masks or right values in logical line order."""
        spec = self.inputs[integer(port, "sparse source", 0, 2)]
        outer = expand_batch(batch, self.batch)
        axes = spec.shape[:-2]
        point = tuple(0 if n == 1 else i for i, n in zip(outer[len(outer)-len(axes):], axes))
        position = (offset, line) if port == 2 and not self.transpose_b else (line, offset)
        result = (*point, *position)
        spec.byte_offset(result)
        return result

    def whole_words(self, port: int):
        """Whether each aligned K word can use one 32-bit memory access."""
        integer(port, "sparse input port", 0, 2)
        if port == 1:
            raise InvalidIR("sparse masks are byte-addressed")
        t = self.inputs[port]
        axis = t.rank - (2 if port == 2 and not self.transpose_b else 1)
        return t.strides[axis] == 1 and t.shape[axis] % self.kind.packing == 0

    def check(self, args):
        if (type(args) is not tuple or any(type(t) is not Tensor for t in args)
                or tuple(t.type for t in args) != self.inputs):
            raise InvalidIR("sparse operand types do not match the program")
        by_name = dict(zip(self.operation.inputs, args))
        if any(by_name[n] != t for n, t in zip(self.operation.inputs, args)):
            raise InvalidIR("aliased sparse operands must be equal")

    def describe(self):
        return {
            "name": self.operation.name, **self.operation.options, "batch": self.batch,
            "m": self.m, "n": self.n, "k": self.k, "compression": self.geometry.describe(),
            "operands": [{"name": name, "type": str(t)}
                         for name, t in zip(self.operation.inputs, self.inputs)],
            "result": str(self.operation.type), "dense_products": self.operation.type.numel*self.k,
            "selected_products": self.products, "reference_work": self.work,
        }
