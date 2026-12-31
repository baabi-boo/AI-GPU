# SPDX-License-Identifier: Apache-2.0
"""Bounded host operand packing and exact split-reduction assembly for DXA."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterator

import numpy as np

from ..ir import ArithmeticFault, DType, InvalidIR, Node, Tensor
from ..reference.arithmetic import activate
from ..reference.neural import finish_product, matmul_sides
from .tiles import Launch, TilePlan


@dataclass(frozen=True, slots=True)
class Panels:
    launch: Launch
    left: bytes
    right: bytes

    def __post_init__(self):
        shape = self.launch.shape
        if type(self.left) is not bytes or len(self.left) != shape.m * shape.k:
            raise InvalidIR("DXA left panel byte mismatch")
        if type(self.right) is not bytes or len(self.right) != shape.k * shape.n:
            raise InvalidIR("DXA right panel byte mismatch")


def _matrix_panels(plan: TilePlan, node: Node, args: tuple[Tensor, ...]) -> Iterator[Panels]:
    x, w = matmul_sides(node, args)
    left = np.broadcast_to(x, plan.batch + (plan.matrix.m, plan.matrix.k))
    right = np.broadcast_to(w, plan.batch + (plan.matrix.k, plan.matrix.n))
    for launch in plan.launches():
        index = np.unravel_index(launch.instance, plan.batch)
        a = left[index][launch.rows, launch.reduction]
        b = right[index][launch.reduction, launch.cols]
        yield Panels(launch, a.tobytes(order="C"), b.tobytes(order="C"))


def _conv_panels(plan: TilePlan, node: Node, args: tuple[Tensor, ...]) -> Iterator[Panels]:
    x = args[0].array()
    w = args[1].array()
    _, _, out_h, out_w = node.type.shape
    _, channels, kh, kw = w.shape
    opts = node.options
    top, left, _, _ = opts["padding"]
    stride_y, stride_x = opts["stride"]
    dil_y, dil_x = opts["dilation"]
    for launch in plan.launches():
        # Materialize only this panel, even for heavily padded or dilated input.
        spatial = np.arange(launch.row, launch.rows.stop, dtype=np.int64)
        batch, rem = np.divmod(spatial, out_h * out_w)
        output_y, output_x = np.divmod(rem, out_w)
        depth = np.arange(launch.depth, launch.reduction.stop, dtype=np.int64)
        channel, kernel_index = np.divmod(depth, kh * kw)
        ky, kx = np.divmod(kernel_index, kw)
        iy = output_y[:, None] * stride_y + ky * dil_y - top
        ix = output_x[:, None] * stride_x + kx * dil_x - left
        valid = (iy >= 0) & (iy < x.shape[2]) & (ix >= 0) & (ix < x.shape[3])
        rows, cols = np.nonzero(valid)
        a = np.zeros((launch.shape.m, launch.shape.k), dtype=np.int8)
        ci = channel[cols] + launch.instance * channels
        a[rows, cols] = x[batch[rows], ci, iy[rows, cols], ix[rows, cols]]
        co = np.arange(launch.col, launch.cols.stop) + launch.instance * plan.matrix.n
        b = w[co[None, :], channel[:, None], ky[:, None], kx[:, None]]
        yield Panels(launch, a.tobytes(order="C"), b.tobytes(order="C"))


def panels(plan: TilePlan, node: Node, args: tuple[Tensor, ...]) -> Iterator[Panels]:
    if node.name != plan.output or node.kind != plan.kind:
        raise InvalidIR("wrong product plan")
    if len(args) != len(node.inputs) or not all(t.type.dtype == DType.I8 for t in args[:2]):
        raise InvalidIR("expected two signed INT8 operands")
    if node.kind == "matmul":
        yield from _matrix_panels(plan, node, args)
    else:
        yield from _conv_panels(plan, node, args)


class Assembly:
    """Require ordered, exact-once contributions, including the final depth tail."""

    def __init__(self, plan: TilePlan):
        self.plan = plan
        self._iterator = plan.launches()
        self._next = next(self._iterator)
        self._values = np.zeros((plan.instances, plan.matrix.m, plan.matrix.n), dtype=np.int64)

    def add(self, launch: Launch, payload: bytes):
        if launch != self._next or self._next is None:
            raise InvalidIR("misordered, duplicate or unexpected matrix result")
        rows, cols = launch.shape.m, launch.shape.n
        if type(payload) is not bytes or len(payload) != rows * cols * 4:
            raise InvalidIR("DXA result byte count mismatch")
        part = np.frombuffer(payload, dtype="<i4").reshape(rows, cols)
        max_contribution = launch.shape.k * 16384
        if part.min() < -max_contribution or part.max() > max_contribution:
            raise ArithmeticFault("DXA partial exceeds INT8 product bounds")
        target = self._values[launch.instance, launch.rows, launch.cols]
        total = target + part
        low, high = DType.I32.bounds
        if total.min() < low or total.max() > high:
            raise ArithmeticFault("host split reduction exceeds INT32")
        target[:] = total
        self._next = next(self._iterator, None)

    def finish(self, node: Node, args: tuple[Tensor, ...]) -> Tensor:
        if self._next is not None:
            raise InvalidIR("missing matrix contribution")
        if self.plan.kind != node.kind or self.plan.output != node.name:
            raise InvalidIR("result plan and node disagree")
        if node.kind == "matmul":
            return finish_product(node, args, self._values.reshape(node.type.shape))
        samples, channels, height, width = node.type.shape
        groups = self.plan.instances
        co = channels // groups
        result = self._values.reshape(groups, samples, height, width, co)
        result = result.transpose(1, 0, 4, 2, 3).reshape(node.type.shape)
        if len(args) == 3:
            result = result + args[2].array()[None, :, None, None]
            low, high = DType.I32.bounds
            if result.min() < low or result.max() > high:
                raise ArithmeticFault("host convolution bias addition exceeds INT32")
        return Tensor.from_array(activate(node.options["activation"], result), node.type)


def execute_product(plan: TilePlan, node: Node, args: tuple[Tensor, ...],
                    launch: Callable[[Panels], bytes]) -> Tensor:
    result = Assembly(plan)
    for pair in panels(plan, node, args):
        result.add(pair.launch, launch(pair))
    return result.finish(node, args)
