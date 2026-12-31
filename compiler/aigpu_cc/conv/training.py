# SPDX-License-Identifier: Apache-2.0
"""Build training and transposed-convolution graphs from ordinary typed SSA values."""

from __future__ import annotations

from dataclasses import dataclass
import math

from ..ir import Builder, DType, InvalidIR, Layout, infer
from ..ir.types import MAX_DIM, integer
from .spatial import transpose_length


@dataclass(frozen=True, slots=True)
class Gradients:
    dx: str
    dw: str
    db: str | None

    def outputs(self):
        return (self.dx, self.dw) if self.db is None else (self.dx, self.dw, self.db)


@dataclass(frozen=True, slots=True)
class Training:
    output: str
    preactivation: str
    gradient: str
    gradients: Gradients

    def outputs(self):
        return (self.output, *self.gradients.outputs())


def backward(builder: Builder, x: str, w: str, gradient: str, *, bias: bool = False,
             groups=1, stride=(1, 1), padding=(0, 0, 0, 0), dilation=(1, 1)):
    """Given the gradient at preactivation, append the two adjoints and optional bias sum."""
    if type(builder) is not Builder or type(bias) is not bool:
        raise InvalidIR("expected a graph builder and boolean bias selection")
    image, filters, dy = map(builder.type, (x, w, gradient))
    if not image.dtype.floating or image.dtype != filters.dtype:
        raise InvalidIR("training requires matching floating activation and filter dtypes")
    params = dict(groups=groups, stride=stride, padding=padding, dilation=dilation)
    target, _ = infer("conv2d", (image, filters), params)
    if dy.shape != target.shape or dy.dtype not in (image.dtype, DType.FP32):
        raise InvalidIR(f"expected preactivation gradient shape {target.shape} and operand or fp32 dtype")
    dx = builder.op("conv2d_dx", gradient, w, input_shape=image.shape, layout=image.layout, **params)
    dw = builder.op("conv2d_dw", x, gradient, filter_shape=filters.shape, layout=filters.layout, **params)
    db = builder.op("sum", gradient, axes=(0, 2, 3)) if bias else None
    return Gradients(dx, dw, db)


def _pullback(b, activation, gradient, z):
    """The derivative is taken at the preactivation with ReLU'(0) = 0."""
    if activation == "none":
        return gradient
    op = b.op
    dy = gradient if b.type(gradient).dtype is DType.FP32 else op("cast", gradient, dtype="fp32")

    def constant(value):
        return op("fill", dtype="fp32", shape=(), value=value)

    if activation == "relu":
        zero = constant(0.)
        return op("where", op("gt", z, zero), dy, zero)
    one = constant(1.)
    if activation == "silu":
        # sigma(-z) retains the small positive tail when sigma(z) rounds to one.
        positive = op("sigmoid", z)
        negative = op("sigmoid", op("neg", z))
        derivative = op("mul", positive, op("add", one, op("mul", z, negative)))
    elif activation == "gelu":
        scaled = op("mul", z, constant(math.sqrt(0.5)))
        cdf = op("mul", constant(.5), op("add", one, op("erf", scaled)))
        power = op("mul", op("square", z), constant(-.5))
        density = op("mul", constant(1/math.sqrt(2*math.pi)), op("exp", power))
        derivative = op("add", cdf, op("mul", z, density))
    else:
        raise InvalidIR(f"no convolution derivative for {activation}")
    return op("mul", dy, derivative)


def training(builder: Builder, x: str, w: str, gradient: str, *, bias: str | None = None,
             activation="none", narrow=False, groups=1, stride=(1, 1), padding=(0, 0, 0, 0),
             dilation=(1, 1)):
    """Append forward and backward operators with an optional explicit adjoint cast.

    The upstream gradient is taken at the activated output. Setting
    narrow=True converts its pullback to the forward operand dtype
    before all three parameter and input reductions.
    """
    if type(builder) is not Builder or type(narrow) is not bool:
        raise InvalidIR("expected a graph builder and boolean gradient cast control")
    args = (x, w) if bias is None else (x, w, bias)
    params = dict(groups=groups, stride=stride, padding=padding, dilation=dilation)
    ins = tuple(map(builder.type, args))
    if not ins[0].dtype.floating:
        raise InvalidIR("convolution training requires floating operands")
    target, _ = infer("conv2d", ins, dict(activation=activation, **params))
    sensitivity = builder.type(gradient)
    if sensitivity.shape != target.shape or sensitivity.dtype not in (ins[0].dtype, DType.FP32):
        raise InvalidIR(f"expected upstream gradient shape {target.shape} and operand or fp32 dtype")
    z = builder.op("conv2d", *args, **params)
    output = z if activation == "none" else builder.op(activation, z)
    dy = _pullback(builder, activation, gradient, z)
    if narrow and builder.type(dy).dtype != ins[0].dtype:
        dy = builder.op("cast", dy, dtype=ins[0].dtype)
    gradients = backward(builder, x, w, dy, bias=bias is not None, **params)
    return Training(output, z, dy, gradients)


def transpose(builder: Builder, source: str, weights: str, *, groups=1, stride=(1, 1),
              padding=(0, 0, 0, 0), dilation=(1, 1), output_padding=(0, 0),
              layout: Layout | str = Layout.ROW, name=None):
    """Transpose a linear convolution with an explicit stride remainder in each dimension."""
    if type(builder) is not Builder:
        raise InvalidIR("expected a graph builder")
    x, w = map(builder.type, (source, weights))
    if x.rank != 4 or w.rank != 4:
        raise InvalidIR("transposed convolution requires rank-four tensors")
    integer(groups, "groups", 1, MAX_DIM)
    for values, length in ((stride, 2), (dilation, 2), (output_padding, 2), (padding, 4)):
        if type(values) not in (tuple, list) or len(values) != length:
            raise InvalidIR("incorrect transposed convolution spatial arguments")
    size = tuple(transpose_length(x.shape[2+i], w.shape[2+i], stride=stride[i],
                                  dilation=dilation[i], before=padding[i], after=padding[i+2],
                                  output_padding=output_padding[i]) for i in range(2))
    target = (x.shape[0], w.shape[1]*groups, *size)
    return builder.op("conv2d_dx", source, weights, input_shape=target, layout=layout,
                      groups=groups, stride=stride, padding=padding, dilation=dilation, name=name)
