# SPDX-License-Identifier: Apache-2.0
"""Shape, indexing and constant allocation rules for functional ATen graphs."""

from __future__ import annotations

from dataclasses import replace

import torch

from aigpu_cc import DType, TensorType
from aigpu_cc.ir.types import axis_index

from .builder import axes
from .types import Uninitialized, Unsupported, Value, View, dtype, need


FACTORIES = frozenset((
    "full", "full_like", "new_full", "zeros", "zeros_like", "new_zeros", "new_empty",
    "ones", "ones_like", "new_ones", "empty_like", "empty", "fill", "scalar_tensor",
))
MOVEMENT = FACTORIES | {
    "view", "reshape", "_unsafe_view", "t", "transpose", "permute", "squeeze", "unsqueeze", "expand",
    "slice", "select", "slice_backward", "select_backward", "constant_pad_nd", "cat", "stack",
    "split", "split_with_sizes", "unbind", "flip", "repeat", "clone", "alias", "detach", "_to_copy",
    "index_select", "gather", "scatter_add", "embedding", "embedding_dense_backward", "arange",
    "tril", "triu",
}


def _device(ctx, params):
    need(params.get("layout") in (None, torch.strided), "only strided tensors are supported")
    device = params.get("device")
    need(device is None or device == ctx.device, "factory requested a different device")
    need(not params.get("pin_memory"), "pinned storage is unsupported")
    need(params.get("memory_format") in (None, torch.preserve_format, torch.contiguous_format),
         "unexpected memory format")


def _factory(ctx, call):
    name, params = call.name, call.values
    if name == "fill":
        source, value = call.args("Scalar", "Tensor")
        spec = source.spec
        if isinstance(value, Value):
            need(value.rank == 0, "expected scalar fill input")
    else:
        call.args("memory_format" if name == "empty" else "default")
        _device(ctx, params)
        source = params.get("self")
        shape = tuple(params["size"]) if "size" in params else source.shape if source is not None else ()
        target = params.get("dtype")
        if target is not None:
            target = dtype(target)
        elif source is not None:
            target = source.dtype
        else:
            target = dtype(torch.get_default_dtype())
        spec = TensorType(shape, target)
        if "empty" in name:
            return Uninitialized(spec)
        value = params.get("fill_value", params.get("s", int("ones" in name)))
    if spec.dtype == DType.BOOL and type(value) in (int, float):
        value = bool(value)
    scalar_input = ctx.cast(value, spec.dtype)
    # An allocation filled by a broadcast owns independent contiguous
    # storage, unlike expand, which preserves the original alias.
    return ctx.emit("broadcast", scalar_input, shape=spec.shape)


def unsqueeze(ctx, source, axis):
    return ctx.move("unsqueeze", source, args=(axis,), axis=axis)


def squeeze(ctx, source, dims):
    selected = tuple(i for i in axes(dims, source.rank, all_if_empty=False) if source.shape[i] == 1)
    return ctx.move("squeeze", source, args=selected, axes=selected)


def window(ctx, x, dim, start, end, step=1):
    axis = axis_index(dim, x.rank)
    need(type(step) is int and step > 0, "expected a positive slice stride")
    need(all(item is None or type(item) is int for item in (start, end)), "slice bounds must be static")
    ranges = [(0, width, 1) for width in x.shape]
    ranges[axis] = slice(start, end, step).indices(x.shape[axis])
    starts, ends, steps = zip(*ranges)
    return ctx.move("slice", x, args=ranges, starts=starts, ends=ends, steps=steps)


def _element(ctx, value, axis, index):
    size = value.shape[axis]
    need(type(index) is int and -size <= index < size, "index outside selected dimension")
    index %= size
    return squeeze(ctx, window(ctx, value, axis, index, index + 1), (axis,))


def pad(ctx, x, before, after, value=0.):
    need(len(before) == len(after) == x.rank, "padding rank mismatch")
    for axis, (left, right) in enumerate(zip(before, after, strict=True)):
        if left < 0 or right < 0:
            x = window(ctx, x, axis, max(-left, 0), x.shape[axis] + min(right, 0))
    if x.dtype == DType.BOOL:
        value = bool(value)
    elif x.dtype.integral:
        need(int(value) == value, "integral padding needs a whole number")
        value = int(value)
    return ctx.emit("pad", x, before=tuple(max(p, 0) for p in before),
                    after=tuple(max(p, 0) for p in after), value=value)


