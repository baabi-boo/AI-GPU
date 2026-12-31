# SPDX-License-Identifier: Apache-2.0
"""Emit scalar RV64 codecs and ascending-K packed products from verified types."""

from __future__ import annotations

from dataclasses import dataclass

from ..ir import InvalidIR
from ..lowp.formats import Format, Scale
from ..lowp.geometry import Blocks, Dot
from .emit import Address, Coordinates, Kernel, replace_axis


def _codec(kind: Format) -> str:
    field = kind.element.encoding
    tiny = "true" if kind.scale is Scale.E4M3 else "false"
    fields = (field.bits, field.fraction, field.bias, field.largest, tiny)
    return "lowp::Codec<" + ", ".join(map(str, fields)) + ">"


def _at(outer: Coordinates, axis: int, value: str):
    return (*outer[:axis], value, *outer[axis:])


def _without(index: Coordinates, axis: int):
    return (*index[:axis], *index[axis+1:])


def _base(value: Address, index: Coordinates):
    return f"({value.pointer}) + ({value.element(index)})"


@dataclass(frozen=True, slots=True)
class _Reader:
    value: Address
    scale: Address
    spec: Blocks

    def load(self, outer: Coordinates, position: str):
        axis = self.spec.axis
        data = _base(self.value, _at(outer, axis, "0u"))
        scales = _base(self.scale, (*outer, "0u"))
        stride = self.value.spec.strides[axis]
        scale_step = self.scale.spec.strides[-1]
        method = _codec(self.spec.format)
        return (f"{method}::load({data}, {stride}u, {scales}, {scale_step}u, "
                f"{position}, {self.spec.length}u, done, item)")

    def matrix(self, batch: Coordinates, line: str):
        # Right-align the batch and elide dimensions broadcast by this operand.
        shape = self.spec.shape[:-2]
        skip = len(batch) - len(shape)
        coords = tuple("0u" if size == 1 else item
                       for item, size in zip(batch[skip:], shape, strict=True))
        return self.load((*coords, line), "depth")


def _scale(k: Kernel, kind: Format):
    source, = k.values
    axis = k.opts["axis"]
    k.let("first", f"({k.index[-1]}) * {kind.group}u")
    k.line("float maximum = 0.0f;")
    with k.loop("lane", kind.group):
        k.let("position", "first + lane")
        with k.scope(f"if (position < {source.spec.shape[axis]}u)"):
            k.let("value", source.read(_at(k.index[:-1], axis, "position")))
            with k.scope("if (!finite32(value))"):
                k.line("fail(done, item, Fault::nonfinite_cast);")
            k.let("magnitude", "as_float(bits(value) & 0x7fffffffu)")
            k.line("maximum = magnitude > maximum ? magnitude : maximum;")
    k.store(f"{_codec(kind)}::choose(maximum)", raw=True)


def _quantize(k: Kernel, kind: Format):
    source, factors = k.values
    axis = k.opts["axis"]
    bits = kind.bits
    # Thread ownership follows bytes, so even two FP6 values sharing
    # a byte need no read/modify/write or inter-thread synchronization.
    k.let("start", f"uint64_t({k.index[axis]}) * 8u")
    k.let("first", f"uint32_t(start / {bits}u)")
    group = f"first / {kind.group}u"
    k.let("scale", factors.read((*_without(k.index, axis), group), raw=True))
    codec = _codec(kind)
    left = source.read(replace_axis(k.index, axis, "first"))
    k.line(f"uint32_t packed = {codec}::encode({left}, scale, done, item);")
    if bits != 8:
        with k.scope(f"if (first + 1u < {source.spec.shape[axis]}u)"):
            right = source.read(replace_axis(k.index, axis, "first + 1u"))
            k.line(f"packed |= {codec}::encode({right}, scale, done, item) << {bits}u;")
    k.store(f"uint8_t(packed >> (start % {bits}u))", raw=True)


def _dequantize(k: Kernel, kind: Format):
    axis = k.opts["axis"]
    accessor = _Reader(*k.values, Blocks(k.shape, kind, axis))
    k.store(accessor.load(_without(k.index, axis), k.index[axis]))


def _dot(k: Kernel):
    dot = Dot.infer(*(v.spec for v in k.values), **k.opts)
    lhs = _Reader(*k.values[:2], dot.lhs)
    rhs = _Reader(*k.values[2:], dot.rhs)
    k.line("float total = 0.0f;")
    with k.loop("depth", dot.length):
        k.let("left", lhs.matrix(k.index[:-2], k.index[-2]))
        k.let("right", rhs.matrix(k.index[:-2], k.index[-1]))
        k.line("total = total + left * right;")
    with k.scope("if (!finite32(total))"):
        k.line("fail(done, item, Fault::nonfinite_cast);")
    k.store("total")


def packed(k: Kernel):
    if k.kind == "dot_scaled":
        _dot(k)
    elif k.kind == "block_scale":
        _scale(k, Format(k.opts["format"]))
    elif k.kind == "block_quantize":
        _quantize(k, Format(k.opts["format"]))
    elif k.kind == "block_dequantize":
        _dequantize(k, Format(k.opts["format"]))
    else:
        raise InvalidIR("unrecognized packed operation")
