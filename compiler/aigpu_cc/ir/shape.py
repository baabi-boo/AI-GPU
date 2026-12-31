# SPDX-License-Identifier: Apache-2.0
"""Inference of shape transformations and index-bearing operations."""

from __future__ import annotations

import math

from .attributes import AttrReader
from .dxa import BlockLoad
from .types import (
    DType, InvalidIR, Layout, MAX_DIM, TensorType, broadcast_shape, permute, shape_tuple,
)


def check_arity(inputs: tuple[TensorType, ...], lo: int, hi: int | None = None):
    hi = lo if hi is None else hi
    if not lo <= len(inputs) <= hi:
        expected = str(lo) if lo == hi else f"{lo} to {hi}"
        raise InvalidIR(f"expected {expected} operands, got {len(inputs)}")


def same_dtype(inputs: tuple[TensorType, ...]) -> DType:
    if len({t.dtype for t in inputs}) != 1:
        raise InvalidIR("operand dtypes must match")
    return inputs[0].dtype


def broadcast_into(source: TensorType, target: tuple[int, ...]):
    if broadcast_shape(source.shape, target) != target:
        raise InvalidIR(f"cannot broadcast {source.shape} to {target}")


def infer_reshape(source: TensorType, target: tuple[int, ...]) -> tuple[int, ...]:
    if target.count(-1) > 1:
        raise InvalidIR("reshape allows at most one inferred dimension")
    if -1 in target:
        product = math.prod(d for d in target if d != -1)
        if product <= 0 or source.numel % product:
            raise InvalidIR("reshape inferred dimension must be a positive integer")
        target = tuple(source.numel // product if d == -1 else d for d in target)
    result = shape_tuple(target)
    if math.prod(result) != source.numel:
        raise InvalidIR(f"reshape changes element count from {source.shape} to {result}")
    return result


MOVEMENT = frozenset({
    "copy", "relayout", "reshape", "transpose", "broadcast", "slice", "pad",
    "concat", "stack", "gather", "take_along_axis", "scatter_add", "repeat",
    "reverse", "squeeze", "unsqueeze", "block_load",
})


def movement(kind: str, inputs: tuple[TensorType, ...], attrs: AttrReader) -> TensorType:
    if kind == "block_load":
        check_arity(inputs, 2)
        source, origins = inputs
        if source.rank != 1:
            raise InvalidIR("block_load requires a flat physical source buffer")
        load = BlockLoad.parse(source, attrs)
        if (origins.dtype != DType.I32 or origins.rank != 2
                or origins.shape[1] != load.descriptor.rank):
            raise InvalidIR("block origins must be i32 [programs, descriptor_rank]")
        return TensorType((origins.shape[0], *load.shape), source.dtype)

    if kind in ("concat", "stack"):
        check_arity(inputs, 1, 1024)
        dtype = same_dtype(inputs)
        first = inputs[0]
        axis = attrs.axis(first.rank + (kind == "stack"), default=0)
        shape = list(first.shape)
        if kind == "stack":
            if any(t.shape != first.shape for t in inputs):
                raise InvalidIR("stack operands must have identical shapes")
            shape.insert(axis, len(inputs))
        else:
            for operand in inputs:
                if operand.rank != first.rank:
                    raise InvalidIR("concat operands must have equal rank")
                if any(d != shape[i] for i, d in enumerate(operand.shape) if i != axis):
                    raise InvalidIR("concat operands differ on a non-concatenation axis")
            shape[axis] = sum(t.shape[axis] for t in inputs)
        return TensorType(tuple(shape), dtype)

    if kind in ("gather", "take_along_axis", "scatter_add"):
        check_arity(inputs, 3 if kind == "scatter_add" else 2)
        data, indices = inputs[:2]
        if indices.dtype != DType.I32:
            raise InvalidIR("indices must be signed i32")
        axis = attrs.axis(data.rank, default=0)
        if kind == "gather":
            shape = data.shape[:axis] + indices.shape + data.shape[axis + 1:]
            return TensorType(shape, data.dtype)
        if indices.rank != data.rank:
            raise InvalidIR("indices and data must have equal rank")
        if any(d != data.shape[i] for i, d in enumerate(indices.shape) if i != axis):
            raise InvalidIR("indices shape differs from data outside selected axis")
        if kind == "take_along_axis":
            return TensorType(indices.shape, data.dtype)
        updates = inputs[2]
        if updates.dtype != data.dtype or updates.shape != indices.shape:
            raise InvalidIR("scatter updates must match indices shape and data dtype")
        if data.dtype not in (DType.I32, DType.FP32):
            raise InvalidIR("scatter_add requires i32 or fp32 data")
        return data

    check_arity(inputs, 1)
    arg = inputs[0]
    if kind == "copy":
        return arg
    if kind == "relayout":
        return arg.relayout(attrs.option("layout", tuple(layout.value for layout in Layout)))
    if kind == "reverse":
        if not attrs.axes(arg.rank):
            raise InvalidIR("reverse requires at least one axis")
        return arg
    if kind == "reshape":
        shape = infer_reshape(arg, attrs.dims("shape", minimum=-1))
        attrs.normalized["shape"] = shape
    elif kind == "transpose":
        order = attrs.axes(arg.rank, default=tuple(reversed(range(arg.rank))), ordered=True)
        shape = permute(arg.shape, order)
    elif kind == "broadcast":
        shape = shape_tuple(attrs.dims("shape", minimum=1))
        broadcast_into(arg, shape)
    elif kind == "squeeze":
        default = tuple(i for i, d in enumerate(arg.shape) if d == 1)
        axes = attrs.axes(arg.rank, default=default)
        if any(arg.shape[i] != 1 for i in axes):
            raise InvalidIR("squeeze requires singleton axes")
        shape = tuple(d for i, d in enumerate(arg.shape) if i not in axes)
    elif kind == "unsqueeze":
        axis = attrs.axis(arg.rank + 1, default=0)
        shape = arg.shape[:axis] + (1,) + arg.shape[axis:]
    elif kind == "slice":
        starts = attrs.dims("starts", size=arg.rank)
        ends = attrs.dims("ends", size=arg.rank)
        steps = attrs.dims("steps", default=(1,) * arg.rank, size=arg.rank, minimum=1)
        windows = [slice(a, b, step).indices(n)
                   for a, b, step, n in zip(starts, ends, steps, arg.shape)]
        shape = tuple(len(range(*window)) for window in windows)
        if not all(shape):
            raise InvalidIR("slice may not produce an empty tensor")
        attrs.normalized["starts"] = tuple(x[0] for x in windows)
        attrs.normalized["ends"] = tuple(x[1] for x in windows)
    elif kind == "pad":
        before = attrs.dims("before", size=arg.rank, minimum=0)
        after = attrs.dims("after", size=arg.rank, minimum=0)
        if not arg.rank:
            raise InvalidIR("pad requires at least one axis")
        if arg.dtype.floating:
            attrs.number("value", default=0.0)
        elif arg.dtype.integral:
            attrs.int("value", *arg.dtype.bounds, default=0)
        else:
            attrs.flag("value")
        shape = tuple(a + n + b for a, n, b in zip(before, arg.shape, after))
    elif kind == "repeat":
        axis = attrs.axis(arg.rank)
        count = attrs.int("count", 1, MAX_DIM)
        shape = tuple(d * count if i == axis else d for i, d in enumerate(arg.shape))
    else:
        raise InvalidIR(f"unknown shape operation {kind!r}")
    return TensorType(shape, arg.dtype)


REDUCTIONS = frozenset({
    "sum", "mean", "max", "min", "argmax", "argmin", "topk_indices",
    "variance", "logsumexp", "any", "all", "cumsum", "segmented_sum",
})


def reduction(kind: str, inputs: tuple[TensorType, ...], attrs: AttrReader) -> TensorType:
    if kind == "segmented_sum":
        check_arity(inputs, 2, 3)
    else:
        check_arity(inputs, 1)
    source = inputs[0]
    dtype = source.dtype
    if kind in ("any", "all"):
        if dtype != DType.BOOL:
            raise InvalidIR("logical reduction requires boolean input")
    elif dtype == DType.BOOL:
        raise InvalidIR("numeric reduction requires numeric input")
    if kind in ("mean", "variance", "logsumexp") and not dtype.floating:
        raise InvalidIR("floating reduction requires floating input")
    if kind == "topk_indices":
        axis = attrs.axis(source.rank)
        k = attrs.int("k", 1, source.shape[axis])
        attrs.flag("largest", True)
        shape = tuple(k if i == axis else d for i, d in enumerate(source.shape))
        return TensorType(shape, DType.I32)
    if kind in ("cumsum", "segmented_sum"):
        axis = attrs.axis(source.rank)
        attrs.flag("exclusive")
        attrs.flag("reverse")
        if kind == "segmented_sum":
            if inputs[1].dtype != DType.BOOL:
                raise InvalidIR("segmented sum requires boolean start flags")
            broadcast_into(inputs[1], source.shape)
            if len(inputs) == 3:
                if inputs[2].dtype != dtype.accumulator:
                    raise InvalidIR("scan initial state must have accumulator dtype")
                broadcast_into(inputs[2], source.shape[:axis]+source.shape[axis+1:])
        return source.cast(dtype.accumulator)
    if kind in ("argmax", "argmin"):
        dtype = DType.I32
        axes = (attrs.axis(source.rank),)
    else:
        axes = attrs.axes(source.rank, default=tuple(range(source.rank)))
        if not axes:
            raise InvalidIR("reduction requires at least one axis")
        if kind in ("sum", "mean", "variance", "logsumexp"):
            dtype = dtype.accumulator
        if kind == "variance":
            count = math.prod(source.shape[i] for i in axes)
            attrs.int("correction", 0, min(count - 1, MAX_DIM), default=0)
    keep = attrs.flag("keepdims")
    shape = tuple(1 if i in axes else d for i, d in enumerate(source.shape)
                  if keep or i not in axes)
    return TensorType(shape, dtype)
