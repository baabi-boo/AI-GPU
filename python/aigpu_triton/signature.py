# SPDX-License-Identifier: Apache-2.0
"""Specialization signature, explicit buffer storage and safe runtime argument binding."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
from typing import Mapping

import numpy as np

from aigpu_cc.ir import DType, Layout, Tensor, TensorType
from aigpu_cc.ir.codec import type_record
from aigpu_cc.ir.tensor import storage_dtype
from aigpu_cc.ir.types import check_name

from .contracts import Budget, LanguageError, MemoryConflict, integral, require


class Kind(str, Enum):
    POINTER = "pointer"
    SCALAR = "scalar"
    CONSTANT = "constexpr"


class _Empty(Enum):
    VALUE = 0


NO_DEFAULT = _Empty.VALUE


def literal(value, *, depth: int = 0):
    """Accept immutable data only. Never invoke arbitrary object conversions while lowering."""
    require(depth <= 4, "compile-time tuple nesting is too deep")
    if value is None or type(value) in (bool, DType):
        return value
    if type(value) is int:
        return integral(value, "compile-time integer")
    if type(value) is float:
        require(math.isfinite(value), "compile-time floats must be finite")
        return value
    if type(value) is str:
        require(len(value) <= 1024, "compile-time string is too long")
        return value
    if type(value) in (tuple, list):
        require(len(value) <= 16, "compile-time tuple is too long")
        return tuple(literal(item, depth=depth + 1) for item in value)
    raise LanguageError(f"unsupported compile-time value of type {type(value).__name__}")


def literal_record(value) -> dict:
    if type(value) is tuple:
        return {"kind": "tuple", "items": [literal_record(x) for x in value]}
    if type(value) is DType:
        return {"kind": "dtype", "value": value.value}
    return {"kind": type(value).__name__, "value": value}


@dataclass(frozen=True, slots=True)
class Parameter:
    name: str
    kind: Kind
    scalar: DType | None = None
    default: object = NO_DEFAULT
    keyword_only: bool = False

    def __post_init__(self):
        check_name(self.name, "kernel argument")
        require(type(self.kind) is Kind, "unknown parameter kind")
        require(type(self.keyword_only) is bool, "expected argument passing mode")
        if self.kind is Kind.SCALAR:
            require(type(self.scalar) is DType, "a scalar parameter needs a language dtype")
        else:
            require(self.scalar is None, "only a scalar argument has an annotated dtype")
        if self.default is not NO_DEFAULT:
            require(self.kind is Kind.CONSTANT, "only constexpr arguments may have defaults")
            object.__setattr__(self, "default", literal(self.default))


@dataclass(frozen=True, slots=True)
class Argument:
    parameter: Parameter
    spec: TensorType | None
    constant: object

    @property
    def name(self) -> str:
        return self.parameter.name

    @property
    def kind(self) -> Kind:
        return self.parameter.kind

    def describe(self) -> dict:
        entry = {"name": self.name, "kind": self.kind.value}
        if self.kind is Kind.CONSTANT:
            entry["constant"] = literal_record(self.constant)
        else:
            entry["type"] = type_record(self.spec)
        return entry

    def tensor(self, value) -> Tensor:
        if self.kind is Kind.CONSTANT:
            raise LanguageError("constexpr arguments do not have runtime storage")
        if type(value) is Tensor:
            require(value.type == self.spec, f"{self.name} expects {self.spec}")
            return value
        if self.kind is Kind.SCALAR:
            return scalar(self.name, value, self.spec.dtype)
        actual = host_type(value)
        require(actual == self.spec, f"{self.name} expects {self.spec}, got {actual}")
        return Tensor.from_array(value, self.spec)


def host_type(value) -> TensorType:
    require(type(value) is np.ndarray, "expected Tensor, TensorType or a NumPy array")
    require(value.flags.c_contiguous, "host array must use contiguous row-major storage")
    for dtype in DType:
        if dtype is not DType.BF16 and value.dtype == np.dtype(storage_dtype(dtype)):
            return TensorType(value.shape, dtype)
    raise LanguageError(f"unsupported NumPy storage dtype {value.dtype}, use an explicit Tensor")


def pointer_spec(value) -> TensorType:
    if type(value) is TensorType:
        return value
    if type(value) is Tensor:
        return value.type
    return host_type(value)


def scalar(name: str, value, dtype: DType) -> Tensor:
    if type(value) is Tensor:
        require(value.type == TensorType((), dtype), f"{name} expects a scalar {dtype.value}")
        return value
    if isinstance(value, np.generic):
        value = value.item()
    if dtype is DType.BOOL:
        require(type(value) is bool, f"{name} expects a boolean scalar")
    elif dtype.integral:
        require(type(value) is int, f"{name} expects an integer scalar")
        low, high = dtype.bounds
        require(low <= value <= high, f"{name} is outside {dtype.value}")
    else:
        require(type(value) in (int, float), f"{name} expects a numeric scalar")
        try:
            value = float(value)
        except OverflowError as exc:
            raise LanguageError(f"{name} cannot be converted to a floating scalar") from exc
    return Tensor.from_array(value, dtype=dtype)


def bind(parameters: tuple[Parameter, ...], args: tuple, kwargs: Mapping[str, object]) -> dict:
    positional = [p for p in parameters if not p.keyword_only]
    require(len(args) <= len(positional), f"expected at most {len(positional)} positional arguments")
    values = {param.name: value for param, value in zip(positional, args)}
    names = {p.name for p in parameters}
    for key, value in kwargs.items():
        require(type(key) is str and key in names, f"unexpected kernel argument {key!r}")
        require(key not in values, f"multiple values for kernel argument {key!r}")
        values[key] = value
    for param in parameters:
        if param.name not in values:
            require(param.default is not NO_DEFAULT, f"missing kernel argument {param.name!r}")
            values[param.name] = param.default
        if param.kind is Kind.CONSTANT:
            values[param.name] = literal(values[param.name])
    return values


@dataclass(frozen=True, slots=True)
class Signature:
    arguments: tuple[Argument, ...]

    @property
    def buffers(self) -> tuple[Argument, ...]:
        return tuple(arg for arg in self.arguments if arg.kind is Kind.POINTER)

    @property
    def runtime(self) -> tuple[Argument, ...]:
        return tuple(arg for arg in self.arguments if arg.kind is not Kind.CONSTANT)

    @property
    def meta(self) -> dict:
        return {a.name: a.constant for a in self.arguments if a.kind is Kind.CONSTANT}

    def named(self, name: str) -> Argument:
        for argument in self.arguments:
            if argument.name == name:
                return argument
        raise LanguageError(f"unknown kernel argument {name!r}")

    def describe(self) -> list[dict]:
        return [a.describe() for a in self.arguments]

    def read(self, values: Mapping[str, object], required: tuple[str, ...]) -> dict[str, Tensor]:
        """A specialization only reads buffers reachable from its returned values."""
        require(isinstance(values, Mapping), "expected runtime arguments by name")
        known = {arg.name for arg in self.runtime}
        missing = [name for name in required if name not in values]
        require(not missing, f"missing required kernel input {missing}")
        require(set(values) <= known, "unexpected runtime arguments")
        result = {}
        for key, value in values.items():
            arg = self.named(key)
            if key in required:
                result[key] = arg.tensor(value)
            elif arg.kind is Kind.POINTER:
                require(pointer_spec(value) == arg.spec, f"{key} expects {arg.spec}")
            else:
                arg.tensor(value)
        return result

    @classmethod
    def infer(cls, parameters: tuple[Parameter, ...], values: Mapping[str, object],
              budget: Budget) -> Signature:
        arguments = []
        for param in parameters:
            value = values[param.name]
            if param.kind is Kind.CONSTANT:
                arguments.append(Argument(param, None, value))
                continue
            if param.kind is Kind.SCALAR:
                spec = TensorType((), param.scalar)
                if type(value) is TensorType:
                    require(value == spec, f"{param.name} expects {spec}")
                else:
                    scalar(param.name, value, param.scalar)
            else:
                spec = pointer_spec(value)
                require(spec.numel < 1 << 31, "pointer offsets are limited to signed INT32")
            budget.check("tensor_elements", spec.numel)
            budget.take("argument_bytes", spec.nbytes)
            arguments.append(Argument(param, spec, None))
        return cls(tuple(arguments))


def destinations(types: Mapping[str, TensorType], arguments: Mapping[str, object]):
    """Check output arrays and overlaps before launching a writeback invocation."""
    selected = {}
    for name, spec in types.items():
        require(name in arguments, f"writeback requires a destination for {name}")
        value = arguments[name]
        require(type(value) is np.ndarray and value.flags.writeable,
                f"writeback to {name} requires a writable NumPy array")
        require(spec.layout is Layout.ROW and host_type(value) == spec,
                f"writeback destination {name} has the wrong storage")
        for other, source in arguments.items():
            if other != name and type(source) is np.ndarray and np.shares_memory(value, source):
                raise MemoryConflict(f"writeback destination {name} aliases {other}")
        selected[name] = value
    return selected


def writeback(outputs: Mapping[str, Tensor], arguments: Mapping[str, object]):
    """Validate the entire host update before modifying the first output buffer."""
    selected = destinations({name: value.type for name, value in outputs.items()}, arguments)
    prepared = [(target, outputs[name].array()) for name, target in selected.items()]
    for target, data in prepared:
        np.copyto(target, data, casting="no")
