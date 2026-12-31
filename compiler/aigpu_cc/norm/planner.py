# SPDX-License-Identifier: Apache-2.0
"""Normalization resource planner with explicit typed-row and packed-byte costs."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from ..ir import InvalidIR
from ..ir.types import integer
from ..passes import CapacityError
from ..tile.block import LANES, ceil_div
from .schedule import Cache, Event, Grid, Phase, Storage, events as tile_events
from .signature import Algorithm, Output, Problem, check_segments


@dataclass(frozen=True, slots=True)
class Policy:
    algorithm: Algorithm = Algorithm.ORDERED
    warps: int = 1
    cache: Cache | None = None
    shared_limit: int = 16384
    min_resident: int = 1
    residual: bool = True
    quantization: bool = True

    def __post_init__(self):
        object.__setattr__(self, "algorithm", Algorithm.parse(self.algorithm))
        check_segments(self.warps)
        if self.cache is not None:
            try:
                object.__setattr__(self, "cache", Cache(self.cache))
            except (TypeError, ValueError) as exc:
                raise InvalidIR("unknown normalization cache placement") from exc
        integer(self.shared_limit, "normalization scratch limit", 0, 16384)
        integer(self.min_resident, "normalization minimum CTAs per core", 1, 8)
        if type(self.residual) is not bool or type(self.quantization) is not bool:
            raise InvalidIR("normalization fusion controls must be boolean")

    def teams(self, block: int):
        integer(block, "normalization CTA size", LANES, 8*LANES)
        count, excess = divmod(block, self.warps*LANES)
        if excess:
            raise InvalidIR("normalization team width must divide the CTA")
        return count

    @classmethod
    def parse(cls, record):
        if type(record) is not dict or set(record) != {field.name for field in fields(cls)}:
            raise InvalidIR("invalid normalization policy")
        return cls(**record)

    @classmethod
    def declared(cls, problem: Problem):
        return cls(problem.algorithm, problem.warps)


def _packed_reads(p: Problem):
    """Logical source reads by independent byte stores and dynamic maxima.

    FP6 may need overlapping pairs of source elements. Every group is
    byte-aligned. Only the last byte of a short group lacks a right
    neighbor, so the count is independent of how groups map to warps.
    """
    if p.blocks is None:
        return 0
    spec = p.blocks
    samples = spec.length if spec.format.bits == 8 else 2*spec.width-bool(spec.padding)
    return spec.lines*samples+p.source.numel*(p.output is Output.DYNAMIC)


@dataclass(frozen=True, slots=True)
class Traffic:
    source: int
    parameters: int
    quantizers: int
    result: int
    local_reads: int
    local_writes: int
    normalizations: int
    packed_samples: int

    @classmethod
    def count(cls, storage: Storage):
        g = storage.grid
        p = g.problem
        cache = storage.cache
        count = p.source.numel
        samples = _packed_reads(p)
        affine = count if not p.output.packed or cache.after else samples
        stats = count*(1+p.center)
        source = count if cache.before else stats+affine
        source *= p.source.dtype.bytes*p.first_parameter
        parameters = sum(t.dtype.bytes for t in p.parameters)*affine
        if p.output is Output.INTEGER:
            quantizers = count*sum(t.dtype.bytes for t in p.quantizers)
        elif p.output is Output.FIXED:
            quantizers = p.blocks.scales.numel*LANES
        else:
            quantizers = 0
        local_reads = 4*((stats+affine)*cache.before+samples*cache.after)
        local_writes = 4*count*(int(cache.before)+int(cache.after))
        if p.warps > 1:
            # Even inactive teams enter the CTA exchange in the final tile.
            published = g.tiles*(g.block//LANES)*(1+p.center)
            local_reads += published*8*LANES
            local_writes += published*8
        return cls(source, parameters, quantizers, p.operation.type.nbytes,
                   local_reads, local_writes, affine, samples)

    @property
    def global_bytes(self):
        return self.source+self.parameters+self.quantizers+self.result

    @property
    def local_bytes(self):
        return self.local_reads+self.local_writes

    def describe(self):
        return {**asdict(self), "global_bytes": self.global_bytes, "local_bytes": self.local_bytes}


@dataclass(frozen=True, slots=True)
class Cost:
    traffic: Traffic
    work: int
    lane_shuffles: int
    barriers: int
    resident: int
    wasted_workers: int
    estimate: int

    @classmethod
    def count(cls, storage: Storage, events: tuple[Event, ...]):
        g = storage.grid
        p = g.problem
        traffic = Traffic.count(storage)
        wide = p.algorithm is Algorithm.WIDE
        exchanges = sum(len(event.shuffles) for event in events if event.phase in (Phase.MEAN, Phase.SQUARES))
        shuffles = exchanges*g.items*(2 if wide else 1)
        groups = p.rows*g.groups
        if p.output is Output.DYNAMIC:
            shuffles += groups*LANES*3
        barriers = sum(event.phase is Phase.SYNC for event in events)*g.tiles
        resident = 8*LANES//g.block
        if storage.local_bytes:
            resident = min(resident, 16384//storage.local_bytes)
        waste = g.items-p.rows*min(g.workers, p.width)
        stats = p.source.numel*(2+2*p.center)
        affine = traffic.normalizations*(1+p.center+p.affine)
        codec = traffic.packed_samples*12
        if p.output is Output.DYNAMIC:
            codec += groups*8*LANES
        elif p.output is Output.INTEGER:
            codec += p.source.numel*5
        work = (stats+affine+p.rows*4)*(2 if wide else 1)+codec+shuffles
        work += ceil_div(traffic.global_bytes+traffic.local_bytes, 4)
        # Relative static pruning heuristic. Ordered accumulation is
        # serial per row, and must not receive a lane-parallel discount.
        serial = stats*(g.workers-1) if p.algorithm is Algorithm.ORDERED else 0
        memory = traffic.global_bytes*2+ceil_div(traffic.local_bytes, 4)
        arrival = barriers*g.block*4
        estimate = work+serial+memory+arrival+waste
        return cls(traffic, work, shuffles, barriers, resident, waste, estimate)

    def describe(self):
        return {**asdict(self), "traffic": self.traffic.describe()}


@dataclass(frozen=True, slots=True)
class Candidate:
    storage: Storage
    cost: Cost
    events: tuple[Event, ...]

    @classmethod
    def make(cls, storage):
        events = tuple(tile_events(storage))
        return cls(storage, Cost.count(storage, events), events)

    @property
    def priority(self):
        return (self.cost.estimate, -self.cost.resident, self.storage.local_bytes, self.storage.cache.value)

    def verify(self):
        if type(self.storage) is not Storage or self != Candidate.make(self.storage):
            raise InvalidIR("normalization schedule or traffic changed")

    def describe(self):
        return {
            "storage": self.storage.describe(),
            "cost": self.cost.describe(),
            "events": [event.describe() for event in self.events],
        }


@dataclass(frozen=True, slots=True)
class Rejection:
    cache: Cache
    reason: str


@dataclass(frozen=True, slots=True)
class Search:
    grid: Grid
    candidates: tuple[Candidate, ...]
    rejected: tuple[Rejection, ...]

    @property
    def best(self):
        if not self.candidates:
            reasons = ", ".join(r.cache.value+": "+r.reason for r in self.rejected)
            raise CapacityError(f"no feasible normalization placement ({reasons})")
        return self.candidates[0]

    def describe(self):
        return {
            "grid": self.grid.describe(),
            "admitted": [candidate.describe() for candidate in self.candidates],
            "rejected": [asdict(r) for r in self.rejected],
        }


def search(problem: Problem, block: int, policy: Policy | None = None, *,
           max_blocks: int = 32, max_work: int = 100_000_000):
    grid = Grid(problem, block, max_blocks)
    integer(max_work, "normalization work budget", 0, (1 << 63)-1)
    if policy is None:
        policy = Policy.declared(problem)
    if type(policy) is not Policy:
        raise InvalidIR("expected a normalization policy")
    if policy.algorithm != problem.algorithm or policy.warps != problem.warps:
        raise InvalidIR("normalization policy would change the declared reduction order")
    admitted = []
    rejected = []
    for cache in Cache if policy.cache is None else (policy.cache,):
        if cache.after and not problem.output.packed:
            rejected.append(Rejection(cache, "requires a packed epilogue"))
            continue
        storage = Storage(grid, cache)
        if storage.local_bytes > policy.shared_limit:
            rejected.append(Rejection(cache, "scratch limit"))
            continue
        candidate = Candidate.make(storage)
        if candidate.cost.resident < policy.min_resident:
            rejected.append(Rejection(cache, "CTA residency"))
            continue
        if candidate.cost.work > max_work:
            rejected.append(Rejection(cache, "work budget"))
            continue
        admitted.append(candidate)
    admitted.sort(key=lambda candidate: candidate.priority)
    return Search(grid, tuple(admitted), tuple(rejected))


@dataclass(frozen=True, slots=True)
class Program:
    candidate: Candidate

    def __post_init__(self):
        if type(self.candidate) is not Candidate:
            raise InvalidIR("expected a normalization schedule")
        self.candidate.verify()
        if not self.candidate.cost.resident:
            raise InvalidIR("normalization schedule exceeds hardware resources")

    @property
    def storage(self):
        return self.candidate.storage

    @property
    def grid(self):
        return self.storage.grid

    @property
    def problem(self):
        return self.grid.problem

    @property
    def cost(self):
        return self.candidate.cost

    def describe(self):
        return {
            "problem": self.problem.describe(),
            "grid": self.grid.describe(),
            **self.candidate.describe(),
        }


def lower(problem: Problem, block: int, policy: Policy | None = None, *,
          max_blocks: int = 32, max_work: int = 100_000_000):
    return Program(search(problem, block, policy, max_blocks=max_blocks, max_work=max_work).best)
