# SPDX-License-Identifier: Apache-2.0
"""Typed TensorIR emission with one independent leading batch axis for SPMD programs."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from aigpu_cc import Builder, DType, Graph, Layout, Tensor, TensorType
from aigpu_cc.ir.types import broadcast_shape

from .contracts import Budget, LanguageError, dtype, require
from .index import Index
from .signature import Kind, Signature


@dataclass(frozen=True, slots=True)
class Value:
    """A language block. The leading TensorIR axis is deliberately absent from shape."""

    name: str
    dtype: DType
    shape: tuple[int, ...]

    @property
    def ndim(self) -> int:
        return len(self.shape)

    @property
    def numel(self) -> int:
        return math.prod(self.shape)


def kind_of(value) -> DType:
    if type(value) in (Value, Index):
        return value.dtype
    if type(value) is float:
        return DType.FP32
    if type(value) is int:
        return DType.I32
    if type(value) is bool:
        return DType.BOOL
    raise LanguageError(f"expected scalar or block, got {type(value).__name__}")


def shape_of(value) -> tuple[int, ...]:
    if type(value) in (Value, Index):
        return value.shape
    kind_of(value)
    return ()


def promote(left, right, *, arithmetic=False) -> DType:
    """Integer arithmetic widens. Mixed floating formats use FP32."""
    a, b = kind_of(left), kind_of(right)
    if a is DType.BOOL or b is DType.BOOL:
        require(a == b and not arithmetic, "boolean and numeric operands cannot be mixed")
        return DType.BOOL
    if a == b:
        return DType.I32 if arithmetic and a.integral else a
    if a.floating or b.floating:
        return DType.FP32
    return DType.I32


class Emitter:
    def __init__(self, name: str, signature: Signature, budget: Budget):
        self.graph = Builder(name)
        self.budget = budget
        self.programs = budget.grid.size
        self.constants = {}
        self._shapes = {}
        for arg in signature.runtime:
            self.budget.take("definitions")
            self.graph.input(arg.name, arg.spec)
        self.signature = signature

    def type(self, name: str) -> TensorType:
        return self.graph.type(name)

    def operation(self, op: str, *names: str, **attrs) -> str:
        self.budget.take("definitions")
        name = self.graph.op(op, *names, **attrs)
        self.budget.check("tensor_elements", self.type(name).numel)
        return name

    def reshape(self, name: str, shape: tuple[int, ...]) -> str:
        if self.type(name).shape == shape:
            return name
        key = (name, shape)
        if key not in self._shapes:
            self._shapes[key] = self.operation("reshape", name, shape=shape)
        return self._shapes[key]

    def broadcast(self, name: str, shape: tuple[int, ...]) -> str:
        if self.type(name).shape == shape:
            return name
        return self.operation("broadcast", name, shape=shape)

    def constant(self, tensor: Tensor) -> str:
        if tensor in self.constants:
            return self.constants[tensor]
        self.budget.check("tensor_elements", tensor.type.numel)
        self.budget.take("constant_bytes", tensor.type.nbytes)
        self.budget.take("definitions")
        name = self.graph.constant(self.graph.fresh("literal"), tensor)
        self.constants[tensor] = name
        return name

    def array(self, value: np.ndarray) -> str:
        require(value.dtype.kind in "bi", "index tables require boolean or signed integer storage")
        spec = TensorType(value.shape, DType.BOOL if value.dtype.kind == "b" else DType.I32)
        self.budget.check("tensor_elements", spec.numel)
        return self.constant(Tensor.from_array(value, spec))

    def value(self, name: str) -> Value:
        spec = self.type(name)
        require(spec.rank > 0 and spec.shape[0] == self.programs, "missing SPMD program axis")
        shape = spec.shape[1:]
        self.budget.block(shape)
        return Value(name, spec.dtype, shape)

    def cast(self, source: Value, target: DType, *, saturate: bool = False) -> Value:
        dtype(target)
        if not target.integral:
            require(not saturate, "only integer conversions can saturate")
        if source.dtype == target:
            return source
        opts = {"saturate": saturate} if target.integral else {}
        return self.value(self.operation("cast", source.name, dtype=target.value, **opts))

    def as_value(self, arg, target: DType | None = None) -> Value:
        if type(arg) is Value:
            result = arg
        elif type(arg) is Index:
            if arg.programs != self.programs:
                raise LanguageError("index belongs to another launch grid")
            result = self.value(self.array(arg.data))
        else:
            scalar = Tensor.from_array(arg, dtype=kind_of(arg))
            name = self.constant(scalar)
            result = self.value(self.broadcast(name, (self.programs,)))
        return result if target is None else self.cast(result, target)

    def scalar(self, name: str) -> Value:
        require(self.signature.named(name).kind is Kind.SCALAR, "expected a dynamic scalar")
        return self.value(self.broadcast(name, (self.programs,)))

    def align(self, value: Value, rank: int) -> str:
        """Insert singleton block axes *after* the grid and before the trailing data."""
        require(rank >= value.ndim, "broadcast would discard block dimensions")
        shape = (self.programs,) + (1,) * (rank - value.ndim) + value.shape
        return self.reshape(value.name, shape)

    def distribute(self, arg, shape: tuple[int, ...], target: DType | None = None) -> Value:
        value = self.as_value(arg, target)
        require(broadcast_shape(value.shape, shape) == shape,
                f"cannot distribute {value.shape} over a block of shape {shape}")
        full = self.budget.block(shape)
        name = self.align(value, len(shape))
        return self.value(self.broadcast(name, full))

    def elementwise(self, op: str, *values: Value, **attrs) -> Value:
        shape = broadcast_shape(*(value.shape for value in values))
        self.budget.block(shape)
        inputs = (self.align(value, len(shape)) for value in values)
        return self.value(self.operation(op, *inputs, **attrs))

    def select(self, predicate, left, right) -> Value:
        require(kind_of(predicate) is DType.BOOL, "select predicate must have boolean elements")
        common = promote(left, right)
        return self.elementwise("where", self.as_value(predicate),
                                self.as_value(left, common), self.as_value(right, common))

    def linearize(self, name: str) -> str:
        """Expose increasing physical addresses, including column-major argument layouts."""
        spec = self.type(name)
        if spec.layout is Layout.COLUMN:
            name = self.operation("transpose", name, axes=spec.storage_order)
        return self.reshape(name, (spec.numel,))

    def restore(self, name: str, spec: TensorType) -> str:
        logical = self.reshape(name, spec.physical_shape)
        if spec.layout is Layout.COLUMN:
            logical = self.operation("transpose", logical, axes=spec.storage_order)
            logical = self.operation("relayout", logical, layout=spec.layout.value)
        require(self.type(logical) == spec, "stored value differs from kernel buffer signature")
        return logical

    def finish(self, outputs: tuple[str, ...]) -> Graph:
        unique = tuple(dict.fromkeys(outputs))
        require(bool(unique), "kernel has no observable stores")
        return self.graph.finish(*unique).slice(unique)
