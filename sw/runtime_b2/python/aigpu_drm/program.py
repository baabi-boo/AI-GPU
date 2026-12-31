# SPDX-License-Identifier: Apache-2.0
"""Queue descriptors, page-bounded packet planning and execution receipts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

from . import _abi as a
from ._base import Owned, bounded, checked, number, optional
from .config import PUBLIC
from .region import Region


class Operation(IntEnum):
    EXPECT = 0
    COPY = 1
    BLIT = 2
    FILL64 = 3
    SIGNAL = 4
    WAIT = 5
    FENCE = 6


class Compare(IntEnum):
    EQUAL = 0
    AT_LEAST = 1
    GREATER = 2
    DIFFERENT = 3


class Scope(IntEnum):
    DMA = 0
    GPU = 1


@dataclass(frozen=True)
class Budget:
    """Execution limits per program. Zero faults disables automatic resolution."""

    sweeps: int = 65536
    faults: int = 65536
    cookie: int = 0

    def _record(self):
        return a.Budget(number(self.sweeps, "sweeps", PUBLIC, 1), number(self.faults, "faults", PUBLIC),
                        number(self.cookie, "cookie"))


@dataclass(frozen=True)
class PacketLimits:
    """Maximum distinct pages and payload per packet and command count per move."""

    pages: int = 32
    bytes: int = 262144
    commands: int = 65536

    def _record(self):
        return a.PacketLimits(number(self.pages, "pages", 32, 1), number(self.bytes, "bytes", 262144, 1),
                              number(self.commands, "commands", 65536, 1))


@dataclass(frozen=True)
class Instruction:
    """Arguments are borrowed up to recording. Lane numbers are physical bit indices."""

    operation: Operation
    lane: int = 0
    destination: Region | None = None
    source: Region | None = None
    value: int = 0
    comparison: Compare = Compare.EQUAL
    scope: Scope = Scope.DMA
    dst_row: int = 0
    dst_plane: int = 0
    src_row: int = 0
    src_plane: int = 0
    row_bytes: int = 0
    rows: int = 0
    planes: int = 0

    @classmethod
    def expect(cls, source, version):
        """Check a backing version before submitting any lanes of a program."""
        return cls(Operation.EXPECT, source=source, value=number(version, "version", minimum=1))

    @classmethod
    def copy(cls, destination, source, *, lane=0):
        """Contiguous move. Overlap within one object uses memmove direction."""
        return cls(Operation.COPY, lane, destination, source)

    @classmethod
    def blit(cls, destination, source, row_bytes, rows, *, planes=1, dst_row=None,
             dst_plane=None, src_row=None, src_plane=None, lane=0):
        """Byte strides default to packed rows and planes, including end-of-row padding."""
        width = number(row_bytes, "row_bytes", minimum=1)
        height = number(rows, "rows", PUBLIC, 1)
        depth = number(planes, "planes", PUBLIC, 1)
        dst = width if dst_row is None else number(dst_row, "dst_row")
        src = width if src_row is None else number(src_row, "src_row")
        return cls(Operation.BLIT, lane, destination, source, dst_row=dst, src_row=src,
                   dst_plane=dst * height if dst_plane is None else dst_plane,
                   src_plane=src * height if src_plane is None else src_plane,
                   row_bytes=width, rows=height, planes=depth)

    @classmethod
    def fill64(cls, destination, word, *, lane=0):
        return cls(Operation.FILL64, lane, destination, value=word)

    @classmethod
    def signal(cls, destination, value, *, lane=0):
        return cls(Operation.SIGNAL, lane, destination, value=value)

    @classmethod
    def wait(cls, source, value, *, comparison=Compare.EQUAL, lane=0):
        return cls(Operation.WAIT, lane, source=source, value=value, comparison=comparison)

    @classmethod
    def fence(cls, scope=Scope.DMA, *, lane=0):
        return cls(Operation.FENCE, lane, scope=scope)

    def _operands(self):
        for operand in (self.destination, self.source):
            if operand is not None:
                yield checked(operand, Region)

    def _record(self, handles):
        return a.Instruction(
            checked(self.operation, Operation),
            number(self.lane, "lane", 63),
            handles[id(self.destination)] if self.destination is not None else 0,
            handles[id(self.source)] if self.source is not None else 0,
            number(self.value, "value"),
            checked(self.comparison, Compare),
            checked(self.scope, Scope),
            number(self.dst_row, "dst_row"),
            number(self.dst_plane, "dst_plane"),
            number(self.src_row, "src_row"),
            number(self.src_plane, "src_plane"),
            number(self.row_bytes, "row_bytes"),
            number(self.rows, "rows", PUBLIC),
            number(self.planes, "planes", PUBLIC),
        )

    def plan(self, limits=None):
        """Split a lane-independent COPY, BLIT or FILL64 into bounded queue packets."""
        options = optional(limits, PacketLimits)
        regions = tuple(self._operands())
        if not regions:
            raise ValueError("a page move needs a destination")
        owner = regions[0]
        with owner._pin(*regions[1:]) as handles:
            wire = self._record(dict(zip(map(id, regions), handles)))
            return owner._api.create(Move, "DrmMoveCreate", wire, options)


def record(lease, instructions):
    """Record once per unique view. Native programs retain their own references."""
    ops = bounded(instructions, 65536)
    regions = {id(r): r for op in ops for r in checked(op, Instruction)._operands()}
    with lease._pin(*regions.values()) as refs:
        handles = dict(zip(regions, refs[1:]))
        table = (a.Instruction * len(ops))()
        for index, op in enumerate(ops):
            table[index] = op._record(handles)
        return lease._api.create(Program, "DrmProgramCreate", refs[0], len(table), table)


class Program(Owned):
    """An immutable multi-lane queue submission with captured operands."""

    @property
    def cost(self):
        return self._query(a.Cost, "DrmProgramCost")

    def run(self, budget=None):
        """Return a receipt on dispatch errors too. Call report.check() for success."""
        return self._create(Report, "DrmProgramRun", optional(budget, Budget))


class Report(Owned):
    """Execution status and per-lane details, including stopped head packets."""

    @property
    def info(self):
        return self._query(a.ReportInfo, "DrmReportGet")

    def lane(self, index):
        """Index the ordered list of used lanes, independent of the lane bit number."""
        return self._query(a.Lane, "DrmReportLane", number(index, "index"))

    def check(self):
        """Raise DriverError for a failed dispatch. This receipt stays readable."""
        self._call("DrmReportCheck")


class Move(Owned):
    """The ordered packetization of one move, without queue assignment."""

    @property
    def cost(self):
        return self._query(a.MoveCost, "DrmMoveGet")

    def packet(self, index):
        return self._query(a.Packet, "DrmMovePacket", number(index, "index"))

    def __iter__(self):
        for index in range(self.cost.commands):
            yield self.packet(index)

    def batches(self, lane, *, packets=256):
        """Group consecutive packets for a reserved lane. At most 256 per submission."""
        return self._create(Batches, "DrmMoveBatches", number(lane, "lane", 63),
                            number(packets, "packets", 256, 1))


class Batches(Owned):
    """An ordered list of bounded programs. Dispatch stops on the first failure."""

    @property
    def cost(self):
        return self._query(a.Cost, "DrmBatchesCost")

    def __len__(self):
        return self._query(a.Size, "DrmBatchesSize").value

    def program(self, index):
        return self._create(Program, "DrmBatchesAt", number(index, "index"))

    def run(self, budget=None):
        return self._create(BatchReport, "DrmBatchesRun", optional(budget, Budget))

    def compile(self, bridge, budget=None):
        """Build a B2 host graph for replay, one node per batch."""
        from .host import Bridge, Executable

        with self._pin(checked(bridge, Bridge)) as (owner, target):
            return self._api.create(Executable, "DrmBatchesCompile", owner, target, optional(budget, Budget))


class BatchReport(Owned):
    """Receipt for an attempted prefix. A stopped program has its own report."""

    @property
    def info(self):
        return self._query(a.BatchInfo, "DrmBatchGet")

    def report(self, index):
        return self._create(Report, "DrmBatchAt", number(index, "index"))

    def check(self):
        self._call("DrmBatchCheck")
