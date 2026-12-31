# SPDX-License-Identifier: Apache-2.0
"""Typed NCHW/OIHW forward and adjoint convolution problems."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math

from ..ir import DType, InvalidIR, Layout, Node, Tensor, TensorType
from ..ir.attributes import AttrReader
from ..ir.neural import _spatial_output, require_fp
from ..ir.shape import check_arity
from .spatial import Axis


class Direction(str, Enum):
    FORWARD = "conv2d"
    DATA = "conv2d_dx"
    FILTER = "conv2d_dw"


def infer_gradient(kind: str, inputs: tuple[TensorType, ...], attrs: AttrReader):
    """Recover forward geometry using the target shape to disambiguate stride remainders."""
    check_arity(inputs, 2)
    layout = Layout(attrs.option("layout", tuple(t.value for t in Layout), "row"))
    if kind == "conv2d_dx":
        dy, w = inputs
        x = TensorType(attrs.dims("input_shape", size=4, minimum=1), w.dtype, layout)
        target = x
    elif kind == "conv2d_dw":
        x, dy = inputs
        w = TensorType(attrs.dims("filter_shape", size=4, minimum=1), x.dtype, layout)
        target = w
    else:
        raise InvalidIR(f"unknown convolution gradient {kind}")
    if x.rank != 4 or w.rank != 4 or dy.rank != 4:
        raise InvalidIR("convolution gradients require NCHW activations and OIHW filters")
    require_fp(target)
    if dy.dtype not in (target.dtype, DType.FP32):
        raise InvalidIR("the preactivation gradient must have operand dtype or fp32")
    groups = attrs.int("groups", 1, x.shape[1], default=1)
    if w.shape[0] % groups or w.shape[1]*groups != x.shape[1]:
        raise InvalidIR("invalid grouped gradient channel counts")
    expected = _spatial_output(x, w.shape[0], w.shape[2:], attrs, convolution=True)
    if expected != dy.shape:
        raise InvalidIR(f"expected preactivation gradient shape {expected}, got {dy.shape}")
    return target.cast(DType.FP32)


@dataclass(frozen=True, slots=True)
class Problem:
    operation: Node
    inputs: tuple[TensorType, ...]
    direction: Direction = field(init=False)
    x: TensorType = field(init=False)
    w: TensorType = field(init=False)
    y: TensorType = field(init=False)
    groups: int = field(init=False)
    height: Axis = field(init=False)
    width: Axis = field(init=False)

    def __post_init__(self):
        op = self.operation
        if type(op) is not Node or op.kind not in tuple(d.value for d in Direction):
            raise InvalidIR("expected conv2d, conv2d_dx or conv2d_dw")
        if (type(self.inputs) is not tuple or len(self.inputs) != len(op.inputs)
                or any(type(t) is not TensorType for t in self.inputs)):
            raise InvalidIR("expected convolution operand types in argument order")
        args = dict(zip(op.inputs, self.inputs))
        if tuple(args[key] for key in op.inputs) != self.inputs or op.checked(args) != op:
            raise InvalidIR("convolution requires canonical attributes and consistent types")
        direction = Direction(op.kind)
        if direction is Direction.FORWARD:
            x, w = self.inputs[:2]
            y = op.type
        elif direction is Direction.DATA:
            y, w = self.inputs
            x = op.type
        else:
            x, y = self.inputs
            w = op.type
        params = op.options
        padding = params["padding"]

        def spatial(i):
            axis = Axis(x.shape[i+2], w.shape[i+2], params["stride"][i], params["dilation"][i],
                        padding[i], padding[i+2])
            if axis.outputs != y.shape[i+2]:
                raise InvalidIR("convolution output disagrees with spatial geometry")
            return axis

        object.__setattr__(self, "direction", direction)
        object.__setattr__(self, "groups", params["groups"])
        object.__setattr__(self, "x", x)
        object.__setattr__(self, "w", w)
        object.__setattr__(self, "y", y)
        object.__setattr__(self, "height", spatial(0))
        object.__setattr__(self, "width", spatial(1))
        if self.groups*self.m*self.n != op.type.numel or self.products < self.valid_products:
            raise InvalidIR("implicit contraction does not cover the output")

    @property
    def activation(self):
        return self.operation.options.get("activation", "none")

    @property
    def bias(self):
        return self.inputs[2] if len(self.inputs) == 3 else None

    @property
    def batch(self):
        return self.x.shape[0]

    @property
    def channels(self):
        """Input channels per group."""
        return self.w.shape[1]

    @property
    def filters(self):
        """Output channels per group."""
        return self.w.shape[0] // self.groups

    @property
    def m(self):
        return self.channels if self.direction is Direction.DATA else self.filters

    @property
    def n(self):
        if self.direction is Direction.DATA:
            return self.batch*self.height.length*self.width.length
        if self.direction is Direction.FILTER:
            return math.prod(self.w.shape[1:])
        return self.batch*self.height.outputs*self.width.outputs

    @property
    def k(self):
        if self.direction is Direction.DATA:
            return self.filters*self.height.taps*self.width.taps
        if self.direction is Direction.FILTER:
            return self.batch*self.height.outputs*self.width.outputs
        return math.prod(self.w.shape[1:])

    @property
    def products(self):
        return self.operation.type.numel*self.k

    @property
    def valid_products(self):
        """The three directions traverse exactly the same unpadded scalar edges."""
        return (self.height.valid*self.width.valid*self.batch*self.channels*self.filters*self.groups)

    @property
    def work(self):
        return 2*self.products + (len(self.inputs) == 3)*self.operation.type.numel

    @property
    def tcu(self):
        return (self.inputs[0].dtype is self.inputs[1].dtype
                and self.inputs[0].dtype in (DType.FP16, DType.BF16, DType.I8))

    def check(self, args):
        if (type(args) is not tuple or any(type(t) is not Tensor for t in args)
                or tuple(t.type for t in args) != self.inputs):
            raise InvalidIR("convolution inputs differ from the problem types")
        named = dict(zip(self.operation.inputs, args))
        if tuple(named[key] for key in self.operation.inputs) != args:
            raise InvalidIR("aliased convolution inputs differ")

    def describe(self):
        return {
            "name": self.operation.name, "direction": self.direction.value,
            "operands": [{"name": name, "type": str(t)}
                         for name, t in zip(self.operation.inputs, self.inputs)],
            "result": str(self.operation.type), "activation": self.activation,
            "groups": self.groups, "batch": self.batch,
            "channels_per_group": self.channels, "filters_per_group": self.filters,
            "rows": self.height.describe(), "columns": self.width.describe(),
            "m": self.m, "n": self.n, "k": self.k, "valid_products": self.valid_products,
            "padded_products": self.products-self.valid_products, "tcu_eligible": self.tcu,
        }
