# SPDX-License-Identifier: Apache-2.0
"""Overlapping NCHW pooling gradients using bounded, implicit strided windows."""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from math import prod

from ..ir import DType, InvalidIR, Node
from .emit import Emitter
from .movement import unslice


@dataclass(frozen=True, slots=True)
class _Tap:
    starts: tuple[int, ...]
    ends: tuple[int, ...]
    steps: tuple[int, ...]

    @classmethod
    def resolve(cls, i, j, shape, stride):
        starts = (0, 0, i, j)
        steps = (1, 1, *stride)
        ends = tuple(start+(n-1)*step+1 for start, n, step in zip(starts, shape, steps, strict=True))
        return cls(starts, ends, steps)

    def samples(self, e, tensor):
        return e.op("slice", tensor, starts=self.starts, ends=self.ends, steps=self.steps)

    def transpose(self, e, key, shape):
        return unslice(e, key, shape, self.starts, self.ends, self.steps)


def pooling(e: Emitter, node: Node, g, active):
    """Uniform tie sharing and a denominator computed on each individual window."""
    options = node.options
    kernel = options["kernel"]
    taps = prod(kernel)
    if taps > e.policy.max_pool_taps:
        raise InvalidIR("pooling derivative exceeds kernel tap limit")
    kh, kw = kernel
    top, left, bottom, right = options["padding"]
    before = (0, 0, top, left)
    after = (0, 0, bottom, right)
    x = node.inputs[0]
    shape = e.shape(x)
    geometry = tuple(a+n+b for a, n, b in zip(before, shape, after, strict=True))
    high = node.kind == "max_pool2d"
    fixed = options.get("include_pad", False)
    if high:
        padded = e.pad(e.wide(x), before, after)
        peak = e.wide(node.name)
    if not fixed:
        # No sentinel competes with real data. Also distinguishes valid
        # zeros from a zero-fill even when all the maxima equal zero.
        valid = e.op("pad", e.fill(True, (1, 1, *shape[2:]), DType.BOOL),
                     before=before, after=after, value=False)
    terms = []
    for i, j in product(range(kh), range(kw)):
        tap = _Tap.resolve(i, j, node.type.shape, options["stride"])
        mask = None
        if not fixed:
            mask = tap.samples(e, valid)
            if high:
                matches = e.op("eq", tap.samples(e, padded), peak)
                mask = e.op("logical_and", mask, matches)
        terms.append((tap, mask))
    if fixed:
        count = e.fill(float(taps))
    else:
        count = e.total(e.cast(mask, DType.FP32) for _, mask in terms)
    share = e.op("div", g, count)
    updates = []
    for tap, mask in terms:
        value = share if fixed else e.op("where", mask, share, e.fill(0.))
        updates.append(tap.transpose(e, value, geometry))
    result = e.total(updates)
    if geometry != shape:
        ends = tuple(a+n for a, n in zip(before, shape, strict=True))
        result = e.op("slice", result, starts=before, ends=ends)
    return {0: result}
