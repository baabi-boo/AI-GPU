# SPDX-License-Identifier: Apache-2.0
"""Packet-based recursive doubling on one warp per row."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from ..fold.grid import LANES, MAX_BLOCKS, MAX_ITEMS, RowPackets, Task, block_size
from ..ir import InvalidIR
from ..ir.types import MAX_DIM, integer
from ..passes import CapacityError
from .problem import Problem, SUPPORTED, Sample


DISTANCES = (1, 2, 4)
MAX_WORK = (1 << 63)-1


def packet_size(size):
    if integer(size, "scan packet width", 1, 8) not in (1, 2, 4, 8):
        raise InvalidIR("scan packet width must be a power of two")
    return size


@dataclass(frozen=True, slots=True)
class Policy:
    """Enable cooperative prefix scheduling and choose the lane-local serial span."""

    chunk: int = 1
    wide: bool = False
    min_width: int = 1

    def __post_init__(self):
        packet_size(self.chunk)
        if type(self.wide) is not bool:
            raise InvalidIR("scan precision choice must be boolean")
        integer(self.min_width, "minimum cooperative scan length", 1, MAX_DIM)

    @classmethod
    def parse(cls, data):
        if type(data) is not dict or set(data) != {f.name for f in fields(cls)}:
            raise InvalidIR("invalid cumulative or segmented scan policy")
        return cls(**data)

    def applies(self, node):
        return node.kind in SUPPORTED and node.type.shape[node.options["axis"]] >= self.min_width


@dataclass(frozen=True, slots=True)
class Route:
    sample: Sample
    wave: int
    inner: int
    visit: int
    task: Task

    def describe(self):
        return {**asdict(self), "task": self.task.describe()}


@dataclass(frozen=True, slots=True)
class Grid(RowPackets):
    """Whole-warp rows, wave-major packets. Every lane participates through the last wave."""

    problem: Problem
    block_size: int
    max_blocks: int
    chunk: int

    warps = 1

    def __post_init__(self):
        if type(self.problem) is not Problem:
            raise InvalidIR("expected a scan problem")
        block_size(self.block_size)
        integer(self.max_blocks, "scan block limit", 1, MAX_BLOCKS)
        packet_size(self.chunk)
        if self.items > MAX_ITEMS:
            raise CapacityError("cooperative scan exceeds the worker item limit")

    def live(self, wave):
        """Number of samples in the wave before padding."""
        integer(wave, "scan wave", 0, self.waves-1)
        return min(self.stride, self.problem.width-wave*self.stride)

    def producer(self, wave):
        return (self.live(wave)-1)//self.chunk

    def route(self, index):
        """Invert a read or write into its physical worker and visit."""
        x = self.problem.sample(index)
        wave, shift = divmod(x.step, self.stride)
        lane, inner = divmod(shift, self.chunk)
        visit = wave*self.chunk+inner
        owner = self.task(x.row*LANES+lane)
        if owner.row != x.row or owner.position(visit) != x.step:
            raise InvalidIR("inconsistent scan worker assignment")
        return Route(x, wave, inner, visit, owner)

    def samples(self, item):
        task = self.task(item)
        for step in task.positions():
            yield self.problem.sample(self.problem.logical(task.row, step))

    def describe(self):
        return {
            "blocks": self.blocks, "threads_per_block": self.block_size,
            "rows_per_tile": self.teams, "tiles": self.tiles, "items": self.items,
            "wave_samples": self.stride, "waves": self.waves, "chunk": self.chunk,
            "scan_distances": DISTANCES, "last_wave_samples": self.live(self.waves-1),
            "last_producer": self.producer(self.waves-1),
        }


@dataclass(frozen=True, slots=True)
class Cost:
    """Static count of lane work and register exchange words, including padding."""

    live: int
    padded: int
    source_bytes: int
    head_bytes: int
    seed_bytes: int
    output_bytes: int
    shifts: int
    broadcasts: int
    serial_steps: int
    work: int

    @property
    def operand_bytes(self):
        return self.source_bytes+self.head_bytes+self.seed_bytes+self.output_bytes

    @property
    def utilization(self):
        return self.live/(self.live+self.padded)

    def describe(self):
        return {**asdict(self), "operand_bytes": self.operand_bytes, "utilization": self.utilization}


@dataclass(frozen=True, slots=True, init=False)
class Program:
    problem: Problem
    grid: Grid
    policy: Policy
    precision: str
    cost: Cost

    def __init__(self, problem: Problem, block: int, policy=Policy(), *,
                 max_blocks=MAX_BLOCKS, max_work=MAX_WORK):
        integer(max_work, "scan work budget", 0, MAX_WORK)
        if type(problem) is not Problem or type(policy) is not Policy:
            raise InvalidIR("expected a checked scan and arithmetic policy")
        if not policy.applies(problem.operation):
            raise InvalidIR("scan is shorter than the configured minimum")
        grid = Grid(problem, block, max_blocks, policy.chunk)
        precision = "i64"
        if problem.source.dtype.floating:
            precision = "fp64" if policy.wide else "fp32"
        object.__setattr__(self, "problem", problem)
        object.__setattr__(self, "grid", grid)
        object.__setattr__(self, "policy", policy)
        object.__setattr__(self, "precision", precision)
        cost = self._estimate()
        if cost.work > max_work:
            raise CapacityError(f"{problem.operation.name}: cooperative scan exceeds remaining work budget")
        object.__setattr__(self, "cost", cost)

    @property
    def words(self):
        return 1 if self.precision == "fp32" else 2

    @property
    def up_sites(self):
        # Inclusive packet prefixes by recursive doubling, then
        # one shift to present each predecessor to the next lane.
        return (len(DISTANCES)+1)*(self.words+int(self.problem.segmented))

    @property
    def index_sites(self):
        return self.words

    def _estimate(self):
        p, grid = self.problem, self.grid
        live = p.source.numel
        rounds = grid.items*grid.waves
        cells = rounds*grid.chunk
        heads = live if p.segmented else 0
        # A seed is replicated across every lane of its warp.
        seeds = p.rows*LANES if p.seeded else 0
        shifts = rounds*self.up_sites
        broadcasts = rounds*self.index_sites
        # Count the speculative and corrected lane traversals plus
        # the three joins and the merge with the preceding carry.
        serial = grid.waves*(2*grid.chunk+len(DISTANCES)+2)
        adds = 2*cells+rounds*(1+len(DISTANCES))
        tests = 3*cells+2*rounds*(1+len(DISTANCES)) if p.segmented else 0
        work = 2*live+heads+seeds+shifts+broadcasts+adds+tests
        return Cost(live, cells-live, p.source.nbytes, heads, seeds*4, p.output.nbytes,
                    shifts, broadcasts, serial, work)

    def describe(self):
        return {
            "problem": self.problem.describe(), "grid": self.grid.describe(),
            "precision": self.precision, "policy": asdict(self.policy),
            "shift_up_sites": self.up_sites, "index_sites": self.index_sites,
            "cost": self.cost.describe(),
        }