def _backward(ctx, call):
    x, sizes, dim, *extra = call.args()
    axis = axis_index(dim, len(sizes))
    width = sizes[axis]
    if call.name == "select_backward":
        index, = extra
        need(-width <= index < width, "index out of bounds")
        start = index % width
        end = start + 1
        step = 1
        x = unsqueeze(ctx, x, axis)
    else:
        start, end, step = slice(*extra).indices(width)
    need(step > 0 and len(range(start, end, step)) == x.shape[axis],
         "inconsistent gradient and slice length")
    if step > 1:
        # Interleave zeros by lifting a new axis after the sampled axis.
        before = [0] * (x.rank + 1)
        after = before.copy()
        after[axis + 1] = step - 1
        shape = list(x.shape)
        shape[axis] *= step
        padded = pad(ctx, unsqueeze(ctx, x, axis + 1), before, after)
        x = window(ctx, ctx.reshape(padded, shape), axis, 0, end - start)
    left = [0] * len(sizes)
    right = left.copy()
    left[axis] = start
    right[axis] = width - start - x.shape[axis]
    return pad(ctx, x, left, right)


def _split(ctx, call):
    if call.name == "unbind":
        value, dim = call.args("int")
        axis = axis_index(dim, value.rank)
        need(value.shape[axis] <= 1024, "too many slices")
        return [_element(ctx, value, axis, i) for i in range(value.shape[axis])]
    value, sizes, dim = call.args("Tensor" if call.name == "split" else "default")
    axis = axis_index(dim, value.rank)
    width = value.shape[axis]
    if type(sizes) is int:
        need(sizes > 0 and width <= 1024 * sizes, "invalid chunk count")
        whole, tail = divmod(width, sizes)
        sizes = [sizes] * whole + ([tail] if tail else [])
    need(len(sizes) <= 1024 and all(type(v) is int and v > 0 for v in sizes) and sum(sizes) == width,
         "expected an exact nonempty time partition")
    begin = 0
    result = []
    for n in sizes:
        result.append(window(ctx, value, axis, begin, begin + n))
        begin += n
    return result


def indices(value):
    need(isinstance(value, Value) and value.dtype == DType.I32, "expected int32 or int64 indices")
    return replace(value, index64=False)


def _embedding_backward(ctx, call):
    dy, index, count, ignore, frequency = call.args()
    need(not frequency, "frequency-scaled embedding gradients are unsupported")
    rows = ctx.reshape(indices(index), (-1, 1))
    width = dy.shape[-1]
    delta = ctx.reshape(ctx.wide(dy), (-1, width))
    if ignore >= 0:
        delta = ctx.choose(ctx.binary("eq", rows, ignore), 0., delta)
    targets = ctx.expand(rows, delta.shape)
    zeros = ctx.emit("fill", shape=(count, width), value=0., dtype="fp32")
    result = ctx.emit("scatter_add", zeros, targets, delta, axis=0)
    return ctx.cast(result, dy.dtype)


def _lookup(ctx, call):
    name = call.name
    if name == "embedding_dense_backward":
        return _embedding_backward(ctx, call)
    if name == "embedding":
        weight, ids, padding_idx, scale_grad_by_freq, sparse = call.args()
        need(not sparse and not scale_grad_by_freq and weight.rank == 2, "unsupported embedding policy")
        return ctx.emit("gather", weight, indices(ids), axis=0)
    if name == "index_select":
        x, axis, index = call.args()
        need(index.rank in (0, 1), "index_select needs a scalar or vector")
        return ctx.emit("gather", x, ctx.reshape(indices(index), (-1,)), axis=axis)
    if name == "gather":
        x, axis, index, sparse = call.args()
        need(not sparse, "sparse gather is unsupported")
        return ctx.emit("take_along_axis", x, indices(index), axis=axis)
    x, axis, index, src = call.args()
    need(x.dtype.floating and src.dtype == x.dtype, "expected matching floating scatter values")
    out = ctx.emit("scatter_add", ctx.wide(x), indices(index), ctx.wide(src), axis=axis)
    return ctx.cast(out, x.dtype)


def _repeat(ctx, value, repeats):
    need(len(repeats) >= value.rank and all(type(n) is int and n > 0 for n in repeats),
         "invalid repeat extents")
    x = ctx.reshape(value, (1,) * (len(repeats) - value.rank) + value.shape)
    for i, count in enumerate(repeats):
        if count == 1:
            continue
        shape = list(x.shape)
        extended = shape.copy()
        extended.insert(i, count)
        expanded = ctx.expand(unsqueeze(ctx, x, i), extended)
        shape[i] *= count
        x = ctx.emit("reshape", expanded, shape=tuple(shape))
    return ctx.emit("copy", x)


