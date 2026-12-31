# SPDX-License-Identifier: Apache-2.0
"""Kernel source primitives. Expressions are built from compiler data only."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import math
import struct

from ..ir import DType, InvalidIR, Tensor, TensorType
from ..ir.types import integer
from .plan import Plan, Stage


Coordinates = tuple[str, ...]


def fp32(value: float) -> str:
    # Exact binary32 literal, preserving signed zero and subnormals.
    bits, = struct.unpack("<I", struct.pack("<f", value))
    return f"as_float(0x{bits:08x}u)"


def raw_literal(value, dtype: DType) -> str:
    scalar = Tensor.splat(TensorType((), dtype), value)
    return f"{int.from_bytes(scalar.data, 'little')}u"


def literal(value, dtype: DType) -> str:
    if dtype.floating:
        return fp32(value)
    if dtype.integral:
        return f"int64_t({integer(value, 'kernel constant', *dtype.bounds)})"
    if type(value) is not bool:
        raise InvalidIR("expected a boolean kernel constant")
    return "true" if value else "false"


def calculation_type(dtype: DType) -> str:
    if dtype.floating:
        return "float"
    if dtype.integral:
        return "int64_t"
    return "bool"


def coordinates(shape: tuple[int, ...], variable: str = "item") -> Coordinates:
    """Unflatten a logical row-major ordinal, eliding invariant components."""
    result = []
    stride = 1
    for axis in reversed(range(len(shape))):
        extent = shape[axis]
        if extent == 1:
            result.append("0u")
        else:
            quotient = f"({variable})" if stride == 1 else f"(({variable}) / {stride}u)"
            result.append(quotient if axis == 0 else f"({quotient} % {extent}u)")
        stride *= extent
    return tuple(reversed(result))


def replace_axis(values: Coordinates, axis: int, replacement: str) -> Coordinates:
    return (*values[:axis], replacement, *values[axis + 1:])


def axis_coordinates(shape: tuple[int, ...], axis: int, index: str) -> Coordinates:
    """Expand a group index over all axes except a scan/reduction axis."""
    outer = coordinates(shape[:axis] + shape[axis + 1:])
    return (*outer[:axis], index, *outer[axis:])


def scalar_offset(index: Coordinates, strides: tuple[int, ...]) -> str:
    if len(index) != len(strides):
        raise InvalidIR("kernel coordinate rank mismatch")
    terms = []
    for component, scale in zip(index, strides):
        if component == "0u" or scale == 0:
            continue
        if scale == 1:
            terms.append(f"({component})")
        else:
            terms.append(f"({component}) * {scale}u")
    return " + ".join(terms) or "0u"


def dimensions_product(shape: tuple[int, ...]) -> int:
    count = math.prod(shape)
    return integer(count, "kernel loop bound", 1, (1 << 32) - 1)


def _storage(dtype: DType, raw: bool) -> str:
    if raw:
        return f"uint{dtype.bits}_t"
    return {
        DType.BOOL: "uint8_t",
        DType.I8: "int8_t",
        DType.U8: "uint8_t",
        DType.I32: "int32_t",
        DType.FP16: "uint16_t",
        DType.BF16: "uint16_t",
        DType.FP32: "float",
    }[dtype]


def _widen(value: str, dtype: DType) -> str:
    if dtype == DType.FP16:
        return f"from_fp16({value})"
    if dtype == DType.BF16:
        return f"from_bf16({value})"
    if dtype == DType.BOOL:
        return f"({value} != 0)"
    if dtype.integral:
        return f"int64_t({value})"
    return value


def constrain(value: str, dtype: DType) -> str:
    lower, upper = dtype.bounds
    return f"checked({value}, {lower}, {upper}, done, item)"


def _narrow(value: str, dtype: DType) -> str:
    if dtype == DType.FP16:
        return f"to_fp16({value})"
    if dtype == DType.BF16:
        return f"to_bf16({value})"
    if dtype.integral:
        return constrain(value, dtype)
    return value


@dataclass(frozen=True, slots=True)
class Address:
    spec: TensorType
    offset: int

    @property
    def pointer(self) -> str:
        return f"arena + {self.offset}u" if self.offset else "arena"

    def element(self, index: Coordinates, broadcast: tuple[int, ...] | None = None) -> str:
        if broadcast is not None:
            strides = self.spec.broadcast_strides(broadcast)
        else:
            strides = self.spec.strides
        return scalar_offset(index, strides)

    def read(self, index: Coordinates, *, broadcast: tuple[int, ...] | None = None,
             raw: bool = False) -> str:
        dtype = self.spec.dtype
        offset = self.element(index, broadcast)
        storage = _storage(dtype, raw)
        value = f"read<{storage}>({self.pointer}, {offset})"
        return value if raw else _widen(value, dtype)

    def write(self, index: Coordinates, value: str, *, raw: bool = False) -> str:
        dtype = self.spec.dtype
        offset = self.element(index)
        storage = _storage(dtype, raw)
        expression = value if raw else _narrow(value, dtype)
        return f"write<{storage}>({self.pointer}, {offset}, {expression});"


class Kernel:
    """A checked operation, its arena bindings and a single device entry."""

    def __init__(self, plan: Plan, stage: Stage):
        self.plan = plan
        self.stage = stage
        self.node = stage.operation
        self.opts = self.node.options
        self.kind = self.node.kind
        self.spec = self.node.type
        self.shape = self.spec.shape
        self.dtype = self.spec.dtype
        self.index = coordinates(self.shape)
        self.values = tuple(self.address(name) for name in self.node.inputs)
        self.target = self.address(self.node.name)
        self.lines = []
        self.indent = 0

    def address(self, name: str) -> Address:
        slot = self.plan.scheduled.plan.storage[name]
        return Address(self.plan.graph.types[name], slot.offset)

    def line(self, text: str):
        self.lines.append("  " * self.indent + text)

    def let(self, name: str, expression: str):
        self.line(f"const auto {name} = {expression};")

    @contextmanager
    def scope(self, header: str):
        self.line(header + " {")
        self.indent += 1
        try:
            yield
        finally:
            self.indent -= 1
            self.line("}")

    def loop(self, name: str, bound: int):
        integer(bound, "loop bound", 1, (1 << 32) - 1)
        return self.scope(f"for (uint32_t {name} = 0; {name} < {bound}u; ++{name})")

    def read(self, source: int, *, raw: bool = False) -> str:
        """Load an element with the operation output's broadcast coordinates."""
        return self.values[source].read(self.index, broadcast=self.shape, raw=raw)

    def store(self, expression: str, index: Coordinates | None = None, *, raw: bool = False):
        self.line(self.target.write(self.index if index is None else index, expression, raw=raw))

    @contextmanager
    def entry(self):
        stage = self.stage
        with self.scope(f"__kernel void {stage.symbol}(Arguments* __UNIFORM__ args)"):
            self.let("tid", "thread()")
            self.line("auto* arena = reinterpret_cast<uint8_t*>(args->arena);")
            self.line(f"Completion done{{{stage.ordinal}u, Fault::none, 0, 0}};")
            with self.scope(f"for (uint32_t item = tid; item < {stage.items}u; item += {stage.threads}u)"):
                self.line("++done.work;")
                yield
            self.line("record(args, tid, done);")

    def source(self) -> str:
        if self.indent or not self.lines:
            raise InvalidIR("device entry is not closed")
        return "\n".join(self.lines) + "\n"
