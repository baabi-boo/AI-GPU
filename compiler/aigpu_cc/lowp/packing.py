# SPDX-License-Identifier: Apache-2.0
"""Checked packed tensors with exact random access and bounded tiled conversion."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib

from ..ir.tensor import Tensor
from ..ir.types import InvalidIR
from .bits import choose_groups, decode_groups, encode_groups
from .formats import Format
from .geometry import Blocks
from .windows import Decoded, Plane, Source, windows


@dataclass(frozen=True, slots=True)
class Sample:
    code: int
    scale_code: int
    base: float
    scale: float
    value: float


@dataclass(frozen=True, slots=True)
class Packed:
    """Structurally valid byte planes. Call check() to validate every encoded value."""

    blocks: Blocks
    values: Tensor
    scales: Tensor

    def __post_init__(self):
        if type(self.blocks) is not Blocks or type(self.values) is not Tensor or type(self.scales) is not Tensor:
            raise InvalidIR("packed storage requires blocks and two tensors")
        self.blocks.check_values(self.values.type)
        self.blocks.check_scales(self.scales.type)

    @classmethod
    def wrap(cls, values: Tensor, scales: Tensor, format: Format | str,
             axis: int = -1, length: int | None = None) -> Packed:
        return cls(Blocks.from_values(values.type, format, axis, length), values, scales)

    def sample(self, coords: tuple[int, ...]) -> Sample:
        """Inspect one logical element without unpacking unrelated rows."""
        point = self.blocks.locate(coords, values=self.values.type, scales=self.scales.type)
        kind = self.blocks.format
        raw = self.values.data[point.byte]
        if point.continuation is not None:
            raw |= self.values.data[point.continuation] << 8
        code = (raw >> point.bit) & kind.element.encoding.mask
        scale_code = self.scales.data[point.scale]
        factor = kind.scale.decode(scale_code)
        base = kind.element.encoding.decode(code)
        return Sample(code, scale_code, base, factor, kind.element.decode(code, factor))

    def tiles(self):
        values = Plane(self.blocks, tensor=self.values)
        scales = Plane(self.blocks, scales=True, tensor=self.scales)
        for window in windows(self.blocks):
            raw = values.read(window)
            factors = scales.read(window)
            yield window, raw, factors, decode_groups(raw, factors, self.blocks.format, window.width)

    def check(self):
        for _ in self.tiles():
            pass

    def unpack(self) -> Tensor:
        output = Decoded(self.blocks)
        for window, _, _, tile in self.tiles():
            output.write(window, tile)
        return output.tensor()

    def describe(self):
        return {
            **self.blocks.describe(),
            "values_layout": self.values.type.layout.value,
            "scales_layout": self.scales.type.layout.value,
            "values_sha256": self.values.digest(),
            "scales_sha256": self.scales.digest(),
        }

    def digest(self):
        from ..ir.codec import encode_json
        return hashlib.sha256(encode_json(self.describe())).hexdigest()


def _spec(source: Tensor, format: Format | str, axis: int):
    if type(source) is not Tensor:
        raise InvalidIR("expected a floating tensor source")
    result = Blocks(source.type.shape, format, axis)
    result.check_source(source.type)
    return result


def block_scale(source: Tensor, format: Format | str, axis: int = -1) -> Tensor:
    """Choose one finite code per microscale group from the absolute maximum."""
    blocks = _spec(source, format, axis)
    data = Source(blocks, source)
    factors = Plane(blocks, scales=True)
    for window in windows(blocks):
        factors.write(window, choose_groups(data.read(window), blocks.format))
    return factors.tensor()


def pack(source: Tensor, format: Format | str, axis: int = -1, *, scales: Tensor | None = None) -> Packed:
    """Produce a complete byte pair in one pass, using caller scales when provided."""
    blocks = _spec(source, format, axis)
    data = Source(blocks, source)
    if scales is not None and type(scales) is not Tensor:
        raise InvalidIR("expected optional Tensor scales")
    factors = Plane(blocks, scales=True, tensor=scales)
    values = Plane(blocks)
    for window in windows(blocks):
        tile = data.read(window)
        if scales is None:
            chosen = choose_groups(tile, blocks.format)
            factors.write(window, chosen)
        else:
            chosen = factors.read(window)
        values.write(window, encode_groups(tile, chosen, blocks.format))
    return Packed(blocks, values.tensor(), factors.tensor() if scales is None else scales)


def block_quantize(source: Tensor, scales: Tensor, format: Format | str, axis: int = -1) -> Tensor:
    if type(scales) is not Tensor:
        raise InvalidIR("block_quantize requires an explicit scale plane")
    return pack(source, format, axis, scales=scales).values


def block_dequantize(values: Tensor, scales: Tensor, format: Format | str,
                     length: int, axis: int = -1) -> Tensor:
    return Packed.wrap(values, scales, format, axis, length).unpack()
