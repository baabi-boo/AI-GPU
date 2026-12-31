# SPDX-License-Identifier: Apache-2.0
"""Static search and bounded resource admission for the online attention backend."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, fields
from itertools import product

from ..ir import InvalidIR
from ..ir.types import integer
from ..passes import CapacityError
from ..tile.block import LANES, WARPS, Traversal, ceil_div
from ..tile.planner import COMPUTE_CORES, MAX_THREAD_ITEMS
from ..tile.shared import LOCAL_LIMIT
from .grid import Grid, KEY_COUNTS, MAX_QUERY_WIDTH, MAX_VALUE_REGISTERS, Shape
from .pipeline import Pipeline
from .problem import Problem
from .storage import MAX_SLOTS, Storage


@dataclass(frozen=True, slots=True)
class Policy:
    keys: int | None = None
    registers: int | None = None
    heads: int | None = None
    slots: int = 1
    producers: int = 0
    traversal: Traversal = Traversal()
    shared_limit: int = LOCAL_LIMIT
    min_resident: int = 1
    fusion: bool = True

    def __post_init__(self):
        if self.keys is not None:
            if integer(self.keys, "streamed key count", 1, 32) not in KEY_COUNTS:
                raise InvalidIR("attention key tile must be a power of two")
        if self.heads is not None:
            integer(self.heads, "parallel attention heads", 1, WARPS)
        if self.registers is not None:
            integer(self.registers, "value channels per lane", 1, MAX_VALUE_REGISTERS)
        integer(self.slots, "KV ring slots", 1, MAX_SLOTS)
        integer(self.producers, "KV producers", 0, WARPS-1)
        integer(self.shared_limit, "attention local memory budget", 0, LOCAL_LIMIT)
        integer(self.min_resident, "minimum resident attention blocks", 1, WARPS)
        if type(self.traversal) is not Traversal or type(self.fusion) is not bool:
            raise InvalidIR("expected a checked attention traversal and boolean fusion switch")

    @classmethod
    def parse(cls, record):
        if type(record) is not dict or set(record) != {f.name for f in fields(cls)}:
            raise InvalidIR("invalid attention policy")
        data = dict(record)
        traversal = data["traversal"]
        if type(traversal) is not dict or set(traversal) != {f.name for f in fields(Traversal)}:
            raise InvalidIR("invalid attention traversal")
        data["traversal"] = Traversal(**traversal)
        return cls(**data)

    def consumers(self, block: int):
        if integer(block, "attention CTA size", LANES, LANES*WARPS) % LANES:
            raise InvalidIR("online attention requires a whole number of warps")
        count = block//LANES-self.producers
        if count < 1 or self.heads and count%self.heads:
            raise InvalidIR("query heads must divide a positive number of consumer warps")
        return count

    def shapes(self, p: Problem, block: int):
        """Enumerate legal warp rectangles and non-redundant unconstrained tiles."""
        n = self.consumers(block)
        span = range(1, min(n, p.group)+1)
        heads = (self.heads,) if self.heads else tuple(h for h in span if n%h == 0)
        # A short key stream can still need a wider padded tile to keep
        # every explicitly reserved copy warp busy.
        useful = max(p.keys, ceil_div(self.producers, 2))
        keys = (self.keys,) if self.keys else tuple(k for k in KEY_COUNTS if k//2 < useful)
        registers = ((self.registers,) if self.registers else
                     range(1, min(MAX_VALUE_REGISTERS, ceil_div(p.channels, LANES))+1))
        for h, count, regs in product(heads, keys, registers):
            yield Shape(h, n//h, count, regs, self.producers)


@dataclass(frozen=True, slots=True)
class Traffic:
    """Logical per-operand traffic, with broadcasts coalesced within one warp.

    A mask is read once per row and key as a warp-uniform address.
    Local memory byte counts include explicit zero-filled cells. Global
    read counts omit padding. Inactive reader warps still fence.
    """

    query_bytes: int
    key_bytes: int
    value_bytes: int
    mask_bytes: int
    output_bytes: int
    local_write_bytes: int
    local_read_bytes: int
    zero_fills: int

    @classmethod
    def estimate(cls, storage: Storage):
        g = storage.grid
        p = g.problem
        size = p.dtype.bytes
        queries = g.active_rows*p.width
        keys = g.tiles*p.keys*p.width
        values = g.batches*g.heads.count*g.rows.count*p.keys*p.channels
        mask = g.dot_count*p.mask.dtype.bytes if p.mask else 0
        stores = g.steps*storage.words
        loads = g.dot_count*(g.padded_width+g.shape.channels)
        return cls(queries*size, keys*size, values*size, mask, p.operation.type.nbytes,
                   stores*4, loads*4, stores-keys-values)

    @property
    def reads(self):
        return self.query_bytes+self.key_bytes+self.value_bytes+self.mask_bytes

    @property
    def global_bytes(self):
        return self.reads+self.output_bytes

    @property
    def local_bytes(self):
        return self.local_write_bytes+self.local_read_bytes

    def describe(self):
        return {**asdict(self), "global_bytes": self.global_bytes, "local_bytes": self.local_bytes}


@dataclass(frozen=True, slots=True)
class Cost:
    work: int
    dot_macs: int
    shuffles: int
    streamed_values: int
    fences: int
    waves: int
    longest_block: int
    score_steps: int
    copy_steps: int
    register_values: int
    traffic: Traffic

    @classmethod
    def estimate(cls, storage: Storage, pipeline: Pipeline):
        g = storage.grid
        s = g.shape
        t = Traffic.estimate(storage)
        macs = g.dot_count*g.padded_width
        shuffles = 3*g.dot_count
        values = g.dot_count*s.channels
        # Count padded dot arithmetic, lane-wide shuffle additions, mask
        # tests, online mass updates and one final division per value.
        work = (2*macs+shuffles*LANES+g.dot_count*LANES*16+3*values+
                g.steps*storage.words+g.active_rows*(g.padded_width+s.channels))
        parallel = min(g.blocks, COMPUTE_CORES*storage.occupancy)
        waves = ceil_div(g.tiles, parallel)
        longest = ceil_div(g.tiles, g.blocks)
        score_steps = g.problem.keys*(2*g.chunks + 3*2 + 16 + 3*s.registers)
        copy_steps = g.keys.count*storage.workers.critical_copy
        return cls(work, macs, shuffles, values, pipeline.fences*g.tiles, waves, longest,
                   score_steps, copy_steps, g.chunks+s.registers+2, t)

    def priority(self, storage):
        """A static ordering. No conversion from source operations to device cycles."""
        warps = storage.grid.shape.warps
        fences = self.fences//storage.grid.tiles
        score = (self.score_steps+self.copy_steps+4*fences)*self.waves
        # Prefer balanced use of register and shuffle work when the serial
        # estimate is tied, then smaller traffic and shared allocations.
        return (score, self.work, self.traffic.global_bytes, self.register_values,
                storage.local_bytes, warps)

    def describe(self):
        return {**asdict(self), "traffic": self.traffic.describe()}


@dataclass(frozen=True, slots=True)
class Candidate:
    storage: Storage
    pipeline: Pipeline
    cost: Cost

    @property
    def priority(self):
        return self.cost.priority(self.storage)

    def verify(self):
        if type(self.storage) is not Storage or type(self.pipeline) is not Pipeline:
            raise InvalidIR("malformed online attention candidate")
        self.storage.grid.verify()
        self.storage.verify()
        self.pipeline.verify()
        if self.pipeline != Pipeline(self.storage.grid.keys.count, self.storage.slots):
            raise InvalidIR("attention stream length or buffering mismatch")
        if self.cost != Cost.estimate(self.storage, self.pipeline):
            raise InvalidIR("inconsistent online attention cost")

    def describe(self):
        return {
            "grid": self.storage.grid.describe(),
            "storage": self.storage.describe(),
            "pipeline": self.pipeline.describe(),
            "cost": self.cost.describe(),
            "priority": self.priority,
        }


@dataclass(frozen=True, slots=True)
class Search:
    candidates: tuple[Candidate, ...]
    rejected: tuple[tuple[str, int], ...]

    @property
    def best(self):
        if not self.candidates:
            detail = ", ".join(f"{reason} ({count})" for reason, count in self.rejected)
            raise CapacityError(f"no feasible online attention shape: {detail}")
        return self.candidates[0]

    def describe(self, limit=8):
        integer(limit, "attention candidate display limit", 0, 256)
        return {
            "admitted": len(self.candidates),
            "rejected": dict(self.rejected),
            "first": [c.describe() for c in self.candidates[:limit]],
        }


def search(problem: Problem, block: int, policy: Policy = Policy(), *,
           max_blocks: int = 32, max_work: int = 100_000_000):
    if type(problem) is not Problem or type(policy) is not Policy:
        raise InvalidIR("expected attention input types and policy")
    integer(max_blocks, "attention grid size", 1, 1024)
    integer(max_work, "attention work bound", 0, (1 << 63)-1)
    if problem.width > MAX_QUERY_WIDTH:
        raise InvalidIR(f"online attention supports up to {MAX_QUERY_WIDTH} query features")
    admitted = []
    rejected = Counter()
    for shape in policy.shapes(problem, block):
        try:
            grid = Grid(problem, shape, max_blocks, policy.traversal)
            if grid.items > MAX_THREAD_ITEMS:
                raise CapacityError("too many attention worker iterations")
            storage = Storage(grid, policy.slots)
            if storage.local_bytes > policy.shared_limit:
                raise CapacityError("attention scratch exceeds configured budget")
            if storage.occupancy < policy.min_resident:
                raise CapacityError("attention residency below configured minimum")
            pipeline = Pipeline(grid.keys.count, policy.slots)
            cost = Cost.estimate(storage, pipeline)
            if cost.work > max_work:
                raise CapacityError("attention work exceeds budget")
        except CapacityError as exc:
            rejected[str(exc)] += 1
        else:
            admitted.append(Candidate(storage, pipeline, cost))
    admitted.sort(key=lambda candidate: candidate.priority)
    return Search(tuple(admitted), tuple(sorted(rejected.items())))


@dataclass(frozen=True, slots=True)
class Program:
    candidate: Candidate
    admitted: int
    rejected: tuple[tuple[str, int], ...]

    def __post_init__(self):
        if type(self.candidate) is not Candidate:
            raise InvalidIR("expected a selected online attention candidate")
        self.candidate.verify()

    @property
    def storage(self):
        return self.candidate.storage

    @property
    def pipeline(self):
        return self.candidate.pipeline

    @property
    def cost(self):
        return self.candidate.cost

    @property
    def grid(self):
        return self.storage.grid

    @property
    def problem(self):
        return self.grid.problem

    def describe(self):
        return {
            "problem": self.problem.describe(),
            "admitted": self.admitted,
            "rejected": dict(self.rejected),
            **self.candidate.describe(),
        }


def lower(problem: Problem, block: int, policy: Policy = Policy(), *,
          max_blocks: int = 32, max_work: int = 100_000_000):
    selected = search(problem, block, policy, max_blocks=max_blocks, max_work=max_work)
    return Program(selected.best, len(selected.candidates), selected.rejected)
