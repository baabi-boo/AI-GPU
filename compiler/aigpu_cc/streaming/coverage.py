# SPDX-License-Identifier: Apache-2.0
"""Select reproducible output probes near tile boundaries and diagonal slices."""

from __future__ import annotations

from math import prod

from ..ir import InvalidIR
from ..ir.types import integer

from .plan import Plan
from .probes import Query


def _axis_points(extent, width):
    if extent <= 1:
        return
    seen = {0, extent-1}
    # First seam followed by the transition to the final tile. Include
    # their immediate neighbours on both sides.
    last = (extent-1)//width*width
    for i in (width-1, width, last-1, last, extent//2):
        if i not in seen and 0 <= i < extent:
            seen.add(i)
            yield i


def _corners(plan, port):
    term = port.term
    axes = term.labels
    dims = term.type.shape
    yield (0,)*len(dims)
    yield tuple(n-1 for n in dims)
    widths = plan.grid.widths
    for key in term.unique:
        for value in _axis_points(term.size(key), widths[key]):
            yield tuple(value if k == key else 0 for k in axes)
    for key in term.diagonal:
        if term.size(key) > 1:
            # Off-diagonal coordinates must remain zero even when
            # the corresponding block was never touched on disk.
            i = axes.index(key)
            yield tuple(dims[j]-1 if i == j else 0 for j in range(len(dims)))


def _stratified(term, steps):
    """Spread residual choices over the diagonal-restricted domain."""
    counts = term.shape(term.unique)
    n = prod(counts)
    for i in range(min(steps, n)):
        position = (2*i+1)*n//(2*min(steps, n))
        result = {}
        for key, size in reversed(tuple(zip(term.unique, counts))):
            position, result[key] = divmod(position, size)
        yield tuple(result[key] for key in term.labels)


def boundaries(plan, per_output=8):
    """Prioritize endpoints, then seams, then other represented values.

    At most per_output distinct coordinates are returned per public tensor.
    The result is a set of probes and offers no whole-array guarantee.
    """
    if type(plan) is not Plan:
        raise InvalidIR("expected a stream plan")
    integer(per_output, "per_output", 1, 65536//len(plan.outputs))
    choices = []
    for port in plan.outputs:
        points = {}
        for sequence in (_corners(plan, port), _stratified(port.term, 2*per_output)):
            for point in sequence:
                points[point] = None
                if len(points) == per_output:
                    break
            if len(points) == per_output:
                break
        choices.extend(Query(port.name, p) for p in points)
    return tuple(choices)
