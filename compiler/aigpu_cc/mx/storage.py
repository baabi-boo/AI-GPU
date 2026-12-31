# SPDX-License-Identifier: Apache-2.0
"""Per-CTA metadata and optional packed value panels with reusable scale rows."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import LANES, Role, WORDS
from ..simt.placement import Placement, Staging, choose
from ..simt.workers import Demand, Partition
from .grid import Grid
from .instruction import METADATA_BYTES, METADATA_WORDS
from .packing import Assignment


@dataclass(frozen=True, slots=True)
class Panel:
    """Every distinct group of eight source lines owns exactly one metadata load."""

    grid: Grid
    role: Role
    staged: bool
    placement: Placement | None = field(init=False)

    def __post_init__(self):
        if type(self.grid) is not Grid or type(self.staged) is not bool:
            raise InvalidIR("expected MX grid and staging flag")
        self.grid.product.operand(self.role)
        layout = choose(self.lines, self.across, self.reuse) if self.staged else None
        object.__setattr__(self, "placement", layout)

    @property
    def source(self):
        return self.grid.product.operand(self.role)

    @property
    def groups(self):
        return self.grid.rectangle.rows if self.role is Role.A else self.grid.rectangle.columns

    @property
    def reuse(self):
        return self.grid.rectangle.warps // self.groups

    @property
    def lines(self):
        return self.groups*LANES

    @property
    def across(self):
        strides = self.source.data_strides
        return strides.line < strides.contracted

    @property
    def metadata_words(self):
        return self.groups * METADATA_WORDS

    @property
    def data_words(self):
        return self.lines * WORDS if self.staged else 0

    @property
    def copies(self):
        return self.metadata_words + self.data_words

    @property
    def bytes(self):
        storage = self.placement.layout.bytes if self.staged else 0
        return self.groups*METADATA_BYTES + storage

    @property
    def demand(self):
        # Each metadata word gathers up to four scale bytes, including
        # neutral initialization of otherwise unused AGU cells.
        return Demand(self.role, self.copies, 4)

    def warp_base(self, warp: int):
        row, col = self.grid.rectangle.coordinates(warp)
        return row if self.role is Role.A else col

    def metadata(self, word: int, byte: int):
        """Map a physical AGU byte to (line, K scale group) within the panel."""
        group, lane = divmod(integer(word, "MX metadata word", 0, self.metadata_words-1), METADATA_WORDS)
        index = lane*4 + integer(byte, "metadata byte", 0, 3)
        line, scale = divmod(index, self.grid.product.instruction.factors)
        if line >= 8:
            return None
        return group*8 + line, scale

    def location(self, line: int, scale: int):
        group, local = divmod(integer(line, "MX panel line", 0, self.lines-1), LANES)
        count = self.grid.product.instruction.factors
        index = local*count + integer(scale, "metadata group", 0, count-1)
        return group * METADATA_WORDS + index//4, index%4

    def coordinates(self, copy: int):
        """The data words follow all scale words in producer assignment order."""
        offset = integer(copy, "value copy", self.metadata_words, self.copies-1) - self.metadata_words
        if self.across:
            group, line = divmod(offset, self.lines)
            return line, group
        return divmod(offset, WORDS)

    def position(self, lane: int, logical: int):
        """From a lane and logical A/B register to warp-local line and 32-bit K word."""
        integer(logical, "fragment register", 0, WORDS-1)
        line, half = divmod(integer(lane, "fragment lane", 0, LANES-1), 2)
        if self.role is Role.A:
            outer, inner = divmod(logical, 4)
        else:
            inner, outer = divmod(logical, 2)
        return line + 4*outer, half + 2*inner

    def data_slot(self, line: int, word: int):
        if self.placement is None:
            raise InvalidIR("direct MX values have no local slot")
        return self.metadata_words + self.placement.layout.slot(line, word)

    def verify(self):
        factors = self.grid.product.instruction.factors
        observed = set()
        for word in range(self.metadata_words):
            for byte in range(4):
                cell = self.metadata(word, byte)
                if cell is None:
                    continue
                if cell in observed or self.location(*cell) != (word, byte):
                    raise InvalidIR("MX metadata layout does not round-trip")
                observed.add(cell)
        if len(observed) != self.lines*factors:
            raise InvalidIR("MX metadata layout is incomplete")
        if self.staged:
            slots = {self.data_slot(*self.coordinates(i)) for i in range(self.metadata_words, self.copies)}
            if len(slots) != self.data_words or min(slots) < self.metadata_words or max(slots)*4 >= self.bytes:
                raise InvalidIR("MX packed data conflicts with scale addresses")
        expected = {(i, j) for i in range(LANES) for j in range(WORDS)}
        mapped = {self.position(lane, reg) for lane in range(LANES) for reg in range(WORDS)}
        if expected != mapped:
            raise InvalidIR("MX register and lane map is incomplete")

    def describe(self):
        return {
            "role": self.role.value,
            "lines": self.lines,
            "reuse": self.reuse,
            "metadata_words": self.metadata_words,
            "used_metadata_bytes": self.lines*self.grid.product.instruction.factors,
            "value_words": self.data_words,
            "value_copy_order": ("across" if self.across else "along") if self.staged else None,
            "placement": self.placement.describe() if self.staged else None,
            "bytes": self.bytes,
        }


@dataclass(frozen=True, slots=True)
class Storage:
    grid: Grid
    staging: Staging
    slots: int
    left: Panel = field(init=False)
    right: Panel = field(init=False)
    assignment: Assignment = field(init=False)

    def __post_init__(self):
        integer(self.slots, "MX pipeline slots", 1, 2)
        if type(self.staging) is not Staging or type(self.grid) is not Grid:
            raise InvalidIR("expected an MX grid and explicit staging mode")
        roles = self.staging.roles
        if not roles and (self.slots > 1 or self.grid.producers):
            raise InvalidIR("direct MX values require a cooperative single slot")
        left = Panel(self.grid, Role.A, Role.A in roles)
        right = Panel(self.grid, Role.B, Role.B in roles)
        assignment = Assignment.search(left, right)
        object.__setattr__(self, "left", left)
        object.__setattr__(self, "right", right)
        object.__setattr__(self, "assignment", assignment)

    @property
    def workers(self) -> Partition:
        return self.assignment.selected.partition

    @property
    def panels(self):
        return self.left, self.right

    @property
    def stride(self):
        return self.left.bytes + self.right.bytes

    @property
    def local_bytes(self):
        return self.stride*self.slots

    def panel(self, role: Role):
        if role is Role.A:
            return self.left
        if role is Role.B:
            return self.right
        raise InvalidIR("expected an MX input role")

    def base(self, role: Role, step: int):
        integer(step, "MX K tile", 0, self.grid.depth.count-1)
        extra = 0 if self.panel(role) is self.left else self.left.bytes
        return (step%self.slots)*self.stride + extra

    def metadata(self, role: Role, step: int, warp: int):
        """CTA-relative byte address for the warp's uniform TCU_LD base."""
        return self.base(role, step) + self.panel(role).warp_base(warp)*METADATA_BYTES

    def verify(self):
        self.assignment.verify(self.left, self.right)
        for panel in self.panels:
            panel.verify()
            if panel.bytes % METADATA_BYTES:
                raise InvalidIR("MX panel is not a multiple of one AGU read")
            for step in range(min(self.grid.depth.count, self.slots)):
                for warp in self.workers.consumers.warps:
                    offset = self.metadata(panel.role, step, warp)
                    if offset % METADATA_BYTES or offset + METADATA_BYTES > self.local_bytes:
                        raise InvalidIR("MX metadata crosses a local memory boundary")

    def describe(self):
        return {
            "staging": self.staging.value,
            "slots": self.slots,
            "slot_bytes": self.stride,
            "local_bytes": self.local_bytes,
            "left": self.left.describe(),
            "right": self.right.describe(),
            "partition": self.assignment.describe(),
        }
