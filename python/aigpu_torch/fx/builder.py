# SPDX-License-Identifier: Apache-2.0
"""TensorIR construction, scalar promotion and strict ATen schema binding."""

from __future__ import annotations

from dataclasses import dataclass, replace

import torch

from aigpu_cc import Builder, DType, Tensor, TensorType
from aigpu_cc.ir.types import axis_index

from .types import EmptyStats, Fixed, Port, Unsupported, Value, View, dtype, need


def axes(dim, rank, *, all_if_empty=True):
    if dim is None:
        return tuple(range(rank))
    items = (dim,) if type(dim) is int else tuple(dim)
    if not items and all_if_empty:
        return tuple(range(rank))
    result = tuple(axis_index(i, rank) for i in items)
    need(len(set(result)) == len(result), "repeated axes")
    return result


def floating(value):
    need(isinstance(value, Value) and value.dtype.floating, "expected a floating tensor")
    return value


def scalar(value, role="scalar"):
    need(type(value) in (int, float, bool), f"{role} must be a static scalar")
    return value


def promoted(a, b):
    if isinstance(a, Value) and isinstance(b, Value):
        need(not a.index64 and not b.index64, "wide indices cannot participate in arithmetic")
        left, right = a.logical, b.logical
        if bool(a.rank) != bool(b.rank) and a.dtype.floating and b.dtype.floating:
            return a.dtype if a.rank else b.dtype
        return dtype(torch.promote_types(left, right))
    if isinstance(b, Value):
        a, b = b, a
    need(isinstance(a, Value) and not a.index64, "at least one tensor operand is required")
    scalar(b)
    if type(b) is float and not a.dtype.floating:
        return dtype(torch.get_default_dtype())
    need(a.dtype != DType.BOOL or type(b) is bool, "unsupported bool promotion")
    return a.dtype


@dataclass(frozen=True, slots=True)
class Call:
    name: str
    overload: str
    values: dict

    @classmethod
    def bind(cls, target, args, kwargs):
        need(isinstance(target, torch._ops.OpOverload), "expected functional ATen overload")
        schema = target._schema
        need(schema.name.startswith("aten::") and not schema.is_mutable, "mutable or non-ATen operation")
        name = schema.name.split("::", 1)[1]
        overload = schema.overload_name or "default"
        # Resolve only dispatcher-owned targets. Custom functions sharing
        # a short name must never acquire an existing operation's semantics.
        need(getattr(getattr(torch.ops.aten, name), overload) is target, "unrecognized overload")
        params = schema.arguments
        need(len(args) <= len(params), "too many positional arguments")
        result = {}
        pending = dict(kwargs)
        for i, param in enumerate(params):
            key = param.name
            if i < len(args):
                need(not param.kwarg_only and key not in pending, f"wrong argument binding for {key}")
                result[key] = args[i]
            elif key in pending:
                result[key] = pending.pop(key)
            else:
                need(param.has_default_value(), f"missing required argument {key}")
                result[key] = param.default_value
        need(not pending, f"unexpected arguments {tuple(pending)}")
        return cls(name, overload, result)

    def args(self, *allowed):
        need(self.overload in (allowed or ("default",)),
             f"unsupported overload {self.name}.{self.overload}")
        return tuple(self.values.values())


