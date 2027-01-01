# SPDX-License-Identifier: Apache-2.0
"""Direct copies between strided tensor intersections and bounded native byte windows."""

from __future__ import annotations

from math import prod

import numpy as np


def _sections(shape, start, stop):
    """Decompose a C-order byte interval into strided rectangular views.

    A partial first or last plane recurses. Interior planes form one
    complete slab. Thus a cut needs at most two boundary paths instead
    of a copy of the full intersection or a per-element index vector.
    """
    if len(shape) == 1:
        yield (slice(start, stop),)
        return
    stride = prod(shape[1:])
    first, left = divmod(start, stride)
    last, right = divmod(stop, stride)
    if first == last:
        for child in _sections(shape[1:], left, right):
            yield (slice(first, first + 1), *child)
        return
    if left:
        for child in _sections(shape[1:], left, stride):
            yield (slice(first, first + 1), *child)
        first += 1
    if first < last:
        yield (slice(first, last),) + (slice(None),) * (len(shape) - 1)
    if right:
        for child in _sections(shape[1:], 0, right):
            yield (slice(last, last + 1), *child)


def _region(array, box):
    if not array.flags.c_contiguous:
        raise ValueError("handoff staging requires dense arrays")
    # Expand an element *before* slicing its box. This also works
    # for complex128 and for windows ending inside a scalar.
    shape = array.shape or (1,)
    raw = array.reshape(-1).view(np.int8).reshape(*shape, array.itemsize)
    return raw[box.slices]


def _move(region, start, buffer, receiving):
    count = buffer.size
    if region.flags.c_contiguous:
        view = region.reshape(-1)[start:start + count]
        if receiving:
            np.copyto(view, buffer, casting="no")
        else:
            np.copyto(buffer, view, casting="no")
        return
    cursor = 0
    for section in _sections(region.shape, start, start + count):
        view = region[section]
        segment = buffer[cursor:cursor + view.size].reshape(view.shape)
        if receiving:
            np.copyto(view, segment, casting="no")
        else:
            np.copyto(segment, view, casting="no")
        cursor += view.size
    if cursor != count:
        raise RuntimeError("incomplete tensor window")


def _copy_local(channel, source, target):
    for block in channel.blocks:
        read = _region(source[block.name], block.read)
        write = _region(target[block.name], block.write)
        np.copyto(write, read, casting="no")


def _pack(plan, rank, window, source):
    packed = np.empty(window.input_bytes[rank], np.int8)
    for segment in window.sends[rank]:
        channel = plan.channels[rank, segment.receiver]
        for block, start, offset, length in channel.parts(segment):
            region = _region(source[block.name], block.read)
            base = segment.packed + offset
            _move(region, start, packed[base:base + length], False)
    return packed


def _unpack(plan, rank, window, received, target):
    if (type(received) is not np.ndarray or received.dtype != np.int8
            or received.shape != (window.output_bytes[rank],) or not received.flags.c_contiguous):
        raise ValueError("inconsistent native handoff result")
    for segment in window.receives[rank]:
        channel = plan.channels[segment.sender, rank]
        for block, start, offset, length in channel.parts(segment):
            region = _region(target[block.name], block.write)
            base = segment.received + offset
            _move(region, start, received[base:base + length], True)


def _execute(tx, plan, window, source, target):
    packed = _pack(plan, tx.rank, window, source)
    result = tx.execute(window.request(), packed)
    _unpack(plan, tx.rank, window, result, target)


def run(tx, plan, source, target):
    channel = plan.channels.get((tx.rank, tx.rank))
    if channel is not None:
        _copy_local(channel, source, target)
    for window in plan.windows:
        _execute(tx, plan, window, source, target)