def movement(ctx, call):
    name = call.name
    if name in ("tril", "triu"):
        x, diagonal = call.args()
        need(x.rank >= 2 and not x.index64, "triangular selection requires matrix data")
        m, n = x.shape[-2:]
        i = ctx.reshape(ctx.emit("arange", stop=m), (m, 1))
        j = ctx.reshape(ctx.emit("arange", stop=n), (1, n))
        # The displacement is bounded by the extents, even for a
        # diagonal well outside the triangle.
        difference = ctx.emit("sub", j, i)
        offset = min(n, max(-m, diagonal))
        selected = ctx.binary("le" if name == "tril" else "ge", difference, offset)
        return ctx.choose(selected, x, False if x.dtype == DType.BOOL else 0)
    if name in FACTORIES:
        return _factory(ctx, call)
    if name == "arange":
        call.args("default", "start", "start_step")
        params = call.values
        _device(ctx, params)
        kind = params["dtype"] or torch.long
        need(kind in (torch.long, torch.int32), "arange requires signed integers")
        result = ctx.emit("arange", start=params.get("start", 0), stop=params["end"], step=params.get("step", 1))
        return replace(result, index64=kind == torch.long)
    if name in ("index_select", "embedding", "embedding_dense_backward", "gather", "scatter_add"):
        return _lookup(ctx, call)
    if name in ("select_backward", "slice_backward"):
        return _backward(ctx, call)
    if name in ("view", "reshape", "_unsafe_view"):
        x, shape = call.args()
        return ctx.reshape_aten(x, shape, alias=name != "reshape")
    if name == "expand":
        x, size, implicit = call.args()
        delta = len(size) - x.rank
        need(delta >= 0, "expand must preserve rank")
        shape = tuple(x.shape[i - delta] if n == -1 and i >= delta else n for i, n in enumerate(size))
        return ctx.expand(x, shape)
    if name == "transpose":
        return ctx.transpose(*call.args("int"))
    if name == "t":
        x, = call.args()
        need(x.rank <= 2, "t expects rank at most two")
        order = tuple(reversed(range(x.rank)))
        return ctx.move("transpose", x, args=order, axes=order)
    if name == "permute":
        x, order = call.args()
        return ctx.move("transpose", x, args=order, axes=tuple(order))
    if name == "unsqueeze":
        return unsqueeze(ctx, *call.args())
    if name == "squeeze":
        x, *keys = call.args("default", "dim", "dims")
        return squeeze(ctx, x, keys[0] if keys else None)
    if name == "slice":
        return window(ctx, *call.args("Tensor"))
    if name == "select":
        x, dim, key = call.args("int")
        return _element(ctx, x, axis_index(dim, x.rank), key)
    if name == "constant_pad_nd":
        x, pairs, literal = call.args()
        need(len(pairs) % 2 == 0 and len(pairs) <= 2 * x.rank, "invalid pad widths")
        values = list(pairs) + [0] * (2 * x.rank - len(pairs))
        return pad(ctx, x, values[::2][::-1], values[1::2][::-1], literal)
    if name in ("detach", "alias"):
        x, = call.args()
        return replace(x, base=x.root, views=(*x.views, View("alias", ())))
    if name in ("split", "unbind", "split_with_sizes"):
        return _split(ctx, call)
    if name in ("cat", "stack"):
        values, dim = call.args()
        return ctx.emit("concat" if name == "cat" else name, *values, axis=dim)
    if name == "flip":
        x, dims = call.args()
        return ctx.emit("reverse", x, axes=tuple(dims)) if dims else ctx.emit("copy", x)
    if name == "repeat":
        return _repeat(ctx, *call.args())
    if name in ("clone", "_to_copy"):
        call.args()
        params = call.values
        _device(ctx, params)
        x, kind = params["self"], params.get("dtype")
        if kind is None or kind == x.logical:
            return replace(ctx.emit("copy", replace(x, index64=False)), index64=x.index64)
        if kind == torch.long and x.dtype == DType.I32:
            return replace(ctx.emit("copy", x), index64=True)
        target = dtype(kind)
        need(target.floating or target == DType.BOOL, "integer narrowing is unsupported")
        return ctx.cast(x, target)
    raise Unsupported(f"unknown data movement {name}")
