# SPDX-License-Identifier: Apache-2.0
"""Shared KV ring layout and warp-level copy assignment for online attention."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..ir import InvalidIR, Layout
from ..ir.types import integer
from ..passes import CapacityError
from ..rv64x.matrix import Role
from ..simt.workers import Demand, Job, Partition, partition
from ..tile.banks import Banks, Operation
from ..tile.block import LANES, WARPS, ceil_div
from ..tile.shared import LOCAL_LIMIT
from .grid import Grid
from .problem import Operand


BANKS = Banks()
MAX_SLOTS = 3


@dataclass(frozen=True, slots=True)
class Panel:
    """One padded row-major FP32 scratch array, indexed in 64-bit bank words.

    Consecutive groups of eight scalars occupy alternating halves of a
    bank line. Rotating banks by the low three row bits lets a copy warp
    also walk a column-major source down eight rows without collisions.
    """

    operand: Operand
    rows: int
    columns: int
    down: bool

    def __post_init__(self):
        if self.operand is not Operand.KEY and self.operand is not Operand.VALUE:
            raise InvalidIR("expected a key or value panel")
        integer(self.rows, "shared KV rows", 1, 32)
        if integer(self.columns, "shared KV columns", LANES, 256) % LANES:
            raise InvalidIR("attention scratch columns must be whole warps")
        if type(self.down) is not bool or self.down and self.rows % LANES:
            raise InvalidIR("column copies require whole row groups")

    @property
    def role(self):
        return Role.A if self.operand is Operand.KEY else Role.B

    @property
    def words(self):
        return self.rows*self.columns

    @property
    def nbytes(self):
        return ceil_div(self.words*4, BANKS.line_bytes)*BANKS.line_bytes

    def position(self, ordinal: int):
        integer(ordinal, "attention copy index", 0, self.words-1)
        if self.down:
            column, row = divmod(ordinal, self.rows)
            return row, column
        return divmod(ordinal, self.columns)

    def ordinal(self, row: int, column: int):
        integer(row, "panel row", 0, self.rows-1)
        integer(column, "panel column", 0, self.columns-1)
        return column*self.rows+row if self.down else row*self.columns+column

    def offset(self, row: int, column: int):
        """Relative byte offset of a padded logical cell."""
        integer(row, "panel row", 0, self.rows-1)
        integer(column, "panel column", 0, self.columns-1)
        line, position = divmod(row*self.columns+column, 2*LANES)
        bank = (row ^ column) & (LANES-1)
        return line*BANKS.line_bytes+bank*BANKS.word_bytes+(position//LANES)*4

    def cell(self, offset: int):
        """Return None for aligned storage beyond the final live bank group."""
        if integer(offset, "panel offset", 0, self.nbytes-1) % 4:
            raise InvalidIR("unaligned attention scratch address")
        line, within = divmod(offset, BANKS.line_bytes)
        bank, half = divmod(within, BANKS.word_bytes)
        group = (line*2+half//4)*LANES
        if group >= self.words:
            return None
        row, column = divmod(group, self.columns)
        return row, column+(bank ^ (row & (LANES-1)))

    def verify(self):
        """Verify both producer and consumer warp requests exhaustively."""
        for group in range(0, self.words, LANES):
            reads = []
            writes = []
            for ordinal in range(group, group+LANES):
                reads.append(self.offset(*divmod(ordinal, self.columns)))
                point = self.position(ordinal)
                offset = self.offset(*point)
                if self.ordinal(*point) != ordinal or self.cell(offset) != point:
                    raise InvalidIR("attention scratch layout is not invertible")
                writes.append(offset)
            for request, op in ((reads, Operation.LOAD), (writes, Operation.STORE)):
                service = BANKS.grant(tuple(request), access_bytes=4, operation=op)
                if service.replays or service.transactions != LANES:
                    raise InvalidIR("attention panel access requires bank arbitration")

    def describe(self):
        return {**asdict(self), "words": self.words, "bytes": self.nbytes,
                "trailing_padding_bytes": self.nbytes-self.words*4}


@dataclass(frozen=True, slots=True)
class Cell:
    operand: Operand
    slot: int
    row: int
    column: int
    byte: int

    @property
    def bank(self):
        return BANKS.bank(self.byte)


@dataclass(frozen=True, slots=True)
class Storage:
    grid: Grid
    slots: int
    key: Panel = field(init=False)
    value: Panel = field(init=False)
    workers: Partition = field(init=False)

    def __post_init__(self):
        if type(self.grid) is not Grid:
            raise InvalidIR("expected a checked attention grid")
        integer(self.slots, "attention ring slots", 1, MAX_SLOTS)
        shape, p = self.grid.shape, self.grid.problem
        for name, operand, width in (("key", Operand.KEY, self.grid.padded_width),
                                     ("value", Operand.VALUE, shape.channels)):
            down = p.spec(operand).layout is Layout.COLUMN and shape.keys % LANES == 0
            object.__setattr__(self, name, Panel(operand, shape.keys, width, down))
        if self.local_bytes > LOCAL_LIMIT:
            raise CapacityError("attention panels exceed per-core local memory")
        jobs = tuple(Demand(panel.role, panel.words, 1) for panel in self.panels)
        if sum(p.words for p in self.panels) < shape.producers*LANES:
            raise CapacityError("attention producer group would contain idle warps")
        object.__setattr__(self, "workers", partition(shape.consumers, shape.producers, jobs))

    @property
    def panels(self):
        return self.key, self.value

    @property
    def words(self):
        return self.key.words+self.value.words

    @property
    def stride(self):
        return self.key.nbytes+self.value.nbytes

    @property
    def local_bytes(self):
        return self.slots*self.stride

    @property
    def occupancy(self):
        return min(WARPS//self.grid.shape.warps, LOCAL_LIMIT//self.local_bytes)

    def panel(self, operand: Operand):
        for panel in self.panels:
            if operand is panel.operand:
                return panel
        raise InvalidIR("operand has no attention scratch allocation")

    def job(self, operand: Operand) -> Job:
        return self.workers.job(self.panel(operand).role)

    def base(self, operand: Operand, step: int):
        integer(step, "attention ring step", 0, self.grid.keys.count-1)
        offset = 0 if self.panel(operand) is self.key else self.key.nbytes
        return (step%self.slots)*self.stride+offset

    def cell(self, operand: Operand, step: int, row: int, column: int):
        byte = self.base(operand, step)+self.panel(operand).offset(row, column)
        return Cell(operand, step%self.slots, row, column, byte)

    def lookup(self, byte: int):
        """Invert a byte address in the CTA's allocation to a resident ring cell."""
        slot, offset = divmod(integer(byte, "attention byte", 0, self.local_bytes-1), self.stride)
        if offset < self.key.nbytes:
            panel = self.key
        else:
            offset -= self.key.nbytes
            panel = self.value
        point = panel.cell(offset)
        if point is None:
            return None
        return Cell(panel.operand, slot, *point, byte)

    def verify(self):
        self.workers.verify()
        for panel in self.panels:
            panel.verify()
            for step in range(min(self.slots, self.grid.keys.count)):
                for ordinal in (0, panel.words-1):
                    cell = self.cell(panel.operand, step, *panel.position(ordinal))
                    if self.lookup(cell.byte) != cell:
                        raise InvalidIR("inconsistent KV ring panel bases")
        if self.local_bytes % BANKS.line_bytes:
            raise InvalidIR("misaligned KV scratch allocation")

    def describe(self):
        return {
            "bank_layout": asdict(BANKS),
            "slots": self.slots,
            "stride_bytes": self.stride,
            "local_bytes": self.local_bytes,
            "resident_blocks_bound": self.occupancy,
            "panels": [panel.describe() for panel in self.panels],
            "copy_assignment": self.workers.describe(),
        }
