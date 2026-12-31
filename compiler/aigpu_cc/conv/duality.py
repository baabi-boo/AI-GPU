# SPDX-License-Identifier: Apache-2.0
"""Independent dyadic audit of a convolution's two linear adjoints.

In real arithmetic, dot(y-b, dy), dot(x, dx), and dot(w, dw) all sum
the same unpadded triple products. Rounding, an indexing error or a
stale gradient can perturb any of those three observations. Accumulate
the exact products separately per convolution group so that opposite
errors in unrelated groups cannot cancel one another.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import sys

import numpy as np

from ..ir import ArithmeticFault, DType, Graph, InvalidIR, Tensor
from ..ir.types import check_name, integer
from .signature import Direction, Problem


@dataclass(frozen=True, slots=True)
class AuditLimits:
    """Hard caps on CPU work and report size, independent of device work admission."""

    max_elements: int = 524288
    max_products: int = 1048576
    max_groups: int = 256

    def __post_init__(self):
        integer(self.max_elements, "duality elements", 1, 1 << 28)
        integer(self.max_products, "duality products", 1, 1 << 32)
        integer(self.max_groups, "duality groups", 1, 65536)


def _geometry(problem):
    return (problem.x.shape, problem.w.shape, problem.y.shape, problem.groups, problem.height, problem.width)


@dataclass(frozen=True, slots=True)
class Triplet:
    forward: Problem
    data: Problem
    filters: Problem

    def __post_init__(self):
        parts = (self.forward, self.data, self.filters)
        if (any(type(p) is not Problem for p in parts)
                or tuple(p.direction for p in parts) != (Direction.FORWARD, Direction.DATA, Direction.FILTER)):
            raise InvalidIR("expected one forward, input-adjoint and filter-adjoint problem")
        if self.forward.activation != "none" or not self.forward.x.dtype.floating:
            raise InvalidIR("duality requires an affine floating convolution before activation")
        if len(set(map(_geometry, parts))) != 1:
            raise InvalidIR("the three convolutions must agree on spatial geometry")
        x, w = self.forward.operation.inputs[:2]
        dy, weights = self.data.operation.inputs
        image, gradient = self.filters.operation.inputs
        if (x, w, dy) != (image, weights, gradient):
            raise InvalidIR("the three operations do not share the same x, w and dy")
        if (self.forward.x != self.filters.x or self.forward.w != self.data.w
                or self.data.y != self.filters.y):
            raise InvalidIR("inconsistent spatial operand layouts or dtypes")
        names = tuple(p.operation.name for p in parts)
        sources = set((*self.forward.operation.inputs, dy))
        if len(set(names)) != 3 or set(names).intersection(sources):
            raise InvalidIR("expected separate forward and gradient results")

    @classmethod
    def find(cls, graph: Graph, *, forward=None, dx=None, dw=None):
        """Require explicit result names where the graph has multiple matching operators."""
        if type(graph) is not Graph:
            raise InvalidIR("expected a checked graph for the duality audit")

        def lookup(direction, name):
            if name is not None:
                check_name(name, "convolution operation")
            candidates = [n for n in graph.nodes if n.kind == direction.value and name in (None, n.name)]
            if len(candidates) != 1:
                raise InvalidIR(f"specify one {direction.value} result for the duality audit")
            node = candidates[0]
            return Problem(node, tuple(graph.types[k] for k in node.inputs))

        return cls(lookup(Direction.FORWARD, forward), lookup(Direction.DATA, dx), lookup(Direction.FILTER, dw))

    @property
    def arguments(self):
        return (*self.forward.operation.inputs, self.data.operation.inputs[0])

    @property
    def results(self):
        return (self.forward.operation.name, self.data.operation.name, self.filters.operation.name)

    @property
    def names(self):
        return tuple(dict.fromkeys((*self.arguments, *self.results)))

    @property
    def elements(self):
        p = self.forward
        return 2*(p.x.numel+p.w.numel+p.y.numel)+(p.bias.numel if p.bias else 0)

    def admit(self, limits):
        if type(limits) is not AuditLimits:
            raise InvalidIR("expected duality limits")
        if self.elements > limits.max_elements or self.forward.valid_products > limits.max_products:
            raise InvalidIR("duality exceeds element or product budget")
        if self.forward.groups > limits.max_groups:
            raise InvalidIR("duality exceeds group budget")

    def _validate(self, values):
        if not isinstance(values, Mapping) or any(name not in values for name in self.names):
            raise InvalidIR("missing primal or adjoint tensor in duality mapping")
        for problem in (self.forward, self.data, self.filters):
            problem.check(tuple(values[name] for name in problem.operation.inputs))
            result = values[problem.operation.name]
            if type(result) is not Tensor or result.type != problem.operation.type:
                raise InvalidIR(f"wrong result type for {problem.operation.name}")

    def audit(self, values: Mapping[str, Tensor], *, limits: AuditLimits = AuditLimits()):
        self.admit(limits)
        self._validate(values)
        op = self.forward
        images = {name: _Dyadic(name, values[name]) for name in self.names}
        x, w, *bias, dy = [images[k] for k in self.arguments]
        y, dx, dw = [images[k] for k in self.results]
        reports = []
        for group in range(op.groups):
            sections = _sections(op, group)
            truth, scale, products = _exact(op, group, x, w, dy)
            if products*op.groups != op.valid_products:
                raise InvalidIR("independent edge count differs from the convolution geometry")
            shifted = _pair(y, dy, sections[0], bias[0] if bias else None)
            data = _pair(x, dx, sections[1])
            filters = _pair(w, dw, sections[2])
            reports.append(Balance(group, truth, scale, products, shifted, data, filters))
        return Audit(self.results, self.elements, tuple(reports))


# Every finite binary32, binary16 and bfloat16 value is an integer
# multiple of 2^-149. Products of three use 2^-447 as their unit.
_BITS = 149
_UNIT = 1 << (3*_BITS)


class _Dyadic:
    """Read exact values without widening a complete BF16 tensor into temporary storage."""

    def __init__(self, name, tensor):
        spec = tensor.type
        encoding = "<u4" if spec.dtype is DType.FP32 else "<u2"
        flat = np.frombuffer(tensor.data, dtype=encoding)
        self.array = flat.reshape(spec.physical_shape).transpose(spec.storage_order)
        self.name = name
        self.half = spec.dtype is DType.FP16
        self.bfloat = spec.dtype is DType.BF16
        if not spec.dtype.floating:
            raise InvalidIR("duality tensors must be floating")

    def __getitem__(self, point):
        word = int(self.array[point])
        if self.half:
            # FP16 minimum subnormal is 2^-24.
            exponent, mantissa = divmod(word & 0x7fff, 1 << 10)
            if exponent == 31:
                raise ArithmeticFault(f"nonfinite {self.name} at {point}")
            significand = mantissa + (1024 if exponent else 0)
            shift = _BITS-24+max(0, exponent-1)
            sign = word >> 15
        else:
            if self.bfloat:
                word <<= 16
            exponent, mantissa = divmod(word & 0x7fffffff, 1 << 23)
            if exponent == 255:
                raise ArithmeticFault(f"nonfinite {self.name} at {point}")
            significand = mantissa + (1 << 23 if exponent else 0)
            shift = max(0, exponent-1)
            sign = word >> 31
        return (-significand if sign else significand) << shift


def _sections(p, group):
    channels = range(group*p.channels, (group+1)*p.channels)
    filters = range(group*p.filters, (group+1)*p.filters)
    images = range(p.batch)
    return ((images, filters), (images, channels), (filters, range(p.channels)))


def _pair(left, right, section, bias=None):
    total = 0
    height, width = left.array.shape[-2:]
    for i in section[0]:
        for j in section[1]:
            shift = bias[j] if bias is not None else 0
            for row in range(height):
                for col in range(width):
                    point = i, j, row, col
                    total += (left[point]-shift)*right[point]
    return total << _BITS


def _exact(p, group, x, w, dy):
    """Direct cross-correlation, independent of matrix order, packed lanes and tile shape."""
    h = p.height
    width = p.width
    total = norm = count = 0
    for n in range(p.batch):
        for f in range(group*p.filters, (group+1)*p.filters):
            for i in range(h.outputs):
                rows = h.window(i)
                if not rows:
                    continue
                for j in range(width.outputs):
                    cols = width.window(j)
                    if not cols:
                        continue
                    upstream = dy[n, f, i, j]
                    for c in range(p.channels):
                        channel = group*p.channels+c
                        for ky in rows:
                            y = i*h.stride+ky*h.dilation-h.before
                            for kx in cols:
                                z = j*width.stride+kx*width.dilation-width.before
                                token = x[n, channel, y, z]
                                product = upstream*token*w[f, c, ky, kx]
                                total += product
                                norm += abs(product)
                                count += 1
    return total, norm, count


def _threshold(value, name):
    if type(value) not in (int, float) or not 0 <= value <= sys.float_info.max:
        raise InvalidIR(f"expected finite, nonnegative {name}")
    return value.as_integer_ratio()


@dataclass(frozen=True, slots=True)
class Balance:
    group: int
    trilinear: int
    scale: int
    products: int
    forward: int
    input_gradient: int
    filter_gradient: int

    @property
    def worst(self):
        return max(abs(getattr(self, name)-self.trilinear)
                   for name in ("forward", "input_gradient", "filter_gradient"))

    def within(self, *, atol=0., rtol=0.):
        """Compare integer errors with atol + rtol * sum(abs(x*w*dy)) before rounding."""
        a, b = _threshold(atol, "absolute tolerance")
        r, s = _threshold(rtol, "relative tolerance")
        return self.worst*b*s <= a*s*_UNIT + r*b*self.scale

    def describe(self):
        result = {
            "group": self.group, "valid_products": self.products,
            "expected": self.trilinear/_UNIT, "sum_abs": self.scale/_UNIT,
            "max_error": self.worst/_UNIT,
            "scaled_max_error": self.worst/self.scale if self.scale else None,
        }
        for name in ("forward", "input_gradient", "filter_gradient"):
            observed = getattr(self, name)
            result[name] = {"value": observed/_UNIT, "error": (observed-self.trilinear)/_UNIT}
        return result


@dataclass(frozen=True, slots=True)
class Audit:
    names: tuple[str, str, str]
    elements: int
    groups: tuple[Balance, ...]

    def within(self, *, atol=0., rtol=0.):
        return all(item.within(atol=atol, rtol=rtol) for item in self.groups)

    def describe(self):
        return {
            "names": self.names, "elements": self.elements, "real_products": sum(g.products for g in self.groups),
            "exact": self.within(), "convolution_groups": [g.describe() for g in self.groups],
        }