class Context:
    """One isolated graph build. No concrete example values enter the program."""

    def __init__(self, phase):
        self.builder = Builder("torch_" + phase)
        self.phase = phase
        self.ports = []
        self.constants = {}
        self.layouts = {}
        self.device = None

    def input(self, value):
        if not isinstance(value, torch.Tensor):
            self.ports.append(Fixed(f"arg{len(self.ports)}", value))
            return value
        key = f"arg{len(self.ports)}"
        if self.phase == "backward" and not value.is_nested and tuple(value.shape) == (0,):
            port = EmptyStats(key, value.device, value.dtype)
            port.check(value)
        else:
            port = Port.capture(key, value)
        if self.device is None:
            self.device = port.device
        need(self.device == port.device, "mixed devices in one graph")
        self.ports.append(port)
        if isinstance(port, EmptyStats):
            return port
        name = self.builder.input(port.name, port.spec)
        return Value(name, port.spec, port.logical == torch.long)

    def constant(self, value, target):
        scalar(value)
        if target == DType.BOOL:
            need(type(value) is bool, "expected boolean literal")
        elif target.integral:
            need(type(value) is int and target.bounds[0] <= value <= target.bounds[1],
                 "integer literal out of range")
        else:
            value = float(value)
        data = Tensor.from_array(value, dtype=target)
        key = (data.type, data.data)
        if key not in self.constants:
            name = self.builder.constant(self.builder.fresh("literal"), data)
            self.constants[key] = Value(name, data.type)
        return self.constants[key]

    def emit(self, kind, *xs, **options):
        need(all(isinstance(x, Value) and not x.index64 for x in xs),
             f"{kind} expects typed numeric tensors")
        name = self.builder.op(kind, *(x.name for x in xs), **options)
        return Value(name, self.builder.type(name))

    def move(self, kind, x, *, args, **options):
        need(isinstance(x, Value), "expected a tensor for view construction")
        name = self.builder.op(kind, x.name, **options)
        return Value(name, self.builder.type(name), x.index64, x.root,
                     (*x.views, View(kind, tuple(args))))

    def reshape(self, x, shape):
        # TensorIR resolves -1 and verifies the total element count.
        return self.move("reshape", x, args=shape, shape=tuple(shape))

    def reshape_aten(self, x, shape, *, alias):
        # An input may reach this node through any number of metadata
        # operations. Its layout controls whether a view can alias.
        for i, port in enumerate(self.ports):
            if isinstance(port, Port) and port.name == x.root:
                self.ports[i] = replace(port, layout_sensitive=True)
                break
        result = self.reshape(x, shape)
        if alias:
            return replace(result, views=(*x.views, View("view", tuple(shape))))
        return result

    def transpose(self, x, first, second):
        order = list(range(x.rank))
        i, j = axis_index(first, x.rank), axis_index(second, x.rank)
        order[i], order[j] = order[j], order[i]
        return self.move("transpose", x, args=order, axes=tuple(order))

    def expand(self, value, shape):
        target = tuple(shape)
        return self.move("broadcast", value, args=target, shape=target)

    def cast(self, source, target):
        if not isinstance(source, Value):
            return self.constant(source, target)
        need(not source.index64, "casting wide indices is unsupported")
        if target == source.dtype:
            return source
        return self.emit("cast", source, dtype=target.value)

    def wide(self, value):
        return self.cast(floating(value), DType.FP32)

    def binary(self, kind, x, y):
        target = promoted(x, y)
        if kind in ("add", "sub", "mul", "div"):
            need(target.floating, "integer arithmetic may overflow PyTorch storage")
        return self.emit(kind, self.cast(x, target), self.cast(y, target))

    def add(self, x, y):
        return self.binary("add", x, y)

    def sub(self, x, y):
        return self.binary("sub", x, y)

    def mul(self, x, y):
        return self.binary("mul", x, y)

    def div(self, x, y):
        return self.binary("div", x, y)

    def choose(self, condition, x, y):
        target = promoted(x, y)
        return self.emit("where", condition, self.cast(x, target), self.cast(y, target))

    def scale(self, x, alpha):
        return x if scalar(alpha) == 1 else self.mul(x, alpha)

    def reduce(self, kind, x, dim, keep=True, **options):
        keys = axes(dim, x.rank)
        if not keys and x.rank == 0 and kind in ("sum", "mean", "max", "min", "logsumexp"):
            return self.emit("copy", x)
        return self.emit(kind, x, axes=keys, keepdims=keep, **options)

    def matmul(self, x, y, **options):
        floating(x)
        floating(y)
        need(x.dtype == y.dtype and x.rank and y.rank, "incompatible matrix inputs")
        left_vector = x.rank == 1
        right_vector = y.rank == 1
        if left_vector:
            x = self.reshape(x, (1, x.shape[0]))
        if right_vector:
            y = self.reshape(y, (y.shape[0], 1))
        out = self.emit("matmul", x, y, **options)
        if left_vector or right_vector:
            shape = list(out.shape)
            if right_vector:
                shape.pop()
            if left_vector:
                shape.pop(-1 if right_vector else -2)
            out = self.reshape(out, shape)
        return self.cast(out, x.dtype)
