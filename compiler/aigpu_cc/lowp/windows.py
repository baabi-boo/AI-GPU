# SPDX-License-Identifier: Apache-2.0
"""Group-aligned iteration independent of tensor shape and physical layout."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..ir.tensor import Tensor, storage_dtype
from ..ir.types import DType, InvalidIR, TensorType, integer
from .bits import LANES
from .geometry import Blocks


def _order(tensor: Tensor):
    spec = tensor.type
    array = np.frombuffer(tensor.data, storage_dtype(spec.dtype))
    return array.reshape(spec.physical_shape).transpose(spec.storage_order)


def _last_axis(array, axis: int):
    moved = np.moveaxis(array, axis, -1)
    if moved.ndim == 1:
        return moved[None, :]
    return moved


def _rows(groups: np.ndarray, index: tuple, span: slice):
    return groups[(*index, span)]


def _part(start: int, stop: int, step: int) -> slice:
    return slice(start // step, (stop + step - 1) // step)


@dataclass(frozen=True, slots=True)
class Window:
    """A rectangle of full packed groups, optionally including one partial final group."""

    blocks: Blocks
    first: int
    last: int
    start: int
    stop: int

    def __post_init__(self):
        integer(self.first, "first row", 0, self.blocks.lines - 1)
        integer(self.last, "row end", self.first + 1, self.blocks.lines)
        integer(self.start, "group start", 0, self.blocks.length - 1)
        integer(self.stop, "group end", self.start + 1, self.blocks.length)
        group = self.blocks.format.group
        if self.start % group or (self.stop % group and self.stop != self.blocks.length):
            raise InvalidIR("microscale tiles cannot split a group")
        if self.rows * self.width > LANES:
            raise InvalidIR("microscale tile exceeds scratch bound")

    @property
    def rows(self):
        return self.last - self.first

    @property
    def width(self):
        return self.stop - self.start

    @property
    def elements(self):
        return slice(self.start, self.stop)

    @property
    def groups(self):
        return _part(self.start, self.stop, self.blocks.format.group)

    @property
    def values(self):
        bits = self.blocks.format.bits
        return _part(self.start * bits, self.stop * bits, 8)

    def index(self):
        if len(self.blocks.outer) <= 1:
            return (slice(self.first, self.last),)
        return np.unravel_index(np.arange(self.first, self.last), self.blocks.outer)

    def coordinates(self, row: int, position: int):
        line = self.first + integer(row, "window row", 0, self.rows-1)
        offset = self.start + integer(position, "window index", 0, self.width-1)
        other = tuple(int(i) for i in np.unravel_index(line, self.blocks.outer))
        axis = self.blocks.axis
        return (*other[:axis], offset, *other[axis:])


def windows(blocks: Blocks):
    """Visit all elements exactly once, retaining at most LANES source elements."""
    step = min(LANES, blocks.length)
    row_step = LANES // step
    for first in range(0, blocks.lines, row_step):
        last = min(blocks.lines, first + row_step)
        for start in range(0, blocks.length, step):
            yield Window(blocks, first, last, start, min(blocks.length, start + step))


class Source:
    """Read FP32 windows from FP16, BF16 or FP32 without widening the whole tensor."""

    def __init__(self, blocks: Blocks, source: Tensor):
        blocks.check_source(source.type)
        self.blocks = blocks
        self.dtype = source.type.dtype
        self.array = _last_axis(_order(source), blocks.axis)

    def read(self, window: Window):
        if self.blocks != window.blocks:
            raise InvalidIR("window belongs to a different source geometry")
        tile = _rows(self.array, window.index(), window.elements)
        if self.dtype is DType.BF16:
            return (tile.astype("<u4") << 16).view("<f4")
        return tile.astype(np.float32, copy=False)


class Plane:
    """Logical packed values or microscales in a shared iteration order."""

    def __init__(self, blocks: Blocks, *, scales: bool = False, tensor: Tensor | None = None):
        self.blocks = blocks
        self.scales = scales
        self.spec = blocks.scales if scales else blocks.values
        if tensor is None:
            self.raw = np.empty(self.spec.shape, dtype=np.uint8)
        else:
            if scales:
                blocks.check_scales(tensor.type)
            else:
                blocks.check_values(tensor.type)
            self.raw = _order(tensor)
        self.lines = _last_axis(self.raw, -1 if scales else blocks.axis)

    def _span(self, window: Window):
        if window.blocks != self.blocks:
            raise InvalidIR("window belongs to a different plane")
        return window.groups if self.scales else window.values

    def read(self, window: Window):
        return _rows(self.lines, window.index(), self._span(window))

    def write(self, window: Window, tile):
        span = self._span(window)
        if tile.shape != (window.rows, span.stop-span.start) or tile.dtype != np.uint8:
            raise InvalidIR("invalid packed tile")
        self.lines[(*window.index(), span)] = tile

    def tensor(self) -> Tensor:
        return Tensor(self.spec, self.raw.tobytes())


class Decoded:
    """FP32 destination with bounded temporary windows."""

    def __init__(self, blocks: Blocks):
        self.blocks = blocks
        self.raw = np.empty(blocks.shape, dtype="<f4")
        self.lines = _last_axis(self.raw, blocks.axis)

    def write(self, window: Window, values):
        if window.blocks != self.blocks or values.shape != (window.rows, window.width):
            raise InvalidIR("invalid decoded tile")
        self.lines[(*window.index(), window.elements)] = values

    def tensor(self) -> Tensor:
        return Tensor(TensorType(self.blocks.shape, DType.FP32), self.raw.tobytes())
