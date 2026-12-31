# SPDX-License-Identifier: Apache-2.0
"""Scalar adjoints and virtual WMMA address generators for RV64 image operators."""

from __future__ import annotations

from ..conv import Direction, Order, Problem
from ..conv.replay import exponent_mask
from ..ir import InvalidIR
from ..rv64x.matrix import Role
from .emit import Kernel, coordinates


def _inverse(k: Kernel, key, axis, line, tap):
    """Subtract in unsigned RV64. A negative difference becomes larger than every valid site."""
    k.let(key, f"uint64_t({line}) + {axis.before}u - uint64_t({tap}) * {axis.dilation}u")
    tests = [f"{key} < {axis.outputs*axis.stride}ull"]
    if axis.stride != 1:
        tests.append(f"{key} % {axis.stride}u == 0")
    return f"uint32_t({key} / {axis.stride}u)", tests


def _direct(k: Kernel, key, axis, line, tap):
    k.let(key, f"uint64_t({line}) * {axis.stride}u + uint64_t({tap}) * {axis.dilation}u - {axis.before}u")
    return f"uint32_t({key})", [f"{key} < {axis.length}u"]


def _spatial(k, p, row, col, ky, kx):
    resolve = _inverse if p.direction is Direction.DATA else _direct
    y, ok_y = resolve(k, "vertical", p.height, row, ky)
    x, ok_x = resolve(k, "horizontal", p.width, col, kx)
    return y, x, " && ".join(ok_y+ok_x)


def gradient(k: Kernel):
    """One thread owns a full adjoint result, including every contribution in the reduction."""
    p = Problem(k.node, tuple(value.spec for value in k.values))
    k.line("float acc = 0.0f;")
    if p.direction is Direction.DATA:
        batch, channel, y, x = k.index
        k.let("start", f"({channel}) / {p.channels}u * {p.filters}u")
        k.let("ci", f"({channel}) % {p.channels}u")
        with k.loop("filter", p.filters):
            k.let("co", "start + filter")
            with k.loop("r", p.height.taps):
                with k.loop("s", p.width.taps):
                    i, j, valid = _spatial(k, p, y, x, "r", "s")
                    with k.scope(f"if ({valid})"):
                        dy = k.values[0].read((batch, "co", i, j))
                        weight = k.values[1].read(("co", "ci", "r", "s"))
                        k.line(f"acc += {dy} * {weight};")
    elif p.direction is Direction.FILTER:
        co, ci, ky, kx = k.index
        k.let("channel", f"({co}) / {p.filters}u * {p.channels}u + ({ci})")
        with k.loop("batch", p.batch):
            with k.loop("i", p.height.outputs):
                with k.loop("j", p.width.outputs):
                    y, x, valid = _spatial(k, p, "i", "j", ky, kx)
                    with k.scope(f"if ({valid})"):
                        image = k.values[0].read(("batch", "channel", y, x))
                        dy = k.values[1].read(("batch", co, "i", "j"))
                        k.line(f"acc += {image} * {dy};")
    else:
        raise InvalidIR("expected a data or filter adjoint")
    k.store("acc")


def _reduction(mapping):
    outer, height, width = mapping.reduction
    if mapping.order is Order.SPATIAL:
        return coordinates((outer, height, width), "depth")
    row, col, index = coordinates((height, width, outer), "depth")
    return index, row, col


def _left(p, outer, row, col):
    if p.direction is Direction.DATA:
        return (f"channel_group * {p.filters}u + {outer}", "line", row, col)
    channel = f"channel_group * {p.filters}u + line"
    if p.direction is Direction.FILTER:
        return outer, channel, row, col
    return channel, outer, row, col


def _right(k, p, outer, row, col):
    if p.direction is Direction.DATA:
        batch, y, x = coordinates((p.batch, p.height.length, p.width.length), "line")
        channel = f"channel_group * {p.filters}u + {outer}"
    elif p.direction is Direction.FILTER:
        batch, y, x = outer, row, col
        ci, row, col = coordinates((p.channels, p.height.taps, p.width.taps), "line")
        channel = f"channel_group * {p.channels}u + {ci}"
    else:
        batch, y, x = coordinates((p.batch, p.height.outputs, p.width.outputs), "line")
        channel = f"channel_group * {p.channels}u + {outer}"
    i, j, valid = _spatial(k, p, y, x, row, col)
    return (batch, channel, i, j), valid


def _body(k, role):
    program = k.stage.conv
    p = program.problem
    port = program.mapping.port(role)
    operand = k.values[port]
    width = program.grid.kind.packing
    if role is Role.A and program.cost.vector_a:
        if operand.offset % 4:
            raise InvalidIR("implicit vector access needs a word-aligned operand")
        with k.scope(f"if (line < {p.m}u && depth < {p.k}u)"):
            index = _left(p, *_reduction(program.mapping))
            offset = operand.element(index)
            k.line(f"packed = read<uint32_t>({operand.pointer}, ({offset}) / {width}u);")
        return

    lines = p.m if role is Role.A else p.n
    with k.scope(f"if (line < {lines}u)"):
        k.line("#pragma clang loop unroll(full)")
        with k.loop("slot", width):
            k.let("depth", "first + slot")
            with k.scope(f"if (depth < {p.k}u)"):
                axes = _reduction(program.mapping)
                if role is Role.A:
                    indices = _left(p, *axes)
                    checks = "true"
                else:
                    indices, checks = _right(k, p, *axes)
                with k.scope(f"if ({checks})"):
                    word = operand.read(indices, raw=True)
                    k.line(f"packed |= uint32_t({word}) << (slot * {operand.spec.dtype.bits}u);")


def _name(role):
    return "filter_word" if role is Role.A else "activation_word"


def accessors(k: Kernel, batch):
    """Emit tile-local packed reads. All lanes continue to the collective on a rejected input."""
    program = k.stage.conv
    k.let("channel_group", batch["b0"])
    for role in (Role.A, Role.B):
        first = "depth" if role is Role.A and program.cost.vector_a else "first"
        header = f"auto {_name(role)} = [&](uint32_t line, uint32_t {first}) -> uint32_t"
        with k.scope(header):
            k.line("uint32_t packed = 0;")
            _body(k, role)
            mask = exponent_mask(program.grid.kind.input)
            if mask:
                guard = f"(packed & {mask}u) == {mask}u || ((packed >> 16u) & {mask}u) == {mask}u"
                with k.scope(f"if ({guard})"):
                    k.line("fail(done, item, Fault::nonfinite_cast);")
                    k.line("packed = 0;")
            k.line("return packed;")
        k.line(";")


def packed_word(binding, line, group, step):
    width = binding.grid.kind.packing
    origin = f"origin_{binding.axis} + ({line})"
    offset = f"({step}) * {binding.grid.depth.tile}u + ({group}) * {width}u"
    return f"{_name(binding.role)}({origin}, {offset})"


def destination(k, point):
    """Translate a virtual output position to NCHW or OIHW."""
    p = k.stage.conv.problem
    height, width = p.operation.type.shape[-2:]
    outer, y, x = coordinates((p.n // (height*width), height, width), point["n"])
    channel = f"channel_group * {p.m}u + ({point['m']})"
    if p.direction is Direction.FILTER:
        return channel, outer, y, x
    return outer, channel, y, x
