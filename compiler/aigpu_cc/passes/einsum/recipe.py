# SPDX-License-Identifier: Apache-2.0
"""Cost exactly the same local TensorIR recipes that the selected tree will emit."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum

from ...ir import Builder, DType, InvalidIR, TensorType, infer
from ...ir.attributes import Attributes
from ...ir.codec import type_record
from ...ir.neural import matrix_dimensions

from .equation import Term


class Precision(str, Enum):
    """Product operands for GEMMs. All reductions and final outputs are FP32."""

    AUTO = "auto"
    FP32 = "fp32"
    FP16 = "fp16"
    BF16 = "bf16"

    def choose(self, a: DType, b: DType):
        if self == Precision.AUTO:
            return a if a == b else DType.FP32
        return DType(self.value)


@dataclass(frozen=True, slots=True)
class Action:
    """Operand numbers are local: parameters first, then preceding definitions."""

    kind: str
    inputs: tuple[int, ...]
    type: TensorType
    attrs: Attributes

    def flops(self, values):
        if self.kind == "matmul":
            a, b = (values[i] for i in self.inputs)
            args = dict(self.attrs)
            _, _, inner, _ = matrix_dimensions(a, b, args["transpose_a"], args["transpose_b"])
            return 2*inner*self.type.numel
        if self.kind == "mul":
            return self.type.numel
        if self.kind == "sum":
            return values[self.inputs[0]].numel
        return 0

    def describe(self):
        return {
            "op": self.kind, "inputs": self.inputs,
            "attrs": dict(self.attrs), "output": type_record(self.type),
        }


@dataclass(frozen=True, slots=True)
class Cost:
    """Conservative payload lifetimes for straight-line, fully materialized SSA."""

    flops: int
    traffic: int
    peak: int
    largest: int
    retained: int
    nodes: int

    def follow(self, second: Cost, operator: Cost) -> Cost:
        """Run independent children in this order and immediately consume their results."""
        return Cost(
            self.flops+second.flops+operator.flops,
            self.traffic+second.traffic+operator.traffic,
            max(self.peak, self.retained+second.peak, operator.peak),
            max(self.largest, second.largest, operator.largest),
            operator.retained,
            self.nodes+second.nodes+operator.nodes,
        )

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Matrix:
    """GEMM coordinates before any optional transpose or batch flattening."""

    batch: tuple[str, ...]
    rows: tuple[str, ...]
    columns: tuple[str, ...]
    inner: tuple[str, ...]
    b: int
    m: int
    n: int
    k: int
    dtype: DType

    def describe(self):
        return {**asdict(self), "dtype": self.dtype.value}


@dataclass(frozen=True, slots=True)
class Recipe:
    """Validated actions for one operand or one binary contraction."""

    arguments: tuple[TensorType, ...]
    actions: tuple[Action, ...]
    output: Term
    reduced: tuple[str, ...]
    matrix: Matrix | None
    cost: Cost

    def emit(self, builder: Builder, names: tuple[str, ...]):
        if tuple(builder.type(name) for name in names) != self.arguments:
            raise InvalidIR("internal contraction recipe argument type mismatch")
        values = list(names)
        for op in self.actions:
            args = (values[i] for i in op.inputs)
            values.append(builder.op(op.kind, *args, **dict(op.attrs)))
        if builder.type(values[-1]) != self.output.type:
            raise InvalidIR("internal contraction recipe result mismatch")
        return values[-1]

    def describe(self, *, details=False):
        result = {
            "output": self.output.describe(),
            "reduced": self.reduced,
            "local": self.cost.describe(),
            "matrix": self.matrix.describe() if self.matrix else None,
        }
        if details:
            result["parameters"] = [type_record(spec) for spec in self.arguments]
            result["actions"] = [op.describe() for op in self.actions]
        return result


def _price(values, owned, actions):
    """Compute bytes live while producing each local operation, before freeing inputs."""
    arity = len(owned)
    final = [-1]*len(values)
    for index, op in enumerate(actions, start=arity):
        for source in op.inputs:
            final[source] = index
    live = sum(spec.nbytes for spec, retain in zip(values, owned) if retain)
    peak = live
    flops = traffic = largest = 0
    for index, op in enumerate(actions, start=arity):
        size = op.type.nbytes
        largest = max(largest, size)
        live += size
        peak = max(peak, live)
        flops += op.flops(values)
        traffic += size+sum(values[i].nbytes for i in op.inputs)
        for source in set(op.inputs):
            if final[source] == index and (source >= arity or owned[source]):
                live -= values[source].nbytes
    if live != (values[-1].nbytes if actions else 0):
        raise InvalidIR("internal contraction recipe contains an unused definition")
    return Cost(flops, traffic, peak, largest, live, len(actions))


class Writer:
    """Type check without materializing a Graph for every explored split."""

    def __init__(self, *args):
        self.values = list(args)
        self.actions = []

    def apply(self, kind, *arguments, **options):
        spec, attrs = infer(kind, tuple(self.values[i] for i in arguments), options)
        self.actions.append(Action(kind, arguments, spec, attrs))
        self.values.append(spec)
        return len(self.values)-1

    def cast(self, key, dtype):
        if self.values[key].dtype == dtype:
            return key
        return self.apply("cast", key, dtype=dtype.value)

    def broadcast(self, key, shape):
        if self.values[key].shape == shape:
            return key
        return self.apply("broadcast", key, shape=shape)

    def reshape(self, key, shape):
        if self.values[key].shape == shape:
            return key
        return self.apply("reshape", key, shape=shape)

    def transpose(self, key, axes):
        if axes == tuple(range(len(axes))):
            return key
        return self.apply("transpose", key, axes=axes)

    def order(self, key, source, destination):
        if len(source) != len(destination) or set(source) != set(destination):
            raise InvalidIR("internal contraction label permutation mismatch")
        return self.transpose(key, tuple(source.index(label) for label in destination))

    def finish(self, key, owned, labels, reduced, matrix=None):
        if key != len(self.values)-1:
            raise InvalidIR("internal contraction recipe does not end with its result")
        args = tuple(self.values[:len(owned)])
        output = Term(labels, self.values[key])
        cost = _price(self.values, owned, self.actions)
        return Recipe(args, tuple(self.actions), output, reduced, matrix, cost)
