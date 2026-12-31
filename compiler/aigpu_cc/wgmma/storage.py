# SPDX-License-Identifier: Apache-2.0
"""WGMMA local panels, copy-order search and warp-shared B descriptors."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from functools import lru_cache

from ..ir import InvalidIR
from ..ir.types import integer
from ..rv64x.matrix import LANES, Role
from ..simt.packing import Fetch, Position, WordSource
from ..simt.workers import Demand, Partition, partition
from ..tile.banks import Banks
from ..tile.contraction import Panel
from ..tile.shared import LINE_BYTES, LOCAL_LIMIT
from .grid import Grid
from .instruction import BYTES_PER_LINE, K_WORDS, ROWS, Descriptor, Source


@dataclass(frozen=True, slots=True)
class Order:
    """Contiguous packed K words per line in one pass over the line axis."""

    run: int

    def __post_init__(self):
        if integer(self.run, "contiguous K words", 1, K_WORDS) not in (1, 2, 4):
            raise InvalidIR("WGMMA copy run must divide four")

    def position(self, copy: int, lines: int):
        integer(lines, "WGMMA panel length", 1, 64)
        block, slot = divmod(integer(copy, "WGMMA copy ordinal", 0, lines*K_WORDS-1), lines*self.run)
        line, extra = divmod(slot, self.run)
        return Position(line, block*self.run+extra)

    def ordinal(self, position: Position, lines: int):
        if type(position) is not Position:
            raise InvalidIR("expected a WGMMA word position")
        integer(lines, "WGMMA panel length", 1, 64)
        line = integer(position.line, "WGMMA line", 0, lines-1)
        block, extra = divmod(integer(position.group, "K word", 0, K_WORDS-1), self.run)
        return (block*lines + line)*self.run + extra


def _slot(position: Position, stripe: int, layout: Source):
    """Linear LMEM word slot when copying a panel from global storage."""
    if layout is Source.LINEAR:
        return position.line*K_WORDS + position.group
    group, line = divmod(position.line, stripe)
    half, sub = divmod(position.group, 2)
    return group*stripe*K_WORDS + (half*stripe + line)*2 + sub


@dataclass(frozen=True, slots=True)
class Service:
    """Cost for one full input panel before output and K-tail masks."""

    order: Order
    source_groups: int
    source_lines: int
    writes: int
    grants: int
    worst: int

    @property
    def score(self):
        return self.source_lines*4 + self.source_groups + self.grants*2

    @property
    def rank(self):
        return self.score, self.worst, -self.order.run

    def describe(self):
        return {**asdict(self), "score": self.score}


@lru_cache(maxsize=2048)
def _compare(lines: int, stripe: int, layout: Source, pack: int, fetch: Fetch,
             line_stride: int, group_stride: int):
    """Compare permutations on a line-aligned full tile at the operand's physical strides."""
    banks = Banks()
    trials = []
    requests = 1 if fetch is Fetch.WORD else pack
    for run in (1, 2, 4):
        order = Order(run)
        lines_read = grants = worst = 0
        groups = lines*K_WORDS // LANES
        for group in range(groups):
            cells = tuple(order.position(group*LANES + lane, lines) for lane in range(LANES))
            count = banks.passes((_slot(p, stripe, layout)*4 for p in cells), reading=False)
            grants += count
            worst = max(worst, count)
            for component in range(requests):
                transactions = set()
                for position in cells:
                    scalar = position.group*pack + component
                    byte = position.line*line_stride + scalar*group_stride
                    transactions.add(byte // LINE_BYTES)
                lines_read += len(transactions)
        trials.append(Service(order, groups*requests, lines_read, groups, grants, worst))
    return tuple(trials)


@dataclass(frozen=True, slots=True)
class Binding(WordSource):
    grid: Grid
    role: Role
    layout: Source
    panel: Panel = field(init=False)
    fetch: Fetch = field(init=False)
    trials: tuple[Service, ...] = field(init=False)
    service: Service | None = field(init=False)

    def __post_init__(self):
        if type(self.grid) is not Grid or type(self.role) is not Role or self.role is Role.C:
            raise InvalidIR("expected a WGMMA grid and one input operand")
        if type(self.layout) is not Source:
            raise InvalidIR("expected an explicit operand layout")
        expected_registers = self.grid.instruction.register_left and self.role is Role.A
        if expected_registers != (self.layout is Source.REGISTER):
            raise InvalidIR("WGMMA source mode differs from descriptor layout")
        tensor = self.grid.product.left if self.role is Role.A else self.grid.product.right
        object.__setattr__(self, "panel", tensor)
        object.__setattr__(self, "fetch", self.select_fetch())
        trials = ()
        if self.staged:
            width = self.grid.kind.input.bytes
            trials = _compare(self.lines, self.stripe, self.layout, self.grid.kind.packing,
                              self.fetch, self.line_stride*width, self.k_stride*width)
        object.__setattr__(self, "trials", trials)
        object.__setattr__(self, "service", min(trials, key=lambda t: t.rank, default=None))

    @property
    def lines(self):
        return self.grid.height if self.role is Role.A else self.grid.width

    @property
    def stripe(self):
        """Number of lines in one descriptor, which can be less than the CTA height."""
        return ROWS if self.role is Role.A else self.grid.width

    @property
    def words(self):
        return self.lines*K_WORDS

    @property
    def staged(self):
        return self.layout is not Source.REGISTER

    @property
    def local_bytes(self):
        return self.words*4 if self.staged else 0

    @property
    def pitch(self):
        if not self.staged:
            raise InvalidIR("register operands have no pitch")
        return BYTES_PER_LINE if self.layout is Source.LINEAR else 0

    @property
    def order(self):
        if self.service is None:
            raise InvalidIR("register operands have no cooperative copy")
        return self.service.order

    @property
    def readers(self):
        return self.grid.consumers if self.role is Role.B else 1

    @property
    def demand(self):
        if not self.staged:
            raise InvalidIR("register operands have no producer team")
        count = 1 if self.fetch is Fetch.WORD else self.grid.kind.packing
        return Demand(self.role, self.words, count)

    def _check(self, position):
        if type(position) is not Position:
            raise InvalidIR("expected packed WGMMA position")
        integer(position.line, "WGMMA input line", 0, self.lines-1)
        integer(position.group, "WGMMA K group", 0, K_WORDS-1)

    def slot(self, position):
        self._check(position)
        if not self.staged:
            raise InvalidIR("register operands have no local slots")
        return _slot(position, self.stripe, self.layout)

    def verify(self):
        positions = {Position(line, word) for line in range(self.lines) for word in range(K_WORDS)}
        if self.staged:
            if {self.slot(p) for p in positions} != set(range(self.words)):
                raise InvalidIR("local WGMMA panel does not cover each word exactly once")
            for position in positions:
                ordinal = self.order.ordinal(position, self.lines)
                if self.order.position(ordinal, self.lines) != position:
                    raise InvalidIR("WGMMA copy order does not round-trip")
        else:
            instruction = self.grid.instruction
            for position in positions:
                row = position.line % ROWS
                lane, reg = instruction.input_register(row, position.group)
                if instruction.input_position(lane, reg) != (row, position.group):
                    raise InvalidIR("WGMMA input register layout does not round-trip")
        for tile in {0, self.grid.tiles-1}:
            for step in {0, self.grid.depth.count-1}:
                self.read(tile, step, Position(0, 0))
                self.read(tile, step, Position(self.lines-1, K_WORDS-1))

    def describe(self):
        return {
            "role": self.role.value,
            "layout": self.layout.value,
            "lines": self.lines,
            "descriptor_lines": self.stripe if self.staged else None,
            "readers_per_word": self.readers,
            "fetch": self.fetch.value,
            "local_bytes": self.local_bytes,
            "storage_strides": {"line": self.line_stride, "k": self.k_stride},
            "copy_order": self.service.describe() if self.service else None,
            "order_trials": [trial.describe() for trial in self.trials],
        }


@dataclass(frozen=True, slots=True)
class Storage:
    grid: Grid
    left: Binding
    right: Binding
    slots: int
    workers: Partition = field(init=False)

    def __post_init__(self):
        integer(self.slots, "WGMMA ring capacity", 1, 4)
        if (type(self.grid) is not Grid or type(self.left) is not Binding or type(self.right) is not Binding
                or self.left.role is not Role.A or self.right.role is not Role.B
                or self.left.grid != self.grid or self.right.grid != self.grid):
            raise InvalidIR("expected a matched pair of WGMMA operand panels")
        jobs = tuple(b.demand for b in self.staged)
        team = partition(self.grid.consumers, self.grid.producers, jobs)
        object.__setattr__(self, "workers", team)

    @property
    def staged(self):
        return (self.left, self.right) if self.left.staged else (self.right,)

    @property
    def stride(self):
        return self.left.local_bytes + self.right.local_bytes

    @property
    def local_bytes(self):
        return self.stride*self.slots

    def binding(self, role: Role):
        if role is Role.A:
            return self.left
        if role is Role.B:
            return self.right
        raise InvalidIR("expected a WGMMA input role")

    def base(self, role: Role, step: int):
        integer(step, "WGMMA K step", 0, self.grid.depth.count-1)
        if not self.binding(role).staged:
            raise InvalidIR("no local buffer for direct register A")
        offset = self.left.local_bytes if role is Role.B else 0
        return (step % self.slots)*self.stride + offset

    def descriptor(self, role: Role, step: int, warp: int, *, local_origin: int = 0):
        integer(warp, "WGMMA consumer warp", 0, self.grid.consumers-1)
        integer(local_origin, "CTA LMEM offset", 0, LOCAL_LIMIT-self.local_bytes)
        if local_origin % LINE_BYTES:
            raise InvalidIR("WGMMA requires cache-line aligned local storage")
        offset = self.base(role, step) + local_origin
        binding = self.binding(role)
        if role is Role.A:
            offset += warp*ROWS*BYTES_PER_LINE
        return Descriptor(offset, binding.pitch)

    def verify(self):
        if self.local_bytes > LOCAL_LIMIT or self.stride % LINE_BYTES:
            raise InvalidIR("invalid WGMMA collective footprint")
        self.workers.verify()
        self.left.verify()
        self.right.verify()
        for binding in self.staged:
            role = binding.role
            demand = self.workers.job(role).demand
            if demand != binding.demand:
                raise InvalidIR("copy demand does not match its WGMMA input")
            for step in range(min(self.slots, self.grid.depth.count)):
                base = self.base(role, step)
                for warp in self.workers.consumers.warps:
                    desc = self.descriptor(role, step, warp)
                    desc.verify(binding.stripe, base, base + binding.local_bytes)
                    if step:
                        continue
                    for line in range(binding.stripe):
                        row = warp*ROWS + line if role is Role.A else line
                        for group in range(K_WORDS):
                            relative = binding.slot(Position(row, group))*4
                            if base+relative != desc.address(line, group, binding.stripe):
                                raise InvalidIR("descriptor fetch differs from WGMMA copy slot")

    def describe(self):
        return {
            "left": self.left.describe(),
            "right": self.right.describe(),
            "workers": self.workers.describe(),
            "slots": self.slots,
            "stride": self.stride,
            "local_bytes": self.local_bytes,
        }
