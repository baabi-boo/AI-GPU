# SPDX-License-Identifier: Apache-2.0
"""Compile fixed or adaptive spatial reductions and their scatter pullbacks."""

from __future__ import annotations

from dataclasses import dataclass, replace
import math

import numpy as np

from aigpu_cc import DType, Tensor

from .builder import floating
from .convolution import _vector
from .movement import indices
from .types import Value, need


_FIXED = {f"{kind}_pool{rank}d{suffix}" for rank in (1, 2, 3)
          for kind in ("avg", "max") for suffix in (("", "_with_indices") if kind == "max" else ("",))}
_ADAPTIVE = {f"{prefix}adaptive_{kind}_pool{rank}d" for rank in (1, 2, 3)
             for kind in ("avg", "max") for prefix in (("", "_") if kind == "avg" else ("",))}
POOLING = {name + suffix for name in _FIXED | _ADAPTIVE for suffix in ("", "_backward")}
_MAX_TAPS = 1 << 20


@dataclass(frozen=True, slots=True)
class _Axis:
    source: int
    size: int
    samples: int
    step: int
    pad: int
    dilation: int
    adaptive: bool

    @classmethod
    def fixed(cls, source, taps, step, pad, gap, ceil):
        need(pad * 2 <= taps, "pooling pad exceeds half the kernel")
        extent = (taps - 1) * gap + 1
        n = (source + 2 * pad - extent + (step - 1 if ceil else 0)) // step + 1
        if ceil and (n - 1) * step >= source + pad:
            n -= 1
        need(n > 0, "no complete pooling bin")
        return cls(source, n, taps, step, pad, gap, False)

    @classmethod
    def bins(cls, source, size):
        # Floor of the lower edge and ceiling of the upper edge can
        # contribute one extra site when the ratio is not integral.
        maximum = (source + size - 1) // size + int(source % size != 0)
        return cls(source, size, min(source, maximum), 0, 0, 1, True)

    def rows(self, include_pad):
        """Return source IDs, a participation mask and each divisor factor."""
        begin = np.arange(self.size, dtype=np.int64)[:, None]
        tap = np.arange(self.samples, dtype=np.int64)
        if self.adaptive:
            edges = begin * self.source // self.size
            end = ((begin + 1) * self.source + self.size - 1) // self.size
            points = edges + tap
            valid = points < end
            size = end - edges
        else:
            points = begin * self.step - self.pad + tap * self.dilation
            valid = (points >= 0) & (points < self.source)
            # A ceil-mode bin may extend beyond the explicit high pad.
            count = (points < self.source + self.pad) if include_pad else valid
            size = count.sum(axis=1, keepdims=True)
        need(bool(valid.any(axis=1).all()), "pooling bin has no valid samples")
        return points, valid, size[:, 0]


def _fixed_axes(source, args):
    rank = len(source)
    taps = _vector(args["kernel_size"], rank, "kernel")
    steps = _vector(args["stride"] or taps, rank, "stride")
    padding = _vector(args["padding"], rank, "padding", 0)
    dilation = _vector(args.get("dilation", 1), rank, "dilation")
    ceil = args["ceil_mode"]
    need(type(ceil) is bool, "invalid pool ceil mode")
    return tuple(_Axis.fixed(*items, ceil) for items in zip(source, taps, steps, padding, dilation, strict=True))


def _constant(ctx, data):
    tensor = Tensor.from_array(np.asarray(data))
    key = tensor.type, tensor.data
    if key not in ctx.constants:
        name = ctx.builder.constant(ctx.builder.fresh("pool"), tensor)
        ctx.constants[key] = Value(name, tensor.type)
    return ctx.constants[key]


@dataclass(frozen=True, slots=True)
class _Table:
    """Row-major spatial addresses, shared across batch and channels."""

    sites: Value
    mask: Value | None
    divisor: Value | None

    @classmethod
    def build(cls, ctx, axes, maximum, include, override):
        count = math.prod(a.size for a in axes)
        width = math.prod(a.samples for a in axes)
        need(count * width <= _MAX_TAPS, "pooling gather table exceeds the static tap budget")
        shape = tuple(a.size for a in axes) + tuple(a.samples for a in axes)
        rank = len(axes)
        index = np.zeros(shape, np.int64)
        mask = np.ones(shape, np.bool_)
        divisor = np.ones(shape[:rank], np.int64)
        for axis, definition in enumerate(axes):
            addresses, valid, factors = definition.rows(include)
            part = [1] * (2 * rank)
            part[axis], part[axis + rank] = addresses.shape
            # Invalid (padding) coordinates need no physical address.
            index *= definition.source
            index += np.where(valid, addresses, 0).reshape(part)
            mask &= valid.reshape(part)
            divisor *= factors.reshape(part[:rank])
        index = index.reshape(count, width)
        mask = mask.reshape(count, width)
        if maximum:
            # Compress valid sites stably. Repeat the last valid site
            # instead of injecting a numeric sentinel. This preserves
            # first ties for finite data and the last NaN convention.
            order = np.cumsum(mask, axis=1) - 1
            rows, cols = np.nonzero(mask)
            last = (width - 1) - mask[:, ::-1].argmax(axis=1)
            dense = np.broadcast_to(index[np.arange(count), last, None], index.shape).copy()
            dense[rows, order[rows, cols]] = index[rows, cols]
            return cls(_constant(ctx, dense.astype(np.int32)), None, None)
        if override is not None:
            need(type(override) is int and 0 < override < (1 << 31), "invalid pool divisor")
            divisor.fill(override)
        return cls(_constant(ctx, index.astype(np.int32)), None if mask.all() else _constant(ctx, mask),
                   _constant(ctx, divisor.reshape(count).astype(np.float32)))


