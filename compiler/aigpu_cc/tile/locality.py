# SPDX-License-Identifier: Apache-2.0
"""Traffic accounting and deterministic locality estimates for blocked products."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import asdict, dataclass, replace
from typing import Iterable

from ..ir import InvalidIR
from ..ir.types import integer
from .block import LANES, Traversal
from .ir import Program
from .shared import LINE_BYTES
from .trace import Addresses, Direction, Operand, Range, Request, requests


@dataclass(frozen=True, slots=True)
class CacheModel:
    """An analytic LRU experiment with no prefetch or inter-tile concurrency."""

    sets: int = 64
    ways: int = 4
    line_bytes: int = LINE_BYTES
    write_allocate: bool = False

    def __post_init__(self):
        integer(self.sets, "number of sets", 1, 65536)
        integer(self.ways, "number of ways", 1, 64)
        integer(self.line_bytes, "cache line size", 4, 65536)
        if self.line_bytes & (self.line_bytes - 1):
            raise InvalidIR("cache line size must be a power of two")
        if self.sets * self.ways > 1 << 18:
            raise InvalidIR("cache model exceeds the tag budget")
        if type(self.write_allocate) is not bool:
            raise InvalidIR("expected a boolean write allocation rule")

    @property
    def capacity(self) -> int:
        return self.sets * self.ways * self.line_bytes


class _Cache:
    def __init__(self, model: CacheModel):
        self.model = model
        self._sets = {}
        self.evictions = 0
        self.allocations = 0
        self.by_set = {}

    def visit(self, line: int, reading: bool) -> bool:
        tag, index = divmod(line, self.model.sets)
        self.by_set[index] = self.by_set.get(index, 0) + 1
        ways = self._sets.get(index)
        if ways is not None and tag in ways:
            ways.move_to_end(tag)
            return True
        if not reading and not self.model.write_allocate:
            return False
        if ways is None:
            ways = self._sets[index] = OrderedDict()
        if len(ways) == self.model.ways:
            self.evictions += 1
            ways.popitem(last=False)
        ways[tag] = None
        self.allocations += 1
        return False

    def summary(self) -> CacheStats:
        peak = max(self.by_set.values(), default=0)
        busiest = tuple(sorted(k for k, n in self.by_set.items() if n == peak))
        return CacheStats(
            allocations=self.allocations,
            evictions=self.evictions,
            final_lines=sum(len(v) for v in self._sets.values()),
            touched_sets=len(self.by_set),
            peak_set_accesses=peak,
            first_busiest_sets=busiest[:16],
        )


@dataclass(frozen=True, slots=True)
class CacheStats:
    allocations: int
    evictions: int
    final_lines: int
    touched_sets: int
    peak_set_accesses: int
    first_busiest_sets: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class GlobalTraffic:
    operand: Operand
    requests: int
    fully_masked: int
    active_lanes: int
    lane_bytes: int
    distinct_bytes: int
    line_requests: int
    hits: int
    misses: int

    @property
    def masked_lanes(self) -> int:
        return self.requests * LANES - self.active_lanes

    @property
    def reused_bytes(self) -> int:
        """Bytes common to two or more active lanes within one request."""
        return self.lane_bytes - self.distinct_bytes

    def describe(self, model: CacheModel) -> dict:
        fetched = self.line_requests * model.line_bytes
        return {
            **asdict(self),
            "masked_lanes": self.masked_lanes,
            "same_request_reuse_bytes": self.reused_bytes,
            "line_fill_fraction": self.distinct_bytes / fetched if fetched else None,
            "model_hit_fraction": self.hits / self.line_requests if self.line_requests else None,
        }


class _Global:
    def __init__(self):
        self.count = 0
        self.empty = 0
        self.active = 0
        self.bytes = 0
        self.unique = 0
        self.hits = 0
        self.lines = 0

    def add(self, request: Request, cache: _Cache):
        self.count += 1
        self.empty += int(not request.active)
        self.active += request.active
        self.bytes += request.width * request.active
        self.unique += request.useful_bytes
        for line in request.cache_lines(cache.model.line_bytes):
            self.lines += 1
            self.hits += cache.visit(line, request.reading)

    def snapshot(self, operand: Operand) -> GlobalTraffic:
        return GlobalTraffic(operand, self.count, self.empty, self.active, self.bytes,
                             self.unique, self.lines, self.hits, self.lines - self.hits)


@dataclass(frozen=True, slots=True)
class BankTraffic:
    direction: Direction
    requests: int
    active_lanes: int
    transactions: int
    passes: int
    histogram: tuple[int, ...]

    @property
    def worst(self) -> int:
        return max((n for n, count in enumerate(self.histogram) if count), default=0)

    @property
    def merged(self) -> int:
        return self.active_lanes - self.transactions

    @property
    def replays(self) -> int:
        return self.passes - (self.requests - self.histogram[0])

    def describe(self) -> dict:
        return {**asdict(self), "merged_reads": self.merged, "worst": self.worst, "replays": self.replays}


class _Local:
    def __init__(self):
        self.requests = 0
        self.active = 0
        self.transactions = 0
        self.histogram = [0] * (LANES + 1)

    def add(self, request: Request):
        service = request.service()
        self.requests += 1
        self.active += service.active
        self.transactions += service.transactions
        self.histogram[len(service.passes)] += 1

    def snapshot(self, direction: Direction) -> BankTraffic:
        passes = sum(i * count for i, count in enumerate(self.histogram))
        return BankTraffic(direction, self.requests, self.active, self.transactions,
                           passes, tuple(self.histogram))


@dataclass(frozen=True, slots=True)
class Locality:
    model: CacheModel
    cache: CacheStats
    bases: Addresses
    traversal: Traversal
    first: int
    count: int
    total_tiles: int
    globals: tuple[GlobalTraffic, ...]
    local: tuple[BankTraffic, ...]

    @property
    def complete(self) -> bool:
        return self.count == self.total_tiles

    @property
    def read_misses(self) -> int:
        return sum(data.misses for data in self.globals if data.operand != Operand.RESULT)

    @property
    def read_bytes(self) -> int:
        return sum(data.lane_bytes for data in self.globals if data.operand != Operand.RESULT)

    @property
    def write_bytes(self) -> int:
        return sum(data.lane_bytes for data in self.globals if data.operand == Operand.RESULT)

    @property
    def line_requests(self) -> int:
        return sum(data.line_requests for data in self.globals)

    def verify(self, program: Program):
        """Check accounting identities even if a bounded trace covers only a subrange."""
        geometry = program.candidate.geometry
        expected = program.candidate.cost
        self.verify_counts(
            global_groups=geometry.global_warp_loads + geometry.global_warp_stores,
            local_groups=expected.bank_groups * self.total_tiles,
            local_passes=expected.bank_passes * self.total_tiles,
            local_worst=expected.worst_conflict,
            read_bytes=geometry.read_bytes,
            write_bytes=geometry.written_bytes,
        )

    def verify_counts(self, *, global_groups: int, local_groups: int, local_passes: int,
                      local_worst: int, read_bytes: int, write_bytes: int):
        """Compare uniform per-tile request counts and full-trace active byte totals."""
        if self.cache.final_lines + self.cache.evictions != self.cache.allocations:
            raise InvalidIR("cache occupancy differs from allocation accounting")
        expected_allocations = sum(
            data.misses for data in self.globals
            if data.operand != Operand.RESULT or self.model.write_allocate
        )
        if self.cache.allocations != expected_allocations:
            raise InvalidIR("cache allocation policy mismatch")
        for group in self.globals:
            if group.hits + group.misses != group.line_requests or group.reused_bytes < 0:
                raise InvalidIR("inconsistent global memory traffic")
        if sum(g.requests for g in self.globals) * self.total_tiles != global_groups * self.count:
            raise InvalidIR("logical global request count differs from the launch geometry")
        if self.local:
            if (sum(item.requests for item in self.local) * self.total_tiles != local_groups * self.count
                    or sum(item.passes for item in self.local) * self.total_tiles != local_passes * self.count
                    or max(item.worst for item in self.local) != local_worst):
                raise InvalidIR("bank arbitration differs from the predicted traffic")
        if self.complete:
            if read_bytes != self.read_bytes or write_bytes != self.write_bytes:
                raise InvalidIR("global byte totals differ from compilation estimate")

    def describe(self) -> dict:
        return {
            "ordering": "logical tile ordinal, issued warps in ascending order",
            "cache_model": {"replacement": "lru", "initial": "empty", **asdict(self.model)},
            "cache": asdict(self.cache),
            "traversal": asdict(self.traversal),
            "bases": asdict(self.bases),
            "first": self.first,
            "count": self.count,
            "total_tiles": self.total_tiles,
            "complete": self.complete,
            "read_bytes": self.read_bytes,
            "write_bytes": self.write_bytes,
            "line_requests": self.line_requests,
            "estimated_read_miss_bytes": self.read_misses * self.model.line_bytes,
            "global": [item.describe(self.model) for item in self.globals],
            "local": [item.describe() for item in self.local],
        }


def aggregate(stream: Iterable[Request], model: CacheModel, bases: Addresses,
              traversal: Traversal, tiles: range, total_tiles: int) -> Locality:
    """Model a logical request stream without retaining the address history."""
    cache = _Cache(model)
    operands = {name: _Global() for name in Operand}
    banks = {key: _Local() for key in (Direction.FILL, Direction.READ)}
    for request in stream:
        if request.local:
            banks[request.direction].add(request)
        else:
            operands[request.operand].add(request, cache)
    global_summary = tuple(data.snapshot(name) for name, data in operands.items() if data.count)
    local_summary = tuple(data.snapshot(kind) for kind, data in banks.items() if data.requests)
    return Locality(model, cache.summary(), bases, traversal, tiles.start, len(tiles),
                    total_tiles, global_summary, local_summary)


def analyze(program: Program, *, bases: Addresses | None = None, scope: Range = Range(),
            model: CacheModel = CacheModel(), local: bool = True) -> Locality:
    """Model a bounded request stream with an initially empty cache."""
    if type(program) is not Program or type(scope) is not Range or type(model) is not CacheModel:
        raise InvalidIR("invalid memory analysis arguments")
    if bases is None:
        bases = Addresses.dense(program)
    tiles = scope.resolve(program, local=local)
    grid = program.candidate.grid
    stream = requests(program, bases=bases, scope=scope, local=local)
    report = aggregate(stream, model, bases, grid.traversal, tiles, grid.tiles)
    report.verify(program)
    return report


def reorder(program: Program, traversal: Traversal) -> Program:
    """Keep the selected tile and bank layout and visit output tiles in a different order."""
    if type(program) is not Program or type(traversal) is not Traversal:
        raise InvalidIR("expected a program and tile order")
    policy = replace(program.policy, traversal=traversal)
    candidate = program.candidate
    grid = replace(candidate.grid, traversal=traversal)
    selection = replace(program.selection, selected=replace(candidate, grid=grid))
    return replace(program, selection=selection, policy=policy)


def compare_orders(program: Program, choices: tuple[Traversal, ...], *,
                   model: CacheModel = CacheModel(), bases: Addresses | None = None,
                   max_requests: int = 100000) -> tuple[Locality, ...]:
    """Rank complete traversals by estimated read misses with identical cache state."""
    if (type(choices) is not tuple or not 1 <= len(choices) <= 16
            or any(type(t) is not Traversal for t in choices) or len(set(choices)) != len(choices)):
        raise InvalidIR("expected one to sixteen distinct traversals")
    integer(max_requests, "traversal comparison request budget", 1, (1 << 31) - 1)
    geometry = program.candidate.geometry
    required = len(choices) * (geometry.global_warp_loads + geometry.global_warp_stores)
    if required > max_requests:
        raise InvalidIR(f"traversal comparison requires {required} requests")
    reports = [
        analyze(reorder(program, t), bases=bases, model=model, local=False, scope=Range(limit=max_requests))
        for t in choices
    ]
    return tuple(sorted(reports, key=lambda report: (report.read_misses, report.line_requests)))
