# SPDX-License-Identifier: Apache-2.0
"""Transpose rules for logical reindexing and physical DXA block transfers."""

from __future__ import annotations

from ..ir import DType, InvalidIR, Node
from ..ir.dxa import BlockLoad
from ..ir.types import MAX_DIM, MAX_RANK
from .emit import Emitter


def _index(e, value):
    return e.fill(value, dtype=DType.I32)


def _unslice_axis(e, key, axis, extent, start, stop, stride):
    """Restore a strided window by an inverse index map with an explicit validity mask.

    Clamping *before* subtracting also handles stride greater than the
    source size, without negative remainders or speculative invalid loads.
    """
    order = e.op("arange", stop=extent)
    low, step = _index(e, start), _index(e, stride)
    in_range = e.op("logical_and", e.op("ge", order, low), e.op("lt", order, _index(e, stop)))
    distance = e.op("sub", e.op("maximum", order, low), low)
    inside = e.op("eq", e.op("mod", distance, step), _index(e, 0))
    valid = e.op("logical_and", in_range, inside)
    last = _index(e, e.shape(key)[axis]-1)
    location = e.op("minimum", e.op("floor_div", distance, step), last)
    expanded = e.op("gather", key, location, axis=axis)
    mask = [1]*e.type(key).rank
    mask[axis] = extent
    return e.op("where", e.reshape(valid, tuple(mask)), expanded, e.fill(0.))


def unslice(e: Emitter, key, shape, starts, ends, steps):
    """Extend the cotangent by zeros, padding all contiguous dimensions at once."""
    before, after = [0]*len(shape), [0]*len(shape)
    for i, n in enumerate(shape):
        if steps[i] != 1:
            key = _unslice_axis(e, key, i, n, starts[i], ends[i], steps[i])
        else:
            before[i], after[i] = starts[i], n-ends[i]
    return e.pad(key, tuple(before), tuple(after))


def _gather(e, node, g):
    """Flatten a possibly scalar/multidimensional index block into one scatter dimension."""
    values, index = node.inputs
    shape = e.shape(values)
    axis = node.options["axis"]
    if node.kind == "gather":
        length = e.type(index).numel
        index = e.reshape(index, (1,)*axis+(length,)+(1,)*(len(shape)-axis-1))
        span = shape[:axis]+(length,)+shape[axis+1:]
        g = e.reshape(g, span)
        index = e.broadcast(index, span)
    return {0: e.op("scatter_add", e.fill(0., shape), index, g, axis=axis)}


def _scatter(e, node, g, active):
    out = {}
    if active[0]:
        out[0] = g
    if active[2]:
        out[2] = e.op("take_along_axis", g, node.inputs[1], axis=node.options["axis"])
    return out


def _split(e, node, g, active):
    result = {}
    axis = node.options["axis"]
    offset = 0
    for i, key in enumerate(node.inputs):
        end = offset+(e.shape(key)[axis] if node.kind == "concat" else 1)
        if active[i]:
            result[i] = e.reshape(e.cut(g, axis, offset, end), e.shape(key))
        offset = end
    return result


def unrepeat(e, key, shape, axis, count):
    """Reduce each consecutive repeat group, coalescing independent axes if at max rank."""
    if count == 1:
        return key
    merged = shape
    if len(shape) == MAX_RANK:
        for i, n in enumerate(shape[:-1]):
            if i <= axis <= i+1 or n*shape[i+1] > MAX_DIM:
                continue
            merged = shape[:i]+(n*shape[i+1],)+shape[i+2:]
            if axis > i:
                axis -= 1
            break
        else:
            raise InvalidIR("cannot merge rank-limit axes to reduce repeat")
    split = merged[:axis+1]+(count,)+merged[axis+1:]
    value = e.op("sum", e.reshape(key, split), axes=(axis+1,))
    return e.reshape(value, shape)


def _source_offsets(e, node, load):
    """Transpose the loader's physical addressing, including aliases and padded tails."""
    descriptor = load.descriptor
    rank = node.type.rank
    zero = _index(e, 0)
    offset = _index(e, load.base_offset//descriptor.width)
    programs = node.type.shape[0]
    valid = e.fill(True, dtype=DType.BOOL)
    for i, (size, stride, tile, logical) in enumerate(zip(
            descriptor.sizes, descriptor.strides, descriptor.tile, load.order, strict=True)):
        origin = e.cut(node.inputs[1], 1, i, i+1)
        origin = e.reshape(origin, (programs,)+(1,)*descriptor.rank)
        coordinate = e.axis(tile, rank, logical+1)
        # Compare first, rather than wrapping high signed origins on a padded lane.
        room = e.op("sub", _index(e, size), coordinate)
        lane = e.op("logical_and", e.op("ge", origin, zero), e.op("lt", origin, room))
        valid = e.op("logical_and", valid, lane)
        if size > 1:
            point = e.op("add", e.op("where", lane, origin, zero),
                         e.op("where", lane, coordinate, zero))
            distance = e.times(point, _index(e, stride//descriptor.width))
            offset = e.op("add", offset, distance)
    return valid, e.broadcast(offset, node.type.shape)


def _block(e, node, g):
    source = e.type(node.inputs[0])
    load = BlockLoad.parse(source, node.attrs)
    valid, offset = _source_offsets(e, node, load)
    updates = e.op("where", valid, g, e.fill(0.))
    flat = (node.type.numel,)
    result = e.op("scatter_add", e.fill(0., source.shape), e.reshape(offset, flat),
                  e.reshape(updates, flat), axis=0)
    return {0: result}


def movement(e: Emitter, node: Node, g, active):
    kind = node.kind
    args = node.options
    shape = e.shape(node.inputs[0])
    if kind == "block_load":
        return _block(e, node, g)
    if kind in ("concat", "stack"):
        return _split(e, node, g, active)
    if kind in ("gather", "take_along_axis"):
        return _gather(e, node, g)
    if kind == "scatter_add":
        return _scatter(e, node, g, active)
    if kind in ("copy", "relayout", "broadcast"):
        result = g
    elif kind in ("reshape", "unsqueeze", "squeeze"):
        result = e.reshape(g, shape)
    elif kind == "transpose":
        result = e.transpose(g, tuple(args["axes"].index(i) for i in range(len(shape))))
    elif kind == "reverse":
        result = e.op("reverse", g, axes=args["axes"])
    elif kind == "repeat":
        result = unrepeat(e, g, shape, args["axis"], args["count"])
    elif kind == "slice":
        result = unslice(e, g, shape, **args)
    elif kind == "pad":
        starts = args["before"]
        ends = tuple(x+n for x, n in zip(starts, shape, strict=True))
        result = e.op("slice", g, starts=starts, ends=ends)
    else:
        raise InvalidIR(f"unsupported reindexing derivative {kind}")
    return {0: result}
