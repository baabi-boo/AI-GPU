# SPDX-License-Identifier: Apache-2.0
"""Lower independent reductions into row teams and linked butterfly phases."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from ..ir import InvalidIR
from ..ir.types import integer
from ..passes import CapacityError
from .grid import Grid, LANES, MAX_ITEMS, WARPS, block_size, packet_size, warp_count, _ceil
from .problem import EXTREMA, LOGICAL, Problem, SELECTION, SUPPORTED


MAX_LOCAL = 16 << 10
MAX_WORK = (1 << 63)-1


@dataclass(frozen=True, slots=True)
class Policy:
    """Opt into a specific arithmetic order on eligible scheduled TensorIR operators."""

    warps: int | None = None
    chunk: int = 1
    wide: bool = False
    min_width: int = 1
    local_bytes: int = MAX_LOCAL

    def __post_init__(self):
        if self.warps is not None:
            warp_count(self.warps)
        packet_size(self.chunk)
        if type(self.wide) is not bool:
            raise InvalidIR("fold FP64 conversion must be explicitly selected")
        integer(self.min_width, "minimum reduction extent", 1, (1 << 31)-1)
        integer(self.local_bytes, "fold local memory budget", 0, MAX_LOCAL)

    @classmethod
    def parse(cls, data):
        if type(data) is not dict or set(data) != {f.name for f in fields(cls)}:
            raise InvalidIR("invalid cooperative reduction policy")
        return cls(**data)

    def choices(self, block):
        warps = block_size(block)//LANES
        legal = tuple(v for v in (1, 2, 4, 8) if warps % v == 0)
        if self.warps is None:
            return legal
        if self.warps not in legal:
            raise InvalidIR("requested reduction warps must divide the block")
        return (self.warps,)

    def applies(self, node, source):
        return node.kind in SUPPORTED and Problem(node, source).width >= self.min_width


@dataclass(frozen=True, slots=True)
class Exchange:
    """One scalar plus an optional logical index. One local slot per participating warp."""

    value_bytes: int
    index_bytes: int
    slots: int

    @classmethod
    def of(cls, grid, wide):
        p = grid.problem
        size = 8 if p.checked_store or (p.floating_sum and wide) else 4
        count = grid.block_size//LANES if grid.warps > 1 else 0
        return cls(size, 4 if p.kind in SELECTION else 0, count)

    @property
    def bytes_per_slot(self):
        return self.value_bytes+self.index_bytes

    @property
    def words(self):
        return self.bytes_per_slot//4

    @property
    def local_bytes(self):
        return self.slots*self.bytes_per_slot

    @property
    def index_offset(self):
        return self.slots*self.value_bytes

    def offset(self, slot, *, index=False):
        integer(slot, "partial result slot", 0, self.slots-1)
        if type(index) is not bool or index and not self.index_bytes:
            raise InvalidIR("expected a stored partial result field")
        if index:
            return self.index_offset+slot*self.index_bytes
        return slot*self.value_bytes

    def describe(self):
        return {**asdict(self), "words_per_exchange": self.words, "local_bytes": self.local_bytes}


@dataclass(frozen=True, slots=True)
class Cost:
    """Static scalar operations and algorithmic bytes. Counts include idle reduction participants."""

    reads: int
    writes: int
    global_bytes: int
    local_bytes: int
    lane_shuffles: int
    barriers: int
    iterations: int
    rounds: int
    work: int
    serial_depth: int

    @classmethod
    def of(cls, grid, exchange):
        p = grid.problem
        rereads = p.rows if p.kind in EXTREMA else 0
        reads = p.source.numel*p.passes+rereads
        writes = p.output.numel
        traffic = reads*p.source.dtype.bytes + writes*p.output.dtype.bytes
        # Each active warp posts one partial per pass. Every lane reads
        # one partial, replicated to keep all warp participants in lockstep.
        slots = grid.tiles*exchange.slots*p.passes
        local = slots*(1+LANES)*exchange.bytes_per_slot
        barriers = grid.tiles*2*p.passes if exchange.slots else 0
        levels = (3+len(grid.distances))*p.passes
        lane_shuffles = grid.items*levels*exchange.words
        packets = grid.waves*grid.items*p.passes
        rounds = _ceil(grid.tiles, grid.blocks)*_ceil(grid.blocks, 4*(WARPS//(grid.block_size//LANES)))
        # Price a candidate comparison and index selection more heavily
        # than a plain sum. All dimensions are integer structural counts.
        weight = 4 if p.kind in SELECTION else 1
        per_sample = weight + (2 if p.kind == "topk_indices" else 0)
        transforms = 2*p.source.numel if p.kind == "variance" else 0
        edges = grid.items*levels
        work = (reads + writes + p.source.numel*p.passes*per_sample + transforms + packets
                + lane_shuffles + edges*weight + barriers*grid.block_size + local//4)
        inner = grid.visits(0)*p.passes*(per_sample+1)
        if p.kind == "variance":
            inner += 2*grid.visits(0)
        phase = inner + levels*(weight+exchange.words)
        if exchange.slots:
            phase += p.passes*(2+2*exchange.words)
        return cls(reads, writes, traffic, local, lane_shuffles, barriers, packets, rounds, work, phase*rounds)

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Candidate:
    grid: Grid
    exchange: Exchange
    cost: Cost
    rejected: tuple[str, ...]

    @classmethod
    def plan(cls, grid: Grid, policy: Policy, budget):
        storage = Exchange.of(grid, policy.wide)
        cost = Cost.of(grid, storage)
        issues = []
        if storage.local_bytes > policy.local_bytes:
            issues.append(f"needs {storage.local_bytes} local bytes")
        if cost.work > budget:
            issues.append(f"needs {cost.work} work units")
        if grid.items > MAX_ITEMS:
            issues.append(f"needs {grid.items} completion items")
        return cls(grid, storage, cost, tuple(issues))

    @property
    def order(self):
        return self.cost.serial_depth, self.cost.work, self.grid.warps

    def describe(self):
        return {
            "grid": self.grid.describe(), "exchange": self.exchange.describe(),
            "cost": self.cost.describe(), "rejected": self.rejected,
        }


@dataclass(frozen=True, slots=True, init=False)
class Program:
    """One selected schedule and its admissibility proof against the supplied budget."""

    policy: Policy
    candidates: tuple[Candidate, ...]
    selected: int

    def __init__(self, problem: Problem, block: int, policy=Policy(), *, max_blocks=32, max_work=MAX_WORK):
        if type(problem) is not Problem or type(policy) is not Policy:
            raise InvalidIR("expected a checked reduction problem and policy")
        integer(max_work, "remaining reduction work", 0, MAX_WORK)
        if problem.width < policy.min_width:
            raise InvalidIR("reduction width below requested threshold")
        pool = []
        for warps in policy.choices(block):
            grid = Grid(problem, block, max_blocks, warps, policy.chunk)
            pool.append(Candidate.plan(grid, policy, max_work))
        legal = [i for i, choice in enumerate(pool) if not choice.rejected]
        if not legal:
            details = ", ".join(f"{item.grid.warps} warps ({', '.join(item.rejected)})" for item in pool)
            raise CapacityError(f"{problem.operation.name}: no cooperative reduction fits, {details}")
        selected = min(legal, key=lambda i: pool[i].order)
        object.__setattr__(self, "policy", policy)
        object.__setattr__(self, "candidates", tuple(pool))
        object.__setattr__(self, "selected", selected)

    @property
    def best(self):
        return self.candidates[self.selected]

    @property
    def grid(self):
        return self.best.grid

    @property
    def problem(self):
        return self.grid.problem

    @property
    def exchange(self):
        return self.best.exchange

    @property
    def cost(self):
        return self.best.cost

    @property
    def replay_work(self):
        """Bound the packet evaluator including its rectangular tail padding."""
        samples = self.grid.workers*self.grid.visits(0)*self.problem.rows
        padding = samples - self.problem.source.numel
        # Charge a full candidate load and comparison even for masked
        # cells of a sparse final packet. Top-k replays every pass.
        per_cell = 2
        if self.problem.kind in SELECTION:
            per_cell = 7 if self.problem.kind == "topk_indices" else 5
        total = per_cell*self.problem.passes
        if self.problem.kind == "variance":
            total += 2
        return self.cost.work + padding*total

    @property
    def wide(self):
        return self.policy.wide and self.problem.floating_sum

    @property
    def precision(self):
        if self.problem.checked_store:
            return "i64"
        if self.problem.kind in LOGICAL:
            return "u32"
        if self.problem.source.dtype.integral:
            return "i32"
        return "fp64" if self.wide else "fp32"

    @property
    def fence_sites(self):
        """Two static barriers per exchange. Top-k reuses the sites inside a rank loop."""
        if not self.exchange.slots:
            return 0
        return 4 if self.problem.kind == "variance" else 2

    @property
    def butterfly_sites(self):
        passes = 2 if self.problem.kind == "variance" else 1
        return passes * (3+len(self.grid.distances))*self.exchange.words

    def describe(self):
        return {
            "problem": self.problem.describe(), "precision": self.precision,
            "selected": self.selected, "policy": asdict(self.policy),
            "candidates": [item.describe() for item in self.candidates],
            "fence_sites": self.fence_sites, "shuffle_sites": self.butterfly_sites,
            "replay_work": self.replay_work,
        }
