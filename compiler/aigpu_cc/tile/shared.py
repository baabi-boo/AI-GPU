# SPDX-License-Identifier: Apache-2.0
"""Compile cooperative global-to-local copies and register-panel access patterns."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from functools import lru_cache
from typing import Iterator

from ..ir import InvalidIR
from ..ir.types import integer
from .banks import Banks, Layout, Requests
from .block import LANES, Shape, WARPS, ceil_div
from .contraction import Contraction, Panel


LOCAL_LIMIT = 16 << 10
LINE_BYTES = 64
Position = tuple[int, int]
Group = tuple[Position, ...]


class Side(str, Enum):
    LEFT = "left"
    RIGHT = "right"

    def dimensions(self, shape: Shape) -> Position:
        if self is Side.LEFT:
            return shape.rows, shape.depth
        return shape.depth, shape.columns


@dataclass(frozen=True, slots=True)
class Copy:
    """Each participating lane transfers one scalar per round, then advances by CTA width."""

    rows: int
    columns: int
    threads: int
    contiguous_rows: bool

    def __post_init__(self):
        integer(self.rows, "copy rows", 1, 512)
        integer(self.columns, "copy columns", 1, 512)
        integer(self.threads, "copy threads", LANES, LANES * WARPS)
        if self.threads % LANES or type(self.contiguous_rows) is not bool:
            raise InvalidIR("cooperative copy requires whole warps and an orientation")

    @property
    def elements(self) -> int:
        return self.rows * self.columns

    @property
    def rounds(self) -> int:
        return ceil_div(self.elements, self.threads)

    @property
    def fast_extent(self) -> int:
        return self.rows if self.contiguous_rows else self.columns

    def position(self, ordinal: int) -> Position:
        integer(ordinal, "panel copy ordinal", 0, self.elements - 1)
        major, minor = divmod(ordinal, self.fast_extent)
        return (minor, major) if self.contiguous_rows else (major, minor)

    def owner(self, row: int, column: int) -> tuple[int, int]:
        """Return the thread and copy round writing this cell."""
        integer(row, "panel row", 0, self.rows - 1)
        integer(column, "panel column", 0, self.columns - 1)
        index = column * self.rows + row if self.contiguous_rows else row * self.columns + column
        turn, tid = divmod(index, self.threads)
        return tid, turn

    def for_thread(self, thread: int) -> Iterator[Position]:
        integer(thread, "thread", 0, self.threads - 1)
        for index in range(thread, self.elements, self.threads):
            yield self.position(index)

    def groups(self) -> Iterator[Group]:
        for start in range(0, self.elements, LANES):
            yield tuple(self.position(i) for i in range(start, min(start + LANES, self.elements)))

    def verify(self):
        for thread in range(self.threads):
            for turn, (row, column) in enumerate(self.for_thread(thread)):
                if self.owner(row, column) != (thread, turn):
                    raise InvalidIR("noninvertible cooperative copy assignment")

    def cache_lines(self, panel: Panel, valid: Position, *, start_byte: int = 0,
                    line_bytes: int = LINE_BYTES) -> int:
        """Count distinct cache lines per logical scalar request without cross-request reuse."""
        rows, columns = valid
        integer(rows, "valid rows", 1, self.rows)
        integer(columns, "valid columns", 1, self.columns)
        integer(line_bytes, "cache line width", 1, 1 << 16)
        integer(start_byte, "starting byte", 0, (1 << 48) - 1)
        width = panel.access.spec.dtype.bytes
        count = 0
        for group in self.groups():
            lines = set()
            for row, column in group:
                if row >= rows or column >= columns:
                    continue
                begin = start_byte + panel.element(row, column) * width
                lines.update(range(begin // line_bytes, (begin + width - 1) // line_bytes + 1))
            count += len(lines)
        return count


def read_groups(side: Side, shape: Shape, depth: int) -> Iterator[Group]:
    """Enumerate the bank pattern of one inner-product step in every warp."""
    integer(depth, "panel inner coordinate", 0, shape.depth - 1)
    for warp in range(shape.warps):
        warp_y, warp_x = divmod(warp, shape.warp_columns)
        if side == Side.LEFT:
            for r in range(shape.thread_rows):
                row = warp_y + r * shape.threads_y
                yield ((row, depth),) * LANES
        else:
            for c in range(shape.thread_columns):
                base = warp_x * LANES + c * shape.threads_x
                yield tuple((depth, base + lane) for lane in range(LANES))


@dataclass(frozen=True, slots=True)
class Placement:
    side: Side
    pattern: Copy
    layout: Layout
    stores: Requests
    loads: Requests

    @property
    def total(self) -> Requests:
        return self.stores + self.loads

    def verify(self, shape: Shape):
        if self.pattern.threads != shape.threads:
            raise InvalidIR("cooperative copy and contraction thread counts disagree")
        if type(self.side) is not Side:
            raise InvalidIR("unknown panel")
        if self.side.dimensions(shape) != (self.layout.rows, self.layout.columns):
            raise InvalidIR("panel layout differs from the operand tile shape")
        if (self.pattern.rows, self.pattern.columns) != self.side.dimensions(shape):
            raise InvalidIR("cooperative copy shape differs from the operand tile")
        self.pattern.verify()
        self.layout.verify()
        computed = analyze(self.side, shape, self.pattern, self.layout)
        if computed != self:
            raise InvalidIR("reported and recomputed bank traffic differ")

    def describe(self) -> dict:
        return {
            "side": self.side.value,
            "copy": asdict(self.pattern),
            "layout": self.layout.describe(),
            "full_tile_store_requests": asdict(self.stores),
            "full_tile_load_requests": asdict(self.loads),
        }


def analyze(side: Side, shape: Shape, pattern: Copy, layout: Layout) -> Placement:
    stores = Requests.analyze(layout, pattern.groups(), reading=False)
    groups = (group for j in range(shape.depth) for group in read_groups(side, shape, j))
    loads = Requests.analyze(layout, groups, reading=True)
    return Placement(side, pattern, layout, stores, loads)


class Policy(str, Enum):
    AUTO = "auto"
    LINEAR = "linear"
    CONFLICT_FREE = "conflict_free"


@lru_cache(maxsize=2048)
def _choose(side: Side, shape: Shape, contiguous_rows: bool, policy: Policy) -> Placement:
    rows, columns = side.dimensions(shape)
    pattern = Copy(rows, columns, shape.threads, contiguous_rows)
    if policy is Policy.LINEAR:
        return analyze(side, shape, pattern, Layout(rows, columns, 4, interleave=False))
    best = None
    score = None
    for transpose in (contiguous_rows, not contiguous_rows):
        # Shifts beyond the group count yield an identity mask.
        groups = ceil_div(pattern.elements, LANES)
        for xor in (None, *range((groups - 1).bit_length())):
            layout = Layout(rows, columns, 4, transpose=transpose, xor_shift=xor)
            candidate = analyze(side, shape, pattern, layout)
            traffic = candidate.total
            if traffic.replays == 0:
                return candidate
            key = traffic.passes, traffic.worst, xor is not None, transpose != contiguous_rows
            if best is None or key < score:
                score, best = key, candidate
    if policy is Policy.CONFLICT_FREE:
        raise InvalidIR("no conflict-free local layout for this tile and thread assignment")
    if best is None:
        raise InvalidIR("empty local layout search")
    return best


def place(side: Side, shape: Shape, panel: Panel, policy: Policy = Policy.AUTO) -> Placement:
    if type(side) is not Side or type(policy) is not Policy:
        raise InvalidIR("unknown matrix side or layout policy")
    if (side is Side.LEFT) != (panel.row == "m"):
        raise InvalidIR("cooperative copy side differs from panel")
    if math_bytes(side, shape) > LOCAL_LIMIT:
        raise InvalidIR("single panel exceeds the compute tile's local memory")
    return _choose(side, shape, panel.contiguous_rows, policy)


def math_bytes(side: Side, shape: Shape) -> int:
    rows, columns = side.dimensions(shape)
    return ceil_div(rows * columns * 4, LINE_BYTES) * LINE_BYTES


@dataclass(frozen=True, slots=True)
class Shared:
    """Aligned pair of panels per ring slot. Data enters local memory widened to 32 bits."""

    left: Placement
    right: Placement
    slots: int
    limit: int

    def __post_init__(self):
        if type(self.left) is not Placement or type(self.right) is not Placement:
            raise InvalidIR("missing local memory placement")
        if self.left.side is not Side.LEFT or self.right.side is not Side.RIGHT:
            raise InvalidIR("local panel side mismatch")
        for placement in (self.left, self.right):
            if placement.layout.banks != Banks() or placement.layout.element_bytes != 4:
                raise InvalidIR("unsupported shared operand storage")
        integer(self.slots, "shared pipeline slots", 1, 2)
        integer(self.limit, "shared memory limit", LINE_BYTES, LOCAL_LIMIT)
        if self.bytes > self.limit:
            raise InvalidIR("shared workspace exceeds local memory budget")

    @property
    def stride(self) -> int:
        return self.left.layout.bytes + self.right.layout.bytes

    @property
    def bytes(self) -> int:
        return self.slots * self.stride

    @property
    def padding(self) -> int:
        return self.slots * (self.left.layout.padding + self.right.layout.padding)

    @property
    def resident_blocks(self) -> int:
        return min(WARPS * LANES // self.left.pattern.threads, LOCAL_LIMIT // self.bytes)

    @property
    def traffic(self) -> Requests:
        return self.left.total + self.right.total

    def offset(self, side: Side, step: int) -> int:
        integer(step, "reduction step", 0, (1 << 31) - 1)
        if type(side) is not Side:
            raise InvalidIR("unknown local operand")
        return step % self.slots * self.stride + (self.left.layout.bytes if side is Side.RIGHT else 0)

    def verify(self, product: Contraction, shape: Shape):
        for side, placement, panel in ((Side.LEFT, self.left, product.left),
                                      (Side.RIGHT, self.right, product.right)):
            placement.verify(shape)
            if placement.pattern.contiguous_rows != panel.contiguous_rows:
                raise InvalidIR("global panel orientation differs from copy assignment")
            for slot in range(self.slots):
                base = self.offset(side, slot)
                if base % LINE_BYTES or base + placement.layout.bytes > self.bytes:
                    raise InvalidIR("local allocation violates alignment or capacity")
        if self.resident_blocks < 1:
            raise InvalidIR("local allocation leaves no resident thread block")

    def describe(self) -> dict:
        return {
            "pipeline_slots": self.slots,
            "stride": self.stride,
            "bytes": self.bytes,
            "padding_bytes": self.padding,
            "resident_cta_bound": self.resident_blocks,
            "left": self.left.describe(),
            "right": self.right.describe(),
        }


def allocate(product: Contraction, shape: Shape, slots: int, *, policy: Policy = Policy.AUTO,
             limit: int = LOCAL_LIMIT) -> Shared:
    integer(slots, "shared pipeline slots", 1, 2)
    integer(limit, "shared memory limit", LINE_BYTES, LOCAL_LIMIT)
    needed = slots * (math_bytes(Side.LEFT, shape) + math_bytes(Side.RIGHT, shape))
    if needed > limit:
        raise InvalidIR(f"requires {needed} shared bytes, budget is {limit}")
    left = place(Side.LEFT, shape, product.left, policy)
    right = place(Side.RIGHT, shape, product.right, policy)
    return Shared(left, right, slots, limit)
