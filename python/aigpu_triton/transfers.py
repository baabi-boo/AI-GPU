# SPDX-License-Identifier: Apache-2.0
"""Inspect source-level block requests before device address relocation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Iterator

from aigpu_cc.ir.types import integer

from .contracts import require
from .dxa import Transfer


@dataclass(frozen=True, slots=True)
class Run:
    """An increasing in-bounds byte span within one local row and one global line."""

    local_offset: int
    argument_offset: int
    address: int
    nbytes: int
    line_base: int

    @property
    def mask(self) -> int:
        return ((1 << self.nbytes) - 1) << (self.address - self.line_base)

    def describe(self) -> dict:
        return {**asdict(self), "line_byte_mask": hex(self.mask)}


@dataclass(frozen=True, slots=True)
class Window:
    """One program's statically known transfer and its useful byte ranges.

    The line model groups useful source elements. Actual port transactions
    depend on the implementation, interleaving and active cache state.
    """

    transfer: Transfer
    program: int
    base: int = 0
    slot: int = 0
    line_bytes: int = 64

    def __post_init__(self):
        require(type(self.transfer) is Transfer, "expected a checked block transfer")
        self.transfer.origin(self.program)
        self.transfer.bind(self.base, self.slot)
        integer(self.line_bytes, "line size", self.transfer.descriptor.width, 4096)
        require(self.line_bytes & (self.line_bytes - 1) == 0, "line size must be a power of two")

    @property
    def origin(self) -> tuple[int, ...]:
        return self.transfer.origin(self.program)

    @property
    def clipped(self) -> tuple[int, ...]:
        """In-bounds extents in descriptor order."""
        d = self.transfer.descriptor
        return tuple(max(0, min(extent, size - start))
                     for start, extent, size in zip(self.origin, d.tile, d.sizes))

    @property
    def active_bytes(self) -> int:
        return math.prod(self.clipped) * self.transfer.descriptor.width

    def runs(self) -> Iterator[Run]:
        transfer = self.transfer
        desc = transfer.descriptor
        limits = self.clipped
        if not all(limits):
            return
        first = transfer.base_offset + sum(x * stride for x, stride in zip(self.origin, desc.strides))
        for row in range(math.prod(limits[1:])):
            remaining_rows = row
            source = first
            local = 0
            step = desc.tile[0] * desc.width
            for axis in range(1, desc.rank):
                remaining_rows, index = divmod(remaining_rows, limits[axis])
                source += index * desc.strides[axis]
                local += index * step
                step *= desc.tile[axis]
            remaining = desc.width * limits[0]
            while remaining:
                address = self.base + source
                line = address & -self.line_bytes
                span = min(remaining, line + self.line_bytes - address)
                yield Run(local, source, address, span, line)
                remaining -= span
                source += span
                local += span

    def element(self, point: tuple[int, ...]) -> dict:
        """Explain an individual output element, including a possible zero fill."""
        t = self.transfer
        d = t.descriptor
        require(type(point) is tuple and len(point) == d.rank, "element has the wrong rank")
        for axis, extent in enumerate(t.shape):
            integer(point[axis], "block index", 0, extent - 1)
        logical = tuple(offset + point[axis] for offset, axis in zip(self.origin, t.order))
        inside = all(x < size for x, size in zip(logical, d.sizes))
        local = sum(index * stride for index, stride in zip(point, t.load.local_steps))
        offset = t.base_offset + sum(index * stride for index, stride in zip(logical, d.strides))
        return {
            "logical": point,
            "descriptor_coordinate": logical,
            "local_byte_offset": local * d.width,
            "zero_filled": not inside,
            "argument_byte_offset": offset if inside else None,
            "address": self.base + offset if inside else None,
        }

    def describe(self, *, limit: int = 32) -> dict:
        integer(limit, "span display limit", 0, 1 << 16)
        spans = []
        lines = {}
        count = 0
        for run in self.runs():
            lines[run.line_base] = lines.get(run.line_base, 0) | run.mask
            count += 1
            if count <= limit:
                spans.append(run.describe())
        unique = sum(mask.bit_count() for mask in lines.values())
        desc = self.transfer.descriptor
        return {
            "argument": self.transfer.name,
            "program": self.program,
            "origin": self.origin,
            "clipped": self.clipped,
            "logical_shape": self.transfer.shape,
            "registers": [asdict(r) for r in self.transfer.bind(self.base, self.slot)],
            "active_bytes": self.active_bytes,
            "zero_bytes": desc.tile_bytes - self.active_bytes,
            "useful_unique_bytes": unique,
            "useful_lines": len(lines),
            "line_bytes": self.line_bytes,
            "span_count": count,
            "spans": spans,
            "truncated": count > limit,
        }