def _winner(ctx, cells):
    """PyTorch keeps the first equal maximum, but replaces a previous NaN."""
    values = ctx.wide(cells)
    first = ctx.emit("argmax", values, axis=-1, keepdims=True)
    missing = ctx.emit("isnan", values)
    any_missing = ctx.reduce("any", missing, -1)
    reverse = ctx.emit("reverse", ctx.cast(missing, DType.FP32), axes=(cells.rank - 1,))
    last = ctx.emit("argmax", reverse, axis=-1, keepdims=True)
    position = ctx.emit("sub", ctx.constant(cells.shape[-1] - 1, DType.I32), last)
    return ctx.choose(any_missing, position, first)


def _sample(ctx, x, table, target, with_indices):
    columns = table.sites.shape[0]
    rows = math.prod(target) // columns
    signals = ctx.reshape(x, (rows, -1))
    cells = ctx.emit("gather", signals, table.sites, axis=1)
    if table.divisor is not None:
        if table.mask is not None:
            cells = ctx.choose(table.mask, cells, 0.)
        total = ctx.reduce("sum", ctx.wide(cells), -1, keep=False)
        output = ctx.cast(ctx.div(total, table.divisor), x.dtype)
        return ctx.emit("reshape", output, shape=target)
    winner = _winner(ctx, cells)
    values = ctx.emit("take_along_axis", cells, winner, axis=2)
    output = ctx.emit("reshape", values, shape=target)
    if not with_indices:
        return output
    addresses = ctx.expand(table.sites, cells.shape)
    ids = ctx.emit("take_along_axis", addresses, winner, axis=2)
    return output, replace(ctx.emit("reshape", ids, shape=target), index64=True)


def _scatter(ctx, x, grad, table, winners, size):
    rows = x.spec.numel // size
    contribution = ctx.reshape(ctx.wide(grad), (rows, -1))
    if winners is not None:
        need(winners.shape == grad.shape, "pooling index shape differs from the upstream")
        ids = ctx.reshape(indices(winners), contribution.shape)
    else:
        scaled = ctx.div(contribution, table.divisor)
        shape = (rows, *table.sites.shape)
        cells = ctx.expand(ctx.reshape(scaled, (*scaled.shape, 1)), shape)
        if table.mask is not None:
            cells = ctx.choose(table.mask, cells, 0.)
        contribution = ctx.reshape(cells, (rows, -1))
        ids = ctx.expand(ctx.reshape(table.sites, (1, -1)), contribution.shape)
    zero = ctx.emit("fill", shape=(rows, size), value=0., dtype="fp32")
    result = ctx.emit("scatter_add", zero, ids, contribution, axis=1)
    return ctx.emit("reshape", ctx.cast(result, x.dtype), shape=x.shape)


def pooling(ctx, call):
    call.args()
    name, args = call.name, call.values
    backward = name.endswith("_backward")
    base = name.removesuffix("_backward")
    rank = int(base.removesuffix("_with_indices")[-2])
    maximum = "max" in base
    adaptive = base in _ADAPTIVE
    with_indices = maximum and (adaptive or base.endswith("_with_indices"))
    x = floating(args["self"])
    need(x.rank in (rank + 1, rank + 2), "invalid pool input rank")
    source = x.shape[-rank:]
    need(math.prod(source) <= DType.I32.bounds[1], "pool addresses exceed i32")
    grad = floating(args["grad_output"]) if backward else None
    if adaptive:
        target = grad.shape[-rank:] if backward else _vector(args["output_size"], rank, "pool size")
        axes = tuple(_Axis.bins(n, k) for n, k in zip(source, target, strict=True))
    else:
        axes = _fixed_axes(source, args)
        target = tuple(a.size for a in axes)
    shape = (*x.shape[:-rank], *target)
    if backward:
        need(grad.shape == shape and grad.dtype == x.dtype, "incompatible pooling upstream")
        if maximum:
            need(with_indices, "maximum pullback requires saved indices")
            return _scatter(ctx, x, grad, None, args["indices"], math.prod(source))
    include = args.get("count_include_pad", False)
    need(type(include) is bool, "invalid include_pad")
    table = _Table.build(ctx, axes, maximum, include, args.get("divisor_override"))
    if backward:
        return _scatter(ctx, x, grad, table, None, math.prod(source))
    return _sample(ctx, x, table, shape, with_indices)
