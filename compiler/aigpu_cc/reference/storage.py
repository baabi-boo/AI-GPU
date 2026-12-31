# SPDX-License-Identifier: Apache-2.0
"""Logical reindexing preserves the stored bits, including NaN payloads."""

from __future__ import annotations

import numpy as np

from ..ir import ArithmeticFault, InvalidIR, Node, Tensor
from ..ir.dxa import BlockLoad
from ..ir.tensor import storage_dtype
from .arithmetic import checked_reduction, wide


def encoded(tensor: Tensor):
    spec = tensor.type
    data = np.frombuffer(tensor.data, dtype=storage_dtype(spec.dtype))
    return data.reshape(spec.physical_shape).transpose(spec.storage_order)


def _scatter(node, args, indices, axis):
    x = wide(args[0].array()).copy()
    updates = wide(args[2].array())
    checked_reduction(x, indices.shape[axis] + 1)
    positions = list(np.ogrid[tuple(slice(dim) for dim in indices.shape)])
    positions[axis] = indices
    np.add.at(x, tuple(positions), updates)
    return Tensor.from_array(x, node.type)


def _blocks(node, source, origins):
    """Independent logical-coordinate evaluation, never issuing an invalid read."""
    load = BlockLoad.parse(source.type, node.attrs)
    d = load.descriptor
    starts = origins.array()
    if starts.min() < 0:
        raise ArithmeticFault("block coordinates must be nonnegative")
    # Use an integer view so signaling NaNs and subnormals survive indexing.
    physical = np.frombuffer(source.data, dtype=f"<u{d.width}")
    result = np.empty(node.type.shape, dtype=physical.dtype)
    # The rank-dependent temporaries cover at most 64K result elements.
    programs = max(1, (1 << 16) // (d.tile_bytes // d.width))
    for first in range(0, len(starts), programs):
        rows = starts[first:first + programs]
        target = result[first:first + programs]
        pos = np.full(target.shape, load.base_offset // d.width, dtype=np.int64)
        valid = np.ones(target.shape, dtype=bool)
        for index, axis in enumerate(load.order):
            local = np.arange(d.tile[index], dtype=np.int64)
            origin = rows[:, index].reshape(-1, 1)
            view = [1] * (d.rank + 1)
            view[0], view[axis + 1] = len(rows), len(local)
            coord = (origin + local).reshape(view)
            inside = coord < d.sizes[index]
            valid &= inside
            pos += np.where(inside, coord, 0) * (d.strides[index] // d.width)
        target[:] = np.where(valid, physical[pos], 0)
    return Tensor(node.type, result.tobytes())


def movement(node: Node, args: tuple[Tensor, ...]) -> Tensor:
    kind = node.kind
    spec = node.type
    attrs = node.options
    if kind == "block_load":
        return _blocks(node, *args)
    x = encoded(args[0])
    axis = attrs.get("axis")
    if kind in ("copy", "relayout"):
        result = x
    elif kind == "reverse":
        result = np.flip(x, attrs["axes"])
    elif kind == "transpose":
        result = x.transpose(attrs["axes"])
    elif kind in ("reshape", "squeeze", "unsqueeze"):
        result = x.reshape(spec.shape)
    elif kind == "broadcast":
        result = np.broadcast_to(x, spec.shape)
    elif kind == "slice":
        slices = tuple(slice(start, end, step) for start, end, step
                       in zip(attrs["starts"], attrs["ends"], attrs["steps"]))
        result = x[slices]
    elif kind == "pad":
        padding = tuple(zip(attrs["before"], attrs["after"]))
        value = encoded(Tensor.from_array(attrs["value"], dtype=spec.dtype)).item()
        result = np.pad(x, padding, constant_values=value)
    elif kind == "repeat":
        result = np.repeat(x, attrs["count"], axis=axis)
    elif kind in ("concat", "stack"):
        assemble = np.stack if kind == "stack" else np.concatenate
        result = assemble([encoded(arg) for arg in args], axis=axis)
    elif kind in ("gather", "take_along_axis", "scatter_add"):
        indices = args[1].array()
        if indices.min() < 0 or indices.max() >= x.shape[axis]:
            raise ArithmeticFault(f"index outside [0, {x.shape[axis]})")
        if kind == "scatter_add":
            return _scatter(node, args, indices, axis)
        operation = np.take if kind == "gather" else np.take_along_axis
        result = operation(x, indices, axis=axis)
    else:
        raise InvalidIR(f"no movement semantics for {kind!r}")
    storage = np.asarray(result, dtype=storage_dtype(spec.dtype)).transpose(spec.storage_order)
    return Tensor(spec, storage.tobytes(order="C"))
