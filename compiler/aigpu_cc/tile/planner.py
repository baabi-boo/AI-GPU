# SPDX-License-Identifier: Apache-2.0
"""Bounded search over register fragments, cooperative panels and reduction depth."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from itertools import product as cartesian
from typing import Iterator

from ..ir import InvalidIR
from ..ir.types import integer
from ..passes import CapacityError
from .banks import Requests
from .block import LANES, WARPS, Grid, Shape, Traversal, ceil_div
from .contraction import Contraction
from .shared import (
    LINE_BYTES, LOCAL_LIMIT, Policy, Shared, Side, allocate, math_bytes, read_groups,
)


MAX_CANDIDATES = 256
MAX_THREAD_ITEMS = 1 << 28
COMPUTE_CORES = 4


@dataclass(frozen=True, slots=True)
class TilePolicy:
    """Optional exact fragment selection, otherwise search register and panel shapes."""

    shape: Shape | None = None
    traversal: Traversal = Traversal()
    layout: Policy = Policy.AUTO
    slots: int = 1
    shared_limit: int = LOCAL_LIMIT
    min_resident: int = 1
    shortlist: int = 12

    def __post_init__(self):
        if self.shape is not None and type(self.shape) is not Shape:
            raise InvalidIR("expected a register tile shape")
        if type(self.traversal) is not Traversal:
            raise InvalidIR("expected a tile traversal")
        try:
            object.__setattr__(self, "layout", Policy(self.layout))
        except (TypeError, ValueError) as exc:
            raise InvalidIR("unknown panel layout policy") from exc
        integer(self.slots, "pipeline slots", 1, 2)
        integer(self.shared_limit, "shared memory budget", LINE_BYTES, LOCAL_LIMIT)
        integer(self.min_resident, "minimum resident blocks", 1, WARPS)
        integer(self.shortlist, "detailed search limit", 1, MAX_CANDIDATES)

    @classmethod
    def parse(cls, record) -> TilePolicy:
        def arguments(target, data):
            if type(data) is not dict or set(data) != {f.name for f in fields(target)}:
                raise InvalidIR(f"malformed {target.__name__} options")
            return dict(data)

        values = arguments(cls, record)
        if values["shape"] is not None:
            values["shape"] = Shape(**arguments(Shape, values["shape"]))
        values["traversal"] = Traversal(**arguments(Traversal, values["traversal"]))
        return cls(**values)


@dataclass(frozen=True, slots=True)
class Geometry:
    local_bytes: int
    grid_size: int
    occupied_blocks: int
    max_rounds: int
    issued_macs: int
    copied_scalars: int
    read_bytes: int
    written_bytes: int
    barriers: int
    full_tile_load_groups: int
    global_warp_stores: int
    global_warp_loads: int

    @property
    def estimated_work(self) -> int:
        return self.issued_macs + self.copied_scalars

    @classmethod
    def compute(cls, grid: Grid, slots: int, max_blocks: int) -> Geometry:
        integer(slots, "pipeline slots", 1, 2)
        integer(max_blocks, "grid bound", 1, 1024)
        p, s = grid.product, grid.shape
        local_bytes = slots * (math_bytes(Side.LEFT, s) + math_bytes(Side.RIGHT, s))
        occupied = min(WARPS // s.warps, LOCAL_LIMIT // local_bytes)
        if not occupied:
            raise CapacityError("shared operand pair cannot reside on a core")
        blocks = min(grid.tiles, max_blocks)
        active = min(blocks, COMPUTE_CORES * occupied)
        # The longest block may process a tail tile. A single iteration of
        # the persistent grid must wait for the slowest admitted CTA.
        load_groups = ceil_div(s.rows * s.depth, LANES) + ceil_div(s.depth * s.columns, LANES)
        stores = s.warps * s.registers
        stages = grid.depth.count
        barriers = 2 * stages if slots == 1 else stages + 1
        reads_a = p.batches * p.m * p.k * grid.columns.count
        reads_b = p.batches * p.k * p.n * grid.rows.count
        reads_bias = p.operation.type.nbytes if p.bias else 0
        return cls(
            local_bytes=local_bytes,
            grid_size=blocks,
            occupied_blocks=occupied,
            max_rounds=ceil_div(grid.tiles, active),
            issued_macs=grid.padded_elements * p.k,
            copied_scalars=grid.tiles * stages * s.depth * (s.rows + s.columns),
            read_bytes=(reads_a + reads_b) * p.operand_dtype.bytes + reads_bias,
            written_bytes=p.operation.type.nbytes,
            barriers=grid.tiles * barriers,
            full_tile_load_groups=load_groups,
            global_warp_stores=grid.tiles * stores,
            global_warp_loads=grid.tiles * (stages * load_groups + (stores if p.bias else 0)),
        )


@dataclass(frozen=True, slots=True)
class Estimate:
    """Integer ranking terms. The score is dimensionless and independent of a device clock."""

    bank_groups: int
    bank_passes: int
    worst_conflict: int
    memory_weight: int
    arithmetic_weight: int
    synchronization_weight: int
    register_weight: int
    score: int

    @classmethod
    def compute(cls, grid: Grid, geometry: Geometry, shared: Shared | None = None) -> Estimate:
        s = grid.shape
        groups = geometry.full_tile_load_groups * grid.depth.count
        groups += grid.product.k * s.warps * (s.thread_rows + s.thread_columns)
        if shared is None:
            passes, worst = groups, 1
        else:
            traffic = bank_traffic(grid, shared)
            if traffic.groups != groups:
                raise InvalidIR("generated and predicted local request counts differ")
            passes, worst = traffic.passes, traffic.worst
        # Penalize loads more than local accesses, and whole-CTA fences more
        # than arithmetic. Count only complete register-fragment issue groups.
        global_groups = geometry.global_warp_stores + geometry.global_warp_loads
        memory = global_groups * 6 + grid.tiles * passes * 2
        arithmetic = geometry.issued_macs // LANES
        synchronization = geometry.barriers * s.warps * 8
        # A simple liveness bound on the accumulator and the two register
        # vectors needed to expand one outer product. Reserve room for indices.
        pressure = s.registers + s.thread_rows + s.thread_columns
        register = max(0, pressure - 12) * arithmetic // 16
        score = ceil_div((arithmetic + memory + synchronization + register)
                         * geometry.max_rounds * 1024, grid.tiles)
        return cls(groups, passes, worst, memory, arithmetic, synchronization, register, score)


def bank_traffic(grid: Grid, shared: Shared) -> Requests:
    """Per-output-tile bank passes including all masked fills and the exact final K."""
    last = grid.depth.final
    if last == grid.shape.depth:
        return shared.traffic.scale(grid.depth.count)
    traffic = shared.traffic.scale(grid.depth.count - 1)
    for panel in (shared.left, shared.right):
        groups = (req for j in range(last) for req in read_groups(panel.side, grid.shape, j))
        loads = Requests.analyze(panel.layout, groups, reading=True)
        traffic += panel.stores + loads
    return traffic


@dataclass(frozen=True, slots=True)
class Trial:
    shape: Shape
    geometry: Geometry | None
    optimistic: int | None
    cost: Estimate | None
    reason: str

    @property
    def admitted(self) -> bool:
        return self.cost is not None


@dataclass(frozen=True, slots=True)
class Candidate:
    grid: Grid
    shared: Shared
    geometry: Geometry
    cost: Estimate

    def verify(self, policy: TilePolicy, max_blocks: int):
        self.grid.verify()
        self.shared.verify(self.grid.product, self.grid.shape)
        if self.grid.traversal != policy.traversal:
            raise InvalidIR("selected tile traversal differs from policy")
        if policy.shape and self.grid.shape != policy.shape:
            raise InvalidIR("selected fragment differs from requested shape")
        if self.shared.slots != policy.slots or self.shared.limit != policy.shared_limit:
            raise InvalidIR("selected local pipeline differs from policy")
        recomputed = Geometry.compute(self.grid, policy.slots, max_blocks)
        if self.geometry != recomputed or self.geometry.local_bytes != self.shared.bytes:
            raise InvalidIR("inconsistent tile launch geometry")
        if self.grid.thread_items > MAX_THREAD_ITEMS:
            raise InvalidIR("logical item count exceeds launch protocol")
        if self.geometry.occupied_blocks < policy.min_resident:
            raise InvalidIR("selected schedule falls below residency requirement")
        if self.cost != Estimate.compute(self.grid, recomputed, self.shared):
            raise InvalidIR("tile cost differs from checked geometry")
        if policy.layout == Policy.CONFLICT_FREE and self.cost.worst_conflict > 1:
            raise InvalidIR("bank conflicts forbidden for the selected tile")
        if policy.layout == Policy.LINEAR:
            for panel in (self.shared.left, self.shared.right):
                if panel.layout.interleave or panel.layout.transpose:
                    raise InvalidIR("nonlinear layout selected under linear-only policy")

    def describe(self) -> dict:
        return {
            "grid": self.grid.describe(),
            "shared": self.shared.describe(),
            "geometry": asdict(self.geometry),
            "cost": asdict(self.cost),
        }


@dataclass(frozen=True, slots=True)
class Search:
    selected: Candidate
    trials: tuple[Trial, ...]

    @property
    def admitted(self) -> int:
        return sum(t.admitted for t in self.trials)

    def describe(self, *, detailed: bool = False) -> dict:
        results = {
            "selected": self.selected.describe(),
            "enumerated": len(self.trials),
            "admitted": self.admitted,
        }
        if detailed:
            results["trials"] = [asdict(t) for t in self.trials]
        return results


def shapes(product: Contraction, threads: int, policy: TilePolicy) -> Iterator[Shape]:
    """Enumerate whole-warp rectangles and small per-thread outer products."""
    integer(threads, "CTA width", LANES, LANES * WARPS)
    if threads % LANES:
        raise InvalidIR("cooperative tiles require whole warps")
    if policy.shape:
        if policy.shape.threads != threads:
            raise InvalidIR("explicit tile shape does not match CTA width")
        yield policy.shape
        return
    warps = threads // LANES
    depths = sorted({min(product.k, k) for k in (4, 8, 16, 32)})
    for wy in range(1, warps + 1):
        if warps % wy:
            continue
        wx = warps // wy
        rows = [r for r in (1, 2, 4, 8) if r == 1 or (r // 2) * wy < product.m]
        cols = [c for c in (1, 2, 4) if c == 1 or (c // 2) * LANES * wx < product.n]
        for r, c, depth in cartesian(rows, cols, depths):
            if r * c <= 16:
                yield Shape(wy, wx, r, c, depth)


def _preflight(grid: Grid, policy: TilePolicy, max_blocks: int, max_work: int) -> Geometry:
    geometry = Geometry.compute(grid, policy.slots, max_blocks)
    if geometry.local_bytes > policy.shared_limit:
        raise CapacityError("shared budget exceeded")
    if geometry.occupied_blocks < policy.min_resident:
        raise CapacityError("insufficient resident blocks")
    if geometry.estimated_work > max_work:
        raise CapacityError("tiled work exceeds remaining budget")
    if grid.thread_items > MAX_THREAD_ITEMS:
        raise CapacityError("too many logical thread tasks")
    return geometry


def search(product: Contraction, threads: int, policy: TilePolicy = TilePolicy(), *,
           max_blocks: int = 32, max_work: int = (1 << 63) - 1) -> Search:
    if type(product) is not Contraction or type(policy) is not TilePolicy:
        raise InvalidIR("expected a checked contraction and tile policy")
    integer(max_blocks, "launch grid limit", 1, 1024)
    integer(max_work, "remaining work budget", 0, (1 << 63) - 1)
    trials = []
    remaining = []
    for shape in shapes(product, threads, policy):
        grid = Grid(product, shape, policy.traversal)
        try:
            geometry = _preflight(grid, policy, max_blocks, max_work)
        except CapacityError as exc:
            trials.append(Trial(shape, None, None, None, str(exc)))
            continue
        optimistic = Estimate.compute(grid, geometry)
        remaining.append((optimistic.score, geometry.local_bytes, len(remaining), grid, geometry))
    remaining.sort(key=lambda item: item[:3])
    selected = None
    evaluated = 0
    for lower_bound, _, _, grid, geometry in remaining:
        shape = grid.shape
        if evaluated >= policy.shortlist:
            trials.append(Trial(shape, geometry, lower_bound, None, "outside detailed search budget"))
            continue
        evaluated += 1
        try:
            shared = allocate(product, shape, policy.slots, policy=policy.layout, limit=policy.shared_limit)
        except InvalidIR as exc:
            trials.append(Trial(shape, geometry, lower_bound, None, str(exc)))
            continue
        estimate = Estimate.compute(grid, geometry, shared)
        trials.append(Trial(shape, geometry, lower_bound, estimate, ""))
        candidate = Candidate(grid, shared, geometry, estimate)
        if selected is None or estimate.score < selected.cost.score:
            selected = candidate
    if selected is None:
        reasons = sorted({t.reason for t in trials})
        raise CapacityError(f"{product.operation.name}: no admitted cooperative tile ({', '.join(reasons)})")
    selected.verify(policy, max_blocks)
    return Search(selected, tuple(trials))
