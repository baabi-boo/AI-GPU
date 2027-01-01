# SPDX-License-Identifier: Apache-2.0
"""Checked, single-result pointwise FP32 blocks of local SSA values."""

from __future__ import annotations

from dataclasses import dataclass

from .attributes import AttrReader, freeze
from .types import DType, InvalidIR, TensorType, broadcast_shape, integer


MAX_INPUTS = 8
MAX_OPERATIONS = 32
UNARY = ("neg", "abs", "square", "sqrt")
BINARY = ("add", "sub", "mul", "div")
# This tuple fixes opcode numbers in the portable TensorIR interchange.
OPERATIONS = (*UNARY, *BINARY)


@dataclass(frozen=True, slots=True)
class Scalar:
    """An operation that consumes one or two earlier values at the same output coordinate."""

    op: str
    sources: tuple[int, ...]

    def __post_init__(self):
        if type(self.op) is not str or self.op not in OPERATIONS:
            raise InvalidIR("unknown local FP32 opcode")
        n = 1 if self.op in UNARY else 2
        if type(self.sources) not in (tuple, list) or len(self.sources) != n:
            raise InvalidIR(f"{self.op} expects {n} operands")
        sources = tuple(integer(k, "value index", 0, MAX_INPUTS+MAX_OPERATIONS-1)
                        for k in self.sources)
        object.__setattr__(self, "sources", sources)

    @classmethod
    def parse(cls, entry):
        if type(entry) not in (list, tuple) or not entry:
            raise InvalidIR("expected an operation and local operand indices")
        return cls(entry[0], entry[1:])

    def encode(self):
        return (OPERATIONS.index(self.op), *self.sources)


@dataclass(frozen=True, slots=True)
class Formula:
    """Inputs occupy [0, arity). Instruction i defines arity+i. Return the final value."""

    arity: int
    steps: tuple[Scalar, ...]

    def __post_init__(self):
        integer(self.arity, "input count", 1, MAX_INPUTS)
        if (type(self.steps) not in (tuple, list) or not 1 <= len(self.steps) <= MAX_OPERATIONS
                or not all(type(op) is Scalar for op in self.steps)):
            raise InvalidIR("expected a bounded nonempty list of scalar operations")
        used = set()
        for result, step in enumerate(self.steps, self.arity):
            if any(source >= result for source in step.sources):
                raise InvalidIR(f"local value {result} uses an unavailable operand")
            used.update(step.sources)
        count = self.arity+len(self.steps)-1
        if len(used) != count:
            raise InvalidIR(f"unused local definition(s) {sorted(set(range(count))-used)}")
        object.__setattr__(self, "steps", tuple(self.steps))

    @classmethod
    def build(cls, arity, code):
        """Declare operations as (name, source index, ...) sequences."""
        if type(code) not in (list, tuple) or len(code) > MAX_OPERATIONS:
            raise InvalidIR("too many scalar operations")
        return cls(arity, tuple(Scalar.parse(entry) for entry in code))

    @classmethod
    def read(cls, arity, attrs):
        n = integer(len(attrs.pending), "scalar instruction count", 1, MAX_OPERATIONS)
        items = []
        for i in range(n):
            record = attrs.dims(f"s{i:02d}", minimum=0, maximum=MAX_INPUTS+MAX_OPERATIONS-1)
            if not record or record[0] >= len(OPERATIONS):
                raise InvalidIR(f"invalid scalar opcode at step {i}")
            items.append(Scalar(OPERATIONS[record[0]], record[1:]))
        return cls(arity, tuple(items))

    @classmethod
    def from_node(cls, node):
        if node.kind != "scalar_map":
            raise InvalidIR("expected a scalar_map operation")
        reader = AttrReader(freeze(node.attrs))
        result = cls.read(len(node.inputs), reader)
        reader.finish()
        return result

    @property
    def attributes(self):
        return {f"s{i:02d}": step.encode() for i, step in enumerate(self.steps)}

    def types(self, inputs):
        if (type(inputs) not in (tuple, list) or len(inputs) != self.arity
                or not all(type(t) is TensorType and t.dtype == DType.FP32 for t in inputs)):
            raise InvalidIR("expected one FP32 tensor per argument")
        values = list(inputs)
        for step in self.steps:
            x = values[step.sources[0]]
            if step.op in UNARY:
                values.append(x)
            else:
                shape = broadcast_shape(x.shape, values[step.sources[1]].shape)
                values.append(TensorType(shape, DType.FP32))
        return tuple(values)

    def append(self, builder, *args, name=None):
        if len(args) != self.arity:
            raise InvalidIR("scalar_map operand count differs from the declared arity")
        return builder.op("scalar_map", *args, name=name, **self.attributes)

    def expand(self, builder, *args, name=None):
        """Emit the unfused expression for optimization, differentiation or comparison."""
        self.types(tuple(builder.type(arg) for arg in args))
        items = list(args)
        for i, step in enumerate(self.steps):
            output = name if i == len(self.steps)-1 else None
            inputs = tuple(items[k] for k in step.sources)
            items.append(builder.op(step.op, *inputs, name=output))
        return items[-1]

    def describe(self):
        return {
            "arity": self.arity,
            "operations": [
                {"result": i, "op": op.op, "sources": op.sources} for i, op in enumerate(self.steps, self.arity)
            ],
        }


def infer(inputs, attrs):
    return Formula.read(len(inputs), attrs).types(inputs)[-1]
