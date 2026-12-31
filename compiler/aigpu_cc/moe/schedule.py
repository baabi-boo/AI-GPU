# SPDX-License-Identifier: Apache-2.0
"""Work distribution, local lifetime and cost for a routed expert tile."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from enum import Enum

from ..ir import InvalidIR
from ..ir.types import integer
from ..passes import CapacityError
from ..tile.block import LANES, ceil_div
from .signature import Problem, Router


@dataclass(frozen=True, slots=True)
class Policy:
    hidden_tile: int = 32
    columns: int = 2
    cache_tokens: bool | None = None
    shared_limit: int = 16384
    min_resident: int = 1
    fuse_router: bool = True
    fuse_residual: bool = True

    def __post_init__(self):
        integer(self.hidden_tile, "hidden tile width", 1, 4096)
        integer(self.columns, "columns per thread", 1, 8)
        if self.cache_tokens is not None and type(self.cache_tokens) is not bool:
            raise InvalidIR("expected boolean token caching or automatic selection")
        integer(self.shared_limit, "expert scratch limit", 0, 16384)
        integer(self.min_resident, "expert minimum CTAs per core", 1, 8)
        if type(self.fuse_router) is not bool or type(self.fuse_residual) is not bool:
            raise InvalidIR("expert fusion options must be boolean")

    @classmethod
    def parse(cls, record):
        if type(record) is not dict or set(record) != {field.name for field in fields(cls)}:
            raise InvalidIR("invalid expert policy")
        return cls(**record)


@dataclass(frozen=True, slots=True)
class Task:
    item: int
    token: int
    tile: int
    worker: int
    columns: tuple[int, ...]
    first_hidden: int | None
    first_token_component: int | None
    selects: bool

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Grid:
    problem: Problem
    block: int
    hidden_tile: int
    columns: int

    def __post_init__(self):
        if type(self.problem) is not Problem:
            raise InvalidIR("expected a typed expert problem")
        integer(self.block, "expert block size", LANES, 8*LANES)
        if self.block % LANES:
            raise InvalidIR("expert block requires whole warps")
        integer(self.hidden_tile, "hidden tile width", 1, min(4096, self.problem.hidden))
        integer(self.columns, "columns per thread", 1, 8)

    @property
    def output_tile(self):
        return self.columns*self.block

    @property
    def splits(self):
        return ceil_div(self.problem.outputs, self.output_tile)

    @property
    def tiles(self):
        return self.problem.tokens*self.splits

    @property
    def bands(self):
        return ceil_div(self.problem.hidden, self.hidden_tile)

    @property
    def items(self):
        return self.tiles*self.block

    @property
    def output_tail(self):
        return self.problem.outputs-self.output_tile*(self.splits-1)

    @property
    def hidden_tail(self):
        return self.problem.hidden-self.hidden_tile*(self.bands-1)

    def window(self, band):
        integer(band, "expert band", 0, self.bands-1)
        start = band*self.hidden_tile
        return range(start, min(start+self.hidden_tile, self.problem.hidden))

    def tile(self, token: int, column: int):
        integer(token, "token", 0, self.problem.tokens-1)
        integer(column, "column", 0, self.problem.outputs-1)
        return token*self.splits+column//self.output_tile

    def item(self, token: int, column: int):
        return self.tile(token, column)*self.block+column % self.block

    def task(self, item: int):
        integer(item, "expert item", 0, self.items-1)
        tile, worker = divmod(item, self.block)
        token, stripe = divmod(tile, self.splits)
        start = stripe*self.output_tile+worker
        end = min((stripe+1)*self.output_tile, self.problem.outputs)
        return Task(item, token, tile, worker, tuple(range(start, end, self.block)),
                    worker if worker < self.hidden_tile else None,
                    worker if worker < self.problem.width else None,
                    worker == 0)

    def describe(self):
        return {
            "block": self.block, "columns_per_thread": self.columns,
            "items": self.items, "tiles": self.tiles, "splits_per_token": self.splits,
            "output_tile": self.output_tile, "output_tail": self.output_tail,
            "hidden_tile": self.hidden_tile, "hidden_tail": self.hidden_tail, "bands": self.bands,
        }


@dataclass(frozen=True, slots=True)
class Region:
    name: str
    offset: int
    words: int

    @property
    def end(self):
        return self.offset + 4*self.words

    def address(self, cell: int):
        integer(cell, f"{self.name} cell", 0, self.words-1)
        return self.offset+4*cell


@dataclass(frozen=True, slots=True)
class Storage:
    grid: Grid
    cache_tokens: bool

    def __post_init__(self):
        if type(self.grid) is not Grid or type(self.cache_tokens) is not bool:
            raise InvalidIR("expert local storage requires a grid and a cache decision")

    @property
    def ids(self):
        return Region("experts", 0, self.grid.problem.k)

    @property
    def weights(self):
        return Region("weights", self.ids.end, self.grid.problem.k)

    @property
    def features(self):
        return Region("features", self.weights.end, self.grid.hidden_tile)

    @property
    def token(self):
        words = self.grid.problem.width if self.cache_tokens else 0
        return Region("token", self.features.end, words)

    @property
    def regions(self):
        return (self.ids, self.weights, self.features, *((self.token,) if self.cache_tokens else ()))

    @property
    def local_bytes(self):
        return 64*ceil_div(self.token.end, 64)

    def lookup(self, byte):
        integer(byte, "expert local byte", 0, self.local_bytes-1)
        for region in self.regions:
            if region.offset <= byte < region.end:
                index, part = divmod(byte-region.offset, 4)
                return {"region": region.name, "index": index, "byte_in_word": part}
        return {"region": "padding", "index": byte-self.token.end}

    def describe(self):
        return {"regions": [asdict(region) for region in self.regions],
                "local_bytes": self.local_bytes, "cache_tokens": self.cache_tokens}


class Phase(str, Enum):
    ROUTE = "route"
    LOAD = "cache_token"
    READY = "routes_visible"
    UP = "expand"
    ACT = "activate"
    PUBLISH = "features_visible"
    DOWN = "contract"
    RELEASE = "features_released"
    MIX = "mix"
    WRITE = "store"

    @property
    def fence(self):
        return self in (Phase.READY, Phase.PUBLISH, Phase.RELEASE)


@dataclass(frozen=True, slots=True)
class Event:
    phase: Phase
    repeats: int
    elements: int

    def describe(self):
        return {"phase": self.phase.value, "repeats": self.repeats,
                "elements": self.elements, "fence": self.phase.fence}


def events(storage: Storage):
    """One event per static site with per-token repetitions and logical lane work."""
    if type(storage) is not Storage:
        raise InvalidIR("expected routed local storage")
    g = storage.grid
    p = g.problem
    turns = p.k*g.bands*g.splits
    yield Event(Phase.ROUTE, g.splits, g.splits*p.k)
    if storage.cache_tokens:
        yield Event(Phase.LOAD, g.splits, g.splits*p.width)
    yield Event(Phase.READY, g.splits, g.splits*g.block)
    yield Event(Phase.UP, turns, p.k*g.splits*(1+p.gated)*p.width*p.hidden)
    yield Event(Phase.ACT, turns, p.k*g.splits*p.hidden)
    yield Event(Phase.PUBLISH, turns, turns*g.block)
    yield Event(Phase.DOWN, turns, p.k*p.hidden*p.outputs)
    yield Event(Phase.RELEASE, turns, turns*g.block)
    yield Event(Phase.MIX, p.k*g.splits, p.k*p.outputs)
    yield Event(Phase.WRITE, g.splits, p.outputs)


@dataclass(frozen=True, slots=True)
class Traffic:
    """Logical scalar bytes before broadcast coalescing and external caching."""

    routing: int
    tokens: int
    up: int
    gate: int
    down: int
    residual: int
    stores: int
    local_reads: int
    local_writes: int

    @property
    def global_bytes(self):
        return self.routing+self.tokens+self.up+self.gate+self.down+self.residual+self.stores

    @property
    def local_bytes(self):
        return self.local_reads+self.local_writes

    @classmethod
    def count(cls, storage: Storage):
        g = storage.grid
        p = g.problem
        if p.router == Router.EXTERNAL:
            routing = 8*p.k
        else:
            # K ordered scans. Full softmax requires an additional pass
            # over logits. Selected logits stay in selection scratch.
            routing = 4*p.experts*(p.k+(p.router == Router.FULL))
        if p.mapped:
            routing += 4*p.k
        expansions = g.tiles*p.k*p.width*p.hidden
        projections = p.tokens*p.k*p.outputs*p.hidden
        y = p.operation.type.nbytes
        token_elements = g.tiles*p.width if storage.cache_tokens else expansions
        token_cache = g.tiles*p.width if storage.cache_tokens else 0
        local_input = expansions if storage.cache_tokens else 0
        # Every CTA member consumes both routing words per selection.
        # Only members owning at least one column read the hidden slab.
        workers = (g.splits-1)*g.block+min(g.output_tail, g.block)
        local_hidden = p.tokens*workers*p.k*p.hidden
        return cls(
            g.tiles*routing, token_elements*p.inputs[0].dtype.bytes,
            expansions*p.inputs[1].dtype.bytes,
            expansions*p.inputs[1].dtype.bytes if p.gated else 0,
            projections*p.inputs[2].dtype.bytes, y if p.residual else 0, y,
            4*(2*p.k*g.items+local_input+local_hidden),
            4*(g.tiles*p.k*(2+p.hidden)+token_cache),
        )

    def describe(self):
        return {**asdict(self), "global_bytes": self.global_bytes, "local_bytes": self.local_bytes}


@dataclass(frozen=True, slots=True)
class Cost:
    traffic: Traffic
    work: int
    products: int
    repeated_products: int
    barriers: int
    resident: int
    idle_hidden: int
    idle_columns: int
    estimate: int

    @classmethod
    def count(cls, storage: Storage):
        g = storage.grid
        p = g.problem
        traffic = Traffic.count(storage)
        repeats = p.tokens*p.k*p.hidden*p.width*(1+p.gated)*(g.splits-1)
        work = (p.work*g.splits-p.tokens*(g.splits-1)*
                (p.k*p.outputs*(2*p.hidden+2)+p.outputs*p.residual))
        barriers = g.tiles*(1+2*p.k*g.bands)
        resident = min(8*LANES//g.block, 16384//storage.local_bytes)
        hidden = ((g.bands-1)*ceil_div(g.hidden_tile, g.block)+ceil_div(g.hidden_tail, g.block))
        wasted = g.tiles*p.k*(hidden*g.block-p.hidden)
        idle = g.tiles*g.output_tile-p.operation.type.numel
        # A static ranking heuristic. Actual selection by mcycle is a
        # separate experiment and never uses this estimate as a timing.
        score = (work + 2*wasted*p.width*(1+p.gated) + idle*p.k*p.hidden
                 + traffic.global_bytes + traffic.local_bytes//4 + 8*barriers*g.block)
        return cls(traffic, work, p.products+repeats, repeats, barriers, resident,
                   wasted, idle, ceil_div(score, max(1, resident)))

    def describe(self):
        return {**asdict(self), "traffic": self.traffic.describe()}


@dataclass(frozen=True, slots=True)
class Program:
    storage: Storage
    cost: Cost

    def __post_init__(self):
        if type(self.storage) is not Storage or self.cost != Cost.count(self.storage):
            raise InvalidIR("invalid routed tile cost")
        if not self.cost.resident:
            raise CapacityError("expert tile cannot reside on a core")

    @property
    def grid(self):
        return self.storage.grid

    @property
    def problem(self):
        return self.grid.problem

    @property
    def barriers(self):
        return sum(event.phase.fence for event in events(self.storage))

    @property
    def local_bytes(self):
        return self.storage.local_bytes

    @property
    def items(self):
        return self.grid.items

    def describe(self):
        return {"problem": self.problem.describe(), "grid": self.grid.describe(),
                "storage": self.storage.describe(), "cost": self.cost.describe(),
                "events": [event.describe() for event in events(self.storage)]}

    def text(self):
        p, g = self.problem, self.grid
        lines = [
            f"expert @{p.operation.name} tokens={p.tokens} experts={p.experts} k={p.k}",
            f"  grid {g.tiles}x{g.block} stripes={g.splits} columns={g.columns}",
            f"  local {self.local_bytes} hidden={g.hidden_tile} cache={self.storage.cache_tokens}",
        ]
        for role, name, spec in zip(p.roles, p.operation.inputs, p.inputs):
            lines.append(f"  bind {role} %{name} : {spec}")
        for event in events(self.storage):
            phase = event.phase
            op = ("sync." if phase.fence else "")+phase.value
            if phase == Phase.ROUTE:
                op += "."+p.router.value
            elif phase == Phase.ACT:
                op += ("."+p.activation+(".gate" if p.gated else "")
                       +".round_"+p.inputs[2].dtype.value)
            elif phase == Phase.WRITE and p.residual:
                op += ".residual"
            lines.append(f"  {op} repeat={event.repeats} elements={event.elements}")
        lines.append(f"  return {p.operation.type}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class Candidate:
    storage: Storage
    cost: Cost
    rejected: str | None

    def describe(self):
        return {"storage": self.storage.describe(), "cost": self.cost.describe(),
                "rejected": self.rejected}


def search(problem: Problem, block: int, policy: Policy = Policy()):
    if type(policy) is not Policy or type(problem) is not Problem:
        raise InvalidIR("expected expert problem and routing policy")
    g = Grid(problem, block, min(problem.hidden, policy.hidden_tile), policy.columns)
    candidates = []
    caches = (False, True) if policy.cache_tokens is None else (policy.cache_tokens,)
    for cache in caches:
        storage = Storage(g, cache)
        cost = Cost.count(storage)
        rejected = None
        if storage.local_bytes > policy.shared_limit:
            rejected = f"uses {storage.local_bytes} local bytes, limit is {policy.shared_limit}"
        elif cost.resident < policy.min_resident:
            rejected = f"resident {cost.resident} below {policy.min_resident} CTA minimum"
        candidates.append(Candidate(storage, cost, rejected))
    return tuple(candidates)


def lower(problem: Problem, block: int, policy: Policy = Policy()):
    candidates = search(problem, block, policy)
    valid = [c for c in candidates if not c.rejected]
    if not valid:
        reasons = ", ".join(c.rejected for c in candidates)
        raise CapacityError(f"{problem.operation.name}: expert tile infeasible, {reasons}")
    best = min(valid, key=lambda c: (c.cost.estimate, c.storage.local_bytes))
    return Program(best.storage, best.cost)
