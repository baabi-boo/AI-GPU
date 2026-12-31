# SPDX-License-Identifier: Apache-2.0
"""Address layout and per-request bank arbitration for a thread group."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Iterable

from ..ir import InvalidIR
from ..ir.types import MAX_ADDRESS, integer
from .block import LANES, MAX_TILE, ceil_div


def _pow2(value: int, name: str, limit: int):
    integer(value, name, 1, limit)
    if value & (value - 1):
        raise InvalidIR(f"{name} must be a power of two")


class Operation(str, Enum):
    LOAD = "load"
    STORE = "store"
    ATOMIC = "atomic"


@dataclass(frozen=True, slots=True)
class Service:
    """One arbitration pass per tuple. A tuple lists the lane ids actually served."""

    passes: tuple[tuple[int, ...], ...]
    active: int
    transactions: int

    @property
    def joined_reads(self) -> int:
        return self.active - self.transactions

    @property
    def replays(self) -> int:
        return max(0, len(self.passes) - 1)


@dataclass(frozen=True, slots=True)
class Banks:
    """Plain reads of the same word are served together. Writes each need a grant."""

    count: int = 8
    word_bytes: int = 8
    lanes: int = LANES

    def __post_init__(self):
        _pow2(self.count, "bank count", 64)
        _pow2(self.word_bytes, "bank width", 128)
        _pow2(self.lanes, "request width", 64)

    @property
    def line_bytes(self) -> int:
        return self.count * self.word_bytes

    def bank(self, address: int) -> int:
        return integer(address, "local address", 0, MAX_ADDRESS) // self.word_bytes % self.count

    def grant(self, addresses: tuple[int | None, ...], *, access_bytes: int,
              operation: Operation = Operation.LOAD) -> Service:
        """Resolve one request, respecting the lowest outstanding lane on each bank."""
        if type(addresses) is not tuple or len(addresses) != self.lanes:
            raise InvalidIR("bank request must have exactly one address or mask per lane")
        _pow2(access_bytes, "access width", self.word_bytes)
        if type(operation) is not Operation:
            raise InvalidIR("expected a local memory access kind")
        queue = [[] for _ in range(self.count)]
        joins = {}
        active = 0
        transactions = 0
        for lane, addr in enumerate(addresses):
            if addr is None:
                continue
            integer(addr, "local address", 0, MAX_ADDRESS - access_bytes + 1)
            if addr % access_bytes:
                raise InvalidIR("unaligned scalar access")
            word = addr // self.word_bytes
            bank = word % self.count
            active += 1
            if operation is Operation.LOAD and word in joins:
                joins[word].append(lane)
            else:
                group = [lane]
                queue[bank].append(group)
                transactions += 1
                if operation is Operation.LOAD:
                    joins[word] = group
        steps = []
        for turn in range(max(map(len, queue))):
            winners = []
            for groups in queue:
                if turn < len(groups):
                    winners.extend(groups[turn])
            steps.append(tuple(sorted(winners)))
        return Service(tuple(steps), active, transactions)

    def passes(self, addresses: Iterable[int], *, reading: bool) -> int:
        """Fast path for generated, already aligned requests during layout search."""
        counts = {}
        words = (addr // self.word_bytes for addr in addresses)
        for word in set(words) if reading else words:
            bank = word % self.count
            counts[bank] = counts.get(bank, 0) + 1
        return max(counts.values(), default=0)


@dataclass(frozen=True, slots=True)
class Layout:
    """A bijection from a dense 2D panel into aligned scalar slots.

    With interleaving, a group of bank_count consecutive logical scalars
    maps one scalar per word. Consecutive groups occupy the unused parts of
    the words. XOR rotates the bank number within a group without changing
    its word row or subword position.
    """

    rows: int
    columns: int
    element_bytes: int
    banks: Banks = Banks()
    transpose: bool = False
    interleave: bool = True
    xor_shift: int | None = None

    def __post_init__(self):
        if type(self.banks) is not Banks:
            raise InvalidIR("expected a bank geometry")
        integer(self.rows, "panel rows", 1, MAX_TILE)
        integer(self.columns, "panel columns", 1, MAX_TILE)
        _pow2(self.element_bytes, "panel element width", self.banks.word_bytes)
        if type(self.transpose) is not bool or type(self.interleave) is not bool:
            raise InvalidIR("expected boolean layout selectors")
        if self.xor_shift is not None:
            integer(self.xor_shift, "XOR group shift", 0, 30)
            if not self.interleave:
                raise InvalidIR("XOR layout requires word interleaving")

    @property
    def elements(self) -> int:
        return self.rows * self.columns

    @property
    def scalars_per_word(self) -> int:
        return self.banks.word_bytes // self.element_bytes

    @property
    def bytes(self) -> int:
        width = self.banks.line_bytes
        return ceil_div(self.elements * self.element_bytes, width) * width

    @property
    def padding(self) -> int:
        return self.bytes - self.elements * self.element_bytes

    def slot(self, row: int, column: int) -> int:
        integer(row, "panel row", 0, self.rows - 1)
        integer(column, "panel column", 0, self.columns - 1)
        return self._slot(row, column)

    def _slot(self, row: int, column: int) -> int:
        linear = column * self.rows + row if self.transpose else row * self.columns + column
        if not self.interleave:
            return linear
        count = self.banks.count
        group, bank = divmod(linear, count)
        if self.xor_shift is not None:
            bank ^= (group >> self.xor_shift) & (count - 1)
        width = self.scalars_per_word
        line, sub = divmod(group, width)
        return (line * count + bank) * width + sub

    def address(self, row: int, column: int) -> int:
        return self.slot(row, column) * self.element_bytes

    def position(self, slot: int) -> tuple[int, int] | None:
        """Return None for a padding slot in the last partial line."""
        integer(slot, "physical scalar slot", 0, self.bytes // self.element_bytes - 1)
        if self.interleave:
            count = self.banks.count
            word, sub = divmod(slot, self.scalars_per_word)
            line, bank = divmod(word, count)
            group = line * self.scalars_per_word + sub
            if self.xor_shift is not None:
                bank ^= (group >> self.xor_shift) & (count - 1)
            linear = group * count + bank
        else:
            linear = slot
        if linear >= self.elements:
            return None
        if self.transpose:
            column, row = divmod(linear, self.rows)
            return row, column
        return divmod(linear, self.columns)

    def verify(self, limit: int = 65536):
        if self.elements > integer(limit, "layout verification limit", 1, MAX_TILE * MAX_TILE):
            raise InvalidIR("panel too large for layout verification")
        for row in range(self.rows):
            for column in range(self.columns):
                if self.position(self.slot(row, column)) != (row, column):
                    raise InvalidIR("local panel layout aliases two scalar positions")

    def describe(self) -> dict:
        return {**asdict(self), "bytes": self.bytes, "padding_bytes": self.padding}


@dataclass(frozen=True, slots=True)
class Requests:
    """Aggregated request statistics with multiplicities across identical warps."""

    groups: int = 0
    passes: int = 0
    worst: int = 0

    def __post_init__(self):
        integer(self.groups, "request groups", 0, MAX_ADDRESS)
        integer(self.passes, "bank passes", self.groups, MAX_ADDRESS * 64)
        integer(self.worst, "worst conflict", 0 if not self.groups else 1, 64)
        if (self.passes > self.groups * self.worst or self.worst > self.passes
                or self.passes < self.groups + self.worst - 1):
            raise InvalidIR("inconsistent bank pass counts")

    @property
    def replays(self) -> int:
        return self.passes - self.groups

    def __add__(self, other: Requests) -> Requests:
        return Requests(self.groups + other.groups, self.passes + other.passes,
                        max(self.worst, other.worst))

    def scale(self, repetitions: int) -> Requests:
        count = integer(repetitions, "request multiplicity", 0, MAX_ADDRESS)
        return Requests(self.groups * count, self.passes * count, self.worst if count else 0)

    @classmethod
    def analyze(cls, layout: Layout, groups: Iterable[tuple[tuple[int, int], ...]],
                *, reading: bool) -> Requests:
        count = total = worst = 0
        for positions in groups:
            if not 1 <= len(positions) <= layout.banks.lanes:
                raise InvalidIR("expected one active warp request")
            addresses = (layout.address(r, c) for r, c in positions)
            passes = layout.banks.passes(addresses, reading=reading)
            total += passes
            worst = max(worst, passes)
            count += 1
        return cls(count, total, worst)
