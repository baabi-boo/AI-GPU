# SPDX-License-Identifier: Apache-2.0
"""Warp tiling and shared staging for compressed values, selectors and dense candidates."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..ir import InvalidIR
from ..ir.types import integer
from ..passes import CapacityError
from ..rv64x.matrix import MatrixType, Role
from ..simt.grid import Rectangle, WarpGrid
from ..simt.placement import Staging
from ..simt.planner import WarpPolicy
from ..simt.workers import Group
from ..tile.block import Split, Traversal, ceil_div
from ..tile.planner import COMPUTE_CORES, MAX_THREAD_ITEMS
from ..tile.shared import LINE_BYTES, LOCAL_LIMIT
from .instruction import micro_ops, physical, words
from .problem import Problem


@dataclass(frozen=True, slots=True)
class Destination:
    coordinates: tuple[int, ...]
    byte: int
    logical: int
    fpr: int


@dataclass(frozen=True, slots=True)
class Task:
    item: int
    tile: int
    warp: int
    lane: int
    thread: int
    block: int
    round: int
    consumer: bool
    destinations: tuple[Destination, ...]

    @property
    def worker(self):
        return self.warp*8+self.lane

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Grid(WarpGrid):
    product: Problem
    rectangle: Rectangle
    traversal: Traversal
    max_blocks: int
    producers: int = 0
    rows: Split = field(init=False)
    columns: Split = field(init=False)
    depth: Split = field(init=False)

    def __post_init__(self):
        if (type(self.product) is not Problem or type(self.rectangle) is not Rectangle
                or type(self.traversal) is not Traversal):
            raise InvalidIR("expected a sparse contraction and a warp tile traversal")
        integer(self.max_blocks, "sparse block limit", 1, 1024)
        integer(self.producers, "sparse producer count", 0, 8-self.rectangle.warps)
        object.__setattr__(self, "rows", Split(self.product.m, self.rectangle.height))
        object.__setattr__(self, "columns", Split(self.product.n, self.rectangle.width))
        object.__setattr__(self, "depth", Split(self.product.k, self.kind.depth))

    @property
    def kind(self) -> MatrixType:
        return self.product.kind

    @property
    def issued_macs(self):
        return super(Grid, self).issued_macs//2

    @property
    def consumers(self):
        return Group(0, self.rectangle.warps)

    @property
    def writers(self):
        return Group(self.rectangle.warps, self.producers) if self.producers else self.consumers

    def task(self, item: int):
        tile, worker = divmod(integer(item, "sparse item", 0, self.items-1), self.block_size)
        warp, lane = divmod(worker, 8)
        turn, block = divmod(tile, self.blocks)
        active = warp < self.rectangle.warps
        destinations = []
        if active:
            area = self.warp(tile, warp)
            for word in words(Role.C):
                row = (word//4)*4 + lane//2
                column = (word%4)*2 + lane%2
                if row >= area.height or column >= area.width:
                    continue
                index = self.product.output(area.batch, area.row+row, area.column+column)
                byte = self.product.operation.type.byte_offset(index)
                destinations.append(Destination(index, byte, word, physical(Role.C, word)))
        return Task(item, tile, warp, lane, item%self.threads, block, turn, active, tuple(destinations))

    def owner(self, coordinates):
        batch, row, column = self.product.cell(coordinates)
        outer_m, offset_m = self.rows.locate(row)
        outer_n, offset_n = self.columns.locate(column)
        index = self.traversal.ordinal(outer_m, outer_n, self.rows.count, self.columns.count)
        tile = batch*self.plane+index
        warp = self.rectangle.index(offset_m//8, offset_n//8)
        worker = warp*8+(row%4)*2+column%2
        task = self.task(tile*self.block_size+worker)
        for dest in task.destinations:
            if dest.coordinates == coordinates:
                return task, dest
        raise InvalidIR("sparse destination has no unique writer")

    def describe(self):
        return {
            "rectangle": asdict(self.rectangle), "traversal": asdict(self.traversal),
            "consumers": self.consumers.describe(), "writers": self.writers.describe(),
            "blocks": self.blocks, "tiles": self.tiles, "items": self.items,
            "threads_per_block": self.block_size, "steps": self.depth.count,
            "row_tiles": self.rows.count, "column_tiles": self.columns.count,
            "tail": [self.rows.final, self.columns.final, self.depth.final],
            "fully_masked_warps": self.tiles*self.rectangle.warps-self.active_warps,
            "wmma_sp": self.matrix_ops, "issued_products": self.issued_macs,
            "masked_products": self.issued_macs-self.product.products,
        }


@dataclass(frozen=True, slots=True)
class Panel:
    """Packed words by line with an XOR permutation in shared memory."""

    role: Role
    lines: int
    staged: bool
    word_access: bool

    def __post_init__(self):
        if type(self.role) is not Role or self.role is Role.C:
            raise InvalidIR("expected left or right sparse collective operand")
        if integer(self.lines, "sparse panel lines", 8, 64) % 8:
            raise InvalidIR("a sparse panel spans whole warp tiles")
        if type(self.staged) is not bool or type(self.word_access) is not bool:
            raise InvalidIR("invalid sparse panel mode")

    @property
    def port(self):
        return 0 if self.role is Role.A else 2

    @property
    def groups(self):
        return len(words(self.role))

    @property
    def size(self):
        return self.lines*self.groups

    @property
    def bytes(self):
        return 4*self.size if self.staged else 0

    @property
    def name(self):
        return "a" if self.role is Role.A else "b"

    def location(self, lane, word):
        integer(lane, "sparse source lane", 0, 7)
        integer(word, "sparse source register", 0, self.groups-1)
        if self.role is Role.A:
            return (word//2)*4+lane//2, (word%2)*2+lane%2
        return (word%4)*2+lane//4, (word//4)*4+lane%4

    def slot(self, line, group):
        """Neighboring lane pairs read the same 64-bit bank word in one grant."""
        integer(line, "sparse line", 0, self.lines-1)
        integer(group, "sparse packed word", 0, self.groups-1)
        shift = (line >> 1)*2 if self.role is Role.A else line*4
        return line*self.groups+(group ^ (shift % self.groups))

    def invert(self, slot):
        line, offset = divmod(integer(slot, "panel slot", 0, self.size-1), self.groups)
        return line, self.slot(line, offset) % self.groups

    def describe(self):
        return {**asdict(self), "size_words": self.size, "local_bytes": self.bytes}


@dataclass(frozen=True, slots=True)
class Storage:
    """All routes stage selector packets. Operand words can remain direct global loads."""

    grid: Grid
    mode: Staging
    slots: int
    left: Panel = field(init=False)
    right: Panel = field(init=False)

    def __post_init__(self):
        if type(self.grid) is not Grid or type(self.mode) is not Staging or self.mode is Staging.AUTO:
            raise InvalidIR("expected a sparse grid and a resolved staging mode")
        integer(self.slots, "sparse pipeline slots", 1, 2)
        if self.mode is Staging.DIRECT and (self.slots > 1 or self.grid.producers):
            raise InvalidIR("staged values are required for a dedicated or pipelined copy")
        for name, role, lines, port in (("left", Role.A, self.grid.rows.tile, 0),
                                        ("right", Role.B, self.grid.columns.tile, 2)):
            panel = Panel(role, lines, role in self.mode.roles, self.grid.product.whole_words(port))
            object.__setattr__(self, name, panel)

    @property
    def panels(self):
        return self.left, self.right

    @property
    def metadata_words(self):
        return self.grid.rectangle.rows*8

    @property
    def stride(self):
        raw = 4*self.metadata_words+self.left.bytes+self.right.bytes
        return ceil_div(raw, LINE_BYTES)*LINE_BYTES

    @property
    def local_bytes(self):
        return self.stride*self.slots

    def offset(self, panel: Panel):
        if panel not in self.panels or not panel.staged:
            raise InvalidIR("panel has no sparse local storage")
        return self.metadata_words*4 + (self.left.bytes if panel == self.right else 0)

    def lookup(self, byte: int):
        integer(byte, "sparse local byte", 0, self.local_bytes-1)
        slot, within = divmod(byte, self.stride)
        word, part = divmod(within, 4)
        base = {"slot": slot, "byte_in_word": part}
        if word < self.metadata_words:
            return {**base, "region": "selectors", "warp_row": word//8, "lane": word%8}
        for panel in self.panels:
            if panel.staged:
                relative = word-self.offset(panel)//4
                if 0 <= relative < panel.size:
                    line, group = panel.invert(relative)
                    return {**base, "region": panel.role.value, "line": line, "word": group}
        return {**base, "region": "padding"}

    def selector_worker(self, tile, local_word):
        """Whether the local word can read any real selectors on any K step of this tile."""
        integer(local_word, "selector transfer word", 0, self.metadata_words-1)
        warp_row, lane = divmod(local_word, 8)
        if lane >= self.grid.kind.depth//4:
            return False
        start = warp_row*8 + (lane%4//2)*4 + (lane//4)*(8//self.grid.kind.packing)
        if start >= self.grid.window(tile).height:
            return False
        return self.grid.product.k > (lane%2)*(self.grid.kind.depth//2)

    def check_fault(self, task: Task):
        workers = self.grid.writers
        return (task.warp in workers.warps and any(
            self.selector_worker(task.tile, word)
            for word in workers.assignments(task.worker, self.metadata_words)))

    def describe(self):
        return {
            "mode": self.mode.value, "slots": self.slots, "slot_bytes": self.stride,
            "local_bytes": self.local_bytes, "metadata_words": self.metadata_words,
            "left": self.left.describe(), "right": self.right.describe(),
        }


@dataclass(frozen=True, slots=True)
class Cost:
    """Logical bytes and issued work, before broadcast, sector merging and caches."""

    reads_a: int
    reads_b: int
    selectors: int
    bias: int
    stores: int
    local_reads: int
    local_writes: int
    barriers: int
    reductions: int
    scalar_reads: int
    resident: int
    waves: int
    work: int
    estimate: int

    @property
    def global_bytes(self):
        return self.reads_a+self.reads_b+self.selectors+self.bias+self.stores

    @property
    def local_bytes(self):
        return self.local_reads+self.local_writes

    @classmethod
    def compute(cls, s: Storage):
        g = s.grid
        p = g.product
        resident = min(8//g.warps, LOCAL_LIMIT//s.local_bytes)
        if not resident:
            raise CapacityError("sparse staging exceeds local memory")
        copies_a = g.columns.count*(1 if s.left.staged else g.rectangle.columns)
        copies_b = g.rows.count*(1 if s.right.staged else g.rectangle.rows)
        a = p.batches*p.m*p.geometry.width*copies_a*p.kind.input.bytes
        b = p.batches*p.n*p.k*copies_b*p.kind.input.bytes
        masks = p.batches*p.m*p.geometry.groups*g.columns.count
        output = p.operation.type.nbytes
        bias = output if p.bias is not None else 0
        reads = (a//(4 if s.left.word_access else p.kind.input.bytes)
                 + b//(4 if s.right.word_access else p.kind.input.bytes) + masks + bias//4)
        written = g.tiles*g.depth.count*(4*s.metadata_words+s.left.bytes+s.right.bytes)
        consumed = g.matrix_ops*(32 + 128*s.left.staged + 256*s.right.staged)
        barriers = g.tiles*(g.depth.count+1 if s.slots == 2 else 2*g.depth.count)
        reductions = g.matrix_ops*16*8
        work = (2*g.issued_macs + reads + 6*masks + (written+consumed)//4
                + barriers*g.block_size + output//4)
        waves = ceil_div(g.tiles, min(g.blocks, resident*COMPUTE_CORES))
        # Rank only. A staged word has copy and consumption costs in
        # addition to its external load. Penalize underfilled CTA waves.
        memory = 4*reads + ceil_div(written+consumed, 8)
        issue = reductions + barriers*g.block_size
        estimate = ceil_div((memory+issue)*waves, g.tiles)
        return cls(a, b, masks, bias, output, consumed, written, barriers, reductions,
                   reads, resident, waves, work, estimate)

    def describe(self):
        return {**asdict(self), "global_bytes": self.global_bytes, "local_bytes": self.local_bytes}


@dataclass(frozen=True, slots=True)
class Program:
    storage: Storage
    cost: Cost = field(init=False)

    def __post_init__(self):
        if type(self.storage) is not Storage:
            raise InvalidIR("a sparse program requires a storage assignment")
        g = self.grid
        if g.items > MAX_THREAD_ITEMS:
            raise CapacityError("sparse completion count exceeds the item limit")
        if g.issued_macs < g.product.products:
            raise InvalidIR("sparse geometry issues too few products")
        for index in (0, g.product.batches-1):
            for row in (0, g.product.m-1):
                for col in (0, g.product.n-1):
                    g.owner(g.product.output(index, row, col))
        object.__setattr__(self, "cost", Cost.compute(self.storage))

    @property
    def grid(self):
        return self.storage.grid

    @property
    def problem(self):
        return self.grid.product

    @property
    def instruction(self):
        return self.problem.instruction

    @property
    def priority(self):
        return (self.cost.estimate, self.cost.work, self.storage.local_bytes,
                self.grid.rectangle.rows, self.storage.mode.value)

    def text(self):
        p, g, s = self.problem, self.grid, self.storage
        lines = [
            f"sparse @{p.operation.name} shape={p.m}x{p.n}x{p.k} dtype={p.kind.value}",
            f"  grid blocks={g.blocks} threads={g.block_size} tiles={g.tiles} depth={g.depth.count}",
            f"  local bytes={s.local_bytes} slots={s.slots} stride={s.stride}",
            f"  selectors.2of4 words={s.metadata_words} writers={g.writers.first}:{g.writers.end}",
        ]
        for panel in s.panels:
            memory = "local" if panel.staged else "direct"
            read = "word" if panel.word_access else "pack"
            lines.append(f"  read.{panel.name}.{read} {memory} words={panel.size}")
        if s.slots == 2:
            lines.append("  sync.initial")
            lines.append("  copy.next")
        else:
            lines.append("  sync.ready")
        lines += [
            f"  tcu_ld.sp format={p.kind.code} bytes=32",
            f"  wmma_sp 0x{self.instruction.word:08x} depth={p.kind.depth}",
        ]
        for op in micro_ops():
            a, b, c = op.registers
            lines.append(f"    fedp {op.m},{op.n},{op.k} bank={op.bank} f{a},f{b} -> f{c}")
        lines += [
            "  sync.release",
            f"  store transpose={p.transpose_out} bias={p.bias is not None} activation={p.activation}",
        ]
        return "\n".join(lines)

    def describe(self):
        return {
            "product": self.problem.describe(), "grid": self.grid.describe(),
            "storage": self.storage.describe(), "cost": self.cost.describe(),
            "instruction": self.instruction.describe(),
            "fpr_by_word": {r.value: [physical(r, i) for i in words(r)] for r in Role},
        }


def search(problem: Problem, block: int, policy: WarpPolicy = WarpPolicy(), *,
           max_blocks=32, max_work=100_000_000):
    """Enumerate admitted warp rectangles and shared-memory alternatives."""
    if type(problem) is not Problem or type(policy) is not WarpPolicy:
        raise InvalidIR("expected a sparse contraction and warp policy")
    if max_work < 1:
        raise CapacityError("sparse matrix has no remaining work budget")
    integer(max_work, "sparse work limit", 1, (1 << 63)-1)
    programs = []
    for rectangle in policy.rectangles(block):
        grid = Grid(problem, rectangle, policy.traversal, max_blocks, policy.producers)
        for mode in policy.modes():
            storage = Storage(grid, mode, policy.slots)
            if storage.local_bytes > policy.shared_limit or grid.items > MAX_THREAD_ITEMS:
                continue
            program = Program(storage)
            if program.cost.resident >= policy.min_resident and program.cost.work <= max_work:
                programs.append(program)
    if not programs:
        raise CapacityError("no sparse schedule meets work, item, residency and storage limits")
    return tuple(sorted(programs, key=lambda candidate: candidate.priority))


def lower(problem: Problem, block: int, policy: WarpPolicy = WarpPolicy(), **limits):
    return search(problem, block, policy, **limits)[0]
