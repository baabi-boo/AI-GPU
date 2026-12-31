# SPDX-License-Identifier: Apache-2.0
"""Lower direct and transposed ATen convolutions and their first derivatives."""

from __future__ import annotations

from dataclasses import dataclass

from .builder import floating
from .movement import _element
from .types import need


_DIRECT = {"conv1d", "conv2d", "conv3d"}
_REVERSE = {"conv_transpose1d", "conv_transpose2d", "conv_transpose3d"}
CONVOLUTIONS = _DIRECT | _REVERSE | {"convolution", "convolution_backward"}


def _vector(items, rank, label, minimum=1):
    if type(items) is int:
        items = (items,)
    need(isinstance(items, (list, tuple)) and len(items) in (1, rank)
         and all(type(i) is int and minimum <= i < (1 << 31) for i in items),
         f"invalid convolution {label}")
    return tuple(items) if len(items) == rank else tuple(items) * rank


def _padding(value, taps, stride, dilation):
    rank = len(taps)
    if not isinstance(value, str):
        cells = _vector(value, rank, "padding", 0)
        return cells, cells
    if value == "valid":
        return (0,) * rank, (0,) * rank
    need(value == "same" and max(stride) == 1, "strided same convolution is unsupported")
    total = tuple((k - 1) * d for k, d in zip(taps, dilation, strict=True))
    return tuple(n // 2 for n in total), tuple(n - n // 2 for n in total)


def _matrix_shape(shape):
    # A one-dimensional convolution has one row per signal. A volume
    # becomes a static sum of convolutions on selected depth planes.
    return (*shape[:2], 1, shape[-1]) if len(shape) == 3 else (*shape[:2], *shape[-2:])


def _rank_two(items, missing):
    return (missing, items[0]) if len(items) == 1 else items[-2:]


@dataclass(frozen=True, slots=True)
class _Relation:
    """The same linear map describes a forward and its two adjoints."""

    image: tuple
    kernel: tuple
    output: tuple
    groups: int
    stride: tuple
    dilation: tuple
    before: tuple
    after: tuple
    transposed: bool

    @property
    def rank(self):
        return len(self.stride)

    @property
    def options(self):
        return dict(groups=self.groups, stride=_rank_two(self.stride, 1),
                    padding=(*_rank_two(self.before, 0), *_rank_two(self.after, 0)),
                    dilation=_rank_two(self.dilation, 1))

    @classmethod
    def parse(cls, data, x, weight, transposed):
        rank = weight.rank - 2
        need(1 <= rank <= 3 and x.rank == weight.rank, "incompatible convolution rank")
        need(type(transposed) is bool and x.dtype == weight.dtype, "convolution operand dtypes differ")
        groups = data["groups"]
        need(type(groups) is int and groups > 0 and weight.shape[0] % groups == 0,
             "invalid convolution group count")
        taps = weight.shape[2:]
        stride = _vector(data["stride"], rank, "stride")
        dilation = _vector(data["dilation"], rank, "dilation")
        before, after = _padding(data["padding"], taps, stride, dilation)
        extra = _vector(data.get("output_padding", 0), rank, "output padding", 0)
        need(transposed or not any(extra), "unexpected direct convolution output padding")
        channels = weight.shape[1] * groups
        filters = weight.shape[0]
        need(x.shape[1] == (filters if transposed else channels), "unexpected convolution input channels")
        result = [x.shape[0], channels if transposed else filters]
        for n, k, s, d, left, right, out in zip(x.shape[2:], taps, stride, dilation,
                                                before, after, extra, strict=True):
            extent = (k - 1) * d + 1
            need(out < s, "output padding must be smaller than the stride")
            if transposed:
                size = (n - 1) * s + extent + out - left - right
            else:
                size = (n + left + right - extent) // s + 1
            need(0 < size < (1 << 31), "invalid convolution output dimensions")
            result.append(size)
        image, output = (tuple(result), x.shape) if transposed else (x.shape, tuple(result))
        if rank == 3:
            # Bound graph expansion before constructing even the slice
            # nodes. The graph-wide size and byte checks also apply.
            need(output[2] * taps[0] <= 512 and image[2] <= 512,
                 "3D convolution exceeds the depth-plane expansion limit")
        return cls(image, weight.shape, output, groups, stride, dilation, before, after, transposed)

    def edges(self):
        for target in range(self.output[2]):
            first = target * self.stride[0] - self.before[0]
            for tap in range(self.kernel[2]):
                source = first + tap * self.dilation[0]
                if 0 <= source < self.image[2]:
                    yield source, tap, target


class _Lowering:
    def __init__(self, ctx, problem):
        self.ctx = ctx
        self.problem = problem
        self.planes = {}

    def _slice(self, tensor, depth):
        key = tensor.name, depth
        if key not in self.planes:
            self.planes[key] = _element(self.ctx, tensor, 2, depth)
        return self.planes[key]

    def _products(self, target, left, right, bias=None):
        ctx, p = self.ctx, self.problem
        if target == 0:
            return ctx.emit("conv2d_dx", left, right, input_shape=_matrix_shape(p.image), **p.options)
        if target == 1:
            return ctx.emit("conv2d_dw", left, right, filter_shape=_matrix_shape(p.kernel), **p.options)
        args = (left, right) if bias is None else (left, right, ctx.wide(bias))
        return ctx.emit("conv2d", *args, **p.options)

    def _volume(self, target, left, right, shape):
        # Forward consumes (image, kernel). dx consumes (dy, kernel),
        # and dw consumes (image, dy). Only the destination changes.
        ctx = self.ctx
        first, second = ((2, 1), (0, 2), (0, 1))[target]
        terms = [[] for _ in range(shape[2])]
        for indices in self.problem.edges():
            a = self._slice(left, indices[first])
            b = self._slice(right, indices[second])
            terms[indices[target]].append(self._products(target, a, b))
        planes = []
        zero = None
        for products in terms:
            if not products:
                if zero is None:
                    zero = ctx.emit("fill", shape=_matrix_shape(shape), value=0., dtype="fp32")
                planes.append(zero)
            else:
                value = products[0]
                for extra in products[1:]:
                    value = ctx.add(value, extra)
                planes.append(value)
        return ctx.emit("stack", *planes, axis=2)

    def compute(self, target, left, right, bias=None):
        ctx, p = self.ctx, self.problem
        shape = (p.image, p.kernel, p.output)[target]
        if bias is not None:
            need(bias.shape == (shape[1],) and bias.dtype == left.dtype, "invalid convolution bias")
        if p.rank == 3:
            value = self._volume(target, left, right, shape)
        else:
            if p.rank == 1:
                left = ctx.reshape(left, _matrix_shape(left.shape))
                right = ctx.reshape(right, _matrix_shape(right.shape))
            fuse = bias is not None and target == 2
            value = self._products(target, left, right, bias if fuse else None)
            if fuse:
                bias = None
            if p.rank == 1:
                value = ctx.reshape(value, shape)
        if bias is not None:
            value = ctx.add(value, ctx.reshape(ctx.wide(bias), (1, shape[1]) + (1,) * p.rank))
        result = ctx.cast(value, left.dtype)
        need(result.shape == shape, "convolution output shape disagrees with the linear map")
        return result

    def forward(self, x, weight, bias):
        return self.compute(0 if self.problem.transposed else 2, x, weight, bias)

    def backward(self, x, weight, dy, selected, bias_sizes):
        p = self.problem
        target = p.image if p.transposed else p.output
        need(dy.shape == target and dy.dtype == x.dtype, "incorrect convolution upstream")
        need(isinstance(selected, (list, tuple)) and len(selected) == 3
             and all(type(v) is bool for v in selected), "invalid convolution output selection")
        dx = dw = db = None
        if selected[0]:
            dx = self.compute(2 if p.transposed else 0, dy, weight)
        if selected[1]:
            a, b = (dy, x) if p.transposed else (x, dy)
            dw = self.compute(1, a, b)
        if selected[2]:
            need(bias_sizes is None or tuple(bias_sizes) == (target[1],), "unexpected bias gradient shape")
            axes = (0, *range(2, dy.rank))
            reduced = self.ctx.reduce("sum", self.ctx.wide(dy), axes, keep=False)
            db = self.ctx.cast(reduced, dy.dtype)
        return dx, dw, db


def convolution(ctx, call):
    name = call.name
    plain = name in _DIRECT | _REVERSE
    if name in _DIRECT:
        call.args("default", "padding")
    elif name in _REVERSE:
        call.args("default", "input")
    else:
        call.args()
    args = call.values
    x = floating(args["input"])
    weight = floating(args["weight"])
    transposed = name in _REVERSE if plain else args["transposed"]
    single = plain and x.rank + 1 == weight.rank
    if plain:
        need(int(name[-2]) == weight.rank - 2, "filter rank disagrees with convolution operator")
    if single:
        x = ctx.reshape(x, (1, *x.shape))
    plan = _Lowering(ctx, _Relation.parse(args, x, weight, transposed))
    if name == "convolution_backward":
        return plan.backward(x, weight, floating(args["grad_output"]), args["output_mask"], args["bias_sizes"])
    result = plan.forward(x, weight, args["bias"])
    if single:
        result = ctx.reshape(result, result.shape[1:])
    return ctx.emit("copy", result) if result.views else result
