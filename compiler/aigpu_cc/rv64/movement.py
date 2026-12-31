# SPDX-License-Identifier: Apache-2.0
"""Layout-preserving, indexed and shape-changing device transfers."""

from __future__ import annotations

from ..ir import InvalidIR
from .emit import Kernel, calculation_type, coordinates, raw_literal, replace_axis


def _concatenate(k: Kernel):
    axis = k.opts["axis"]
    position = k.index[axis]
    offset = 0
    for i, source in enumerate(k.values):
        if k.kind == "stack":
            index = k.index[:axis] + k.index[axis + 1:]
            length = 1
        else:
            index = replace_axis(k.index, axis, f"({position} - {offset}u)")
            length = source.spec.shape[axis]
        if i == len(k.values) - 1 and i > 0:
            header = "else"
        elif i == 0:
            header = f"if ({position} < {length}u)"
        else:
            header = f"else if ({position} < {offset + length}u)"
        with k.scope(header):
            k.store(source.read(index, raw=True), raw=True)
        offset += length
    if offset != k.shape[axis]:
        raise InvalidIR("concatenation does not cover the output")


def _pad(k: Kernel):
    origin = k.opts["before"]
    shape = k.values[0].spec.shape
    tests = []
    index = []
    for x, first, extent in zip(k.index, origin, shape, strict=True):
        # The unsigned subtraction rejects the lower padding through wrap.
        component = f"({x} - {first}u)" if first else x
        tests.append(f"{component} < {extent}u")
        index.append(component)
    with k.scope("if (" + " && ".join(tests) + ")"):
        k.store(k.values[0].read(tuple(index), raw=True), raw=True)
    with k.scope("else"):
        k.store(raw_literal(k.opts["value"], k.dtype), raw=True)


def _gather(k: Kernel):
    source, indices = k.values
    axis = k.opts["axis"]
    size = source.spec.shape[axis]
    if k.kind == "gather":
        after = axis + indices.spec.rank
        select = indices.read(k.index[axis:after])
        index = (*k.index[:axis], "selected", *k.index[after:])
    else:
        select = indices.read(k.index)
        index = replace_axis(k.index, axis, "selected")
    k.let("selected", f"index_of({select}, {size}u, done, item)")
    k.store(source.read(index, raw=True), raw=True)


def _scatter(k: Kernel):
    source, indices, updates = k.values
    axis = k.opts["axis"]
    size = source.spec.shape[axis]
    # The owner of each output sees matching updates in index order. Integer
    # updates can cancel, so check the range after the final addition.
    k.line(f"{calculation_type(k.dtype)} result = {source.read(k.index)};")
    with k.loop("j", indices.spec.shape[axis]):
        index = replace_axis(k.index, axis, "j")
        k.let("selected", f"index_of({indices.read(index)}, {size}u, done, item)")
        with k.scope(f"if (selected == {k.index[axis]})"):
            k.line(f"result += {updates.read(index)};")
    k.store("result")


def movement(k: Kernel):
    source = k.values[0]
    index = k.index
    kind = k.kind
    if kind in ("stack", "concat"):
        _concatenate(k)
        return
    if kind == "pad":
        _pad(k)
        return
    if kind in ("gather", "take_along_axis"):
        _gather(k)
        return
    if kind == "scatter_add":
        _scatter(k)
        return
    if kind in ("copy", "relayout", "broadcast"):
        k.store(k.read(0, raw=True), raw=True)
        return
    if kind in ("reshape", "squeeze", "unsqueeze"):
        index = coordinates(source.spec.shape)
    elif kind == "transpose":
        order = k.opts["axes"]
        index = tuple(index[order.index(axis)] for axis in range(source.spec.rank))
    elif kind == "reverse":
        axes = k.opts["axes"]
        index = tuple(f"({extent - 1}u - {x})" if i in axes else x
                      for i, (x, extent) in enumerate(zip(index, k.shape)))
    elif kind == "slice":
        offsets = zip(index, k.opts["starts"], k.opts["steps"], strict=True)
        index = tuple(f"({start}u + {component} * {step}u)" for component, start, step in offsets)
    elif kind == "repeat":
        axis = k.opts["axis"]
        index = replace_axis(index, axis, f"({index[axis]} / {k.opts['count']}u)")
    else:
        raise InvalidIR(f"{kind}: unsupported movement")
    k.store(source.read(index, raw=True), raw=True)
