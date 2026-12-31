# SPDX-License-Identifier: Apache-2.0
"""Logical and physical geometry for batched mixed-precision projections."""

from __future__ import annotations

from dataclasses import dataclass
from math import prod

import torch

from ..kernels.execution import Port, check, dims, integer
from ..kernels.operators import Operator, _KEYS, _Matrix
from ..precision import FORMATS, Plane, encoding
from ..precision.plane import matrix
from ..precision.recipe import exact


SOURCES = (*_KEYS, "upstream")
PACKABLE = frozenset(("input", "weight", "down", "up", "residual", "gate", "upstream"))


def names(values, key):
    check(type(values) in (list, tuple, set, frozenset) and all(type(k) is str for k in values),
          f"expected {key} operand names")
    result = frozenset(values)
    check(len(result) == len(values), f"duplicate {key} operand")
    return result


@dataclass(frozen=True, slots=True)
class Representation:
    format: str
    column_major: bool

    @property
    def index(self):
        return FORMATS.index(self.format)

    @property
    def flags(self):
        return 1 | int(self.column_major) << 1

    def volumes(self, shape, count):
        rows, cols = matrix(shape)
        lines, width = (cols, rows) if self.column_major else (rows, cols)
        data, scales = encoding(self.format).pitch(width)
        return count * data * lines, count * scales * lines, count


@dataclass(frozen=True, slots=True, eq=False)
class Stack:
    """A batch of equally shaped planes with independently selected scales."""

    planes: tuple[Plane, ...]

    def __post_init__(self):
        check(type(self.planes) in (list, tuple) and self.planes, "expected a nonempty plane batch")
        planes = tuple(self.planes)
        integer(len(planes), "number of planes")
        check(all(isinstance(p, Plane) for p in planes), "only packed planes can be stacked")
        first = planes[0]
        check(all(p.shape == first.shape and p.format == first.format
                  and p.column_major == first.column_major for p in planes),
              "inconsistent packed slice layout")
        object.__setattr__(self, "planes", planes)

    @property
    def shape(self):
        return (len(self.planes), *self.planes[0].shape)

    @property
    def nbytes(self):
        return sum(p.nbytes for p in self.planes)

    def dequantize(self):
        return torch.stack(tuple(p.dequantize() for p in self.planes))

    def transpose(self):
        return Stack(tuple(p.transpose() for p in self.planes))

    def as_record(self):
        return {"version": 1, "planes": [p.as_record() for p in self.planes]}

    @classmethod
    def from_record(cls, record):
        exact(record, ("version", "planes"), "packed batch")
        integer(record["version"], "packed batch version", 1, 1)
        check(type(record["planes"]) is list, "expected a packed plane list")
        return cls(tuple(Plane.from_record(item) for item in record["planes"]))


def slices(value):
    if isinstance(value, Stack):
        return value.planes
    if isinstance(value, Plane):
        return (value,)
    raise TypeError("expected one packed Plane or a Stack")


def representation(value):
    first = slices(value)[0]
    return Representation(first.format, first.column_major)


def geometry(value, name):
    if isinstance(value, (Plane, Stack)):
        check(name in PACKABLE, f"cannot supply a packed {name}")
        return value.shape
    return dims(value, name, minimum=0)


@dataclass(frozen=True, slots=True)
class Geometry:
    """A native operator handles one matrix per batch and an explicit shared set."""

    operator: _Matrix
    batches: int | None
    shared: frozenset[str]

    @property
    def count(self):
        return self.batches or 1

    def stacked(self, name):
        return self.batches is not None and name not in self.shared

    def instances(self, name):
        return self.count if self.stacked(name) else 1

    def port(self, name):
        if name in ("upstream", "output"):
            source = self.operator.outputs["output"]
        else:
            source = self.operator.inputs[name]
        if self.stacked(name):
            return Port((self.batches, *source.shape))
        return source

    def one(self, name):
        if name in ("upstream", "output"):
            return self.operator.outputs["output"].shape
        return self.operator.inputs[name].shape

    def check_operand(self, name, value, device):
        port = self.port(name)
        if isinstance(value, (Stack, Plane)):
            check(name in PACKABLE, f"{name} cannot use an encoded tensor")
            check(self.stacked(name) == isinstance(value, Stack), f"wrong batch convention for {name}")
            check(value.shape == port.shape, f"{name} must have shape {port.shape}")
            for plane in slices(value):
                plane._validate()
        else:
            port.check(value, name, device)

    def validate(self, data, device):
        check(data.keys() == self.operator.supplied, "missing or unrecognized projection operand")
        for key, value in data.items():
            self.check_operand(key, value, device)

    @classmethod
    def infer(cls, op, data, batches, shared):
        check(isinstance(op, Operator) and op.kind == "linear", "expected a linear operator")
        if batches is not None:
            integer(batches, "batch count")
        shared = names(shared, "shared")
        supplied = frozenset(data)
        check(shared <= supplied and (batches is not None or not shared), "invalid shared operand set")
        check({"input", "weight"} <= supplied <= op.allowed | {"input", "weight", "down", "up"},
              "invalid projection operand set")
        check(("down" in supplied) == ("up" in supplied) == bool(op.adapter),
              "adapter needs down, up and nonzero scale")
        check(("residual" in supplied) == bool(op.beta), "residual requires nonzero beta")

        def single(key):
            shape = geometry(data[key], key)
            if batches is None or key in shared:
                return shape
            check(shape and shape[0] == batches, f"expected a leading batch axis for {key}")
            return shape[1:]

        shape = single("input")
        check(len(shape) >= 1, "input must have a feature axis")
        leading = shape[:-1]
        height = integer(prod(leading), "flattened height")
        depth = shape[-1]
        weight = single("weight")
        check(len(weight) == 2 and weight[1] == depth, "invalid weight matrix")
        rank = 0
        if op.adapter:
            down = single("down")
            check(len(down) == 2 and down[1] == depth, "invalid down projection")
            rank = down[0]
        operator = _Matrix(op, supplied, leading, height, weight[0], depth, rank)
        return cls(operator, batches, shared)


def destination(values):
    """Choose the device and dtype of the first tensor in fixed ABI order."""
    for key in _KEYS:
        value = values.get(key)
        if isinstance(value, torch.Tensor):
            return value.device, value.dtype
    return torch.device("cpu"), torch.float32
