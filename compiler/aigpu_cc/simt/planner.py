# SPDX-License-Identifier: Apache-2.0
"""Bounded search over whole-warp geometries and independent A/B staging decisions."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Iterator

from ..ir import InvalidIR
from ..ir.types import integer
from ..passes import CapacityError
from ..rv64x.matrix import LANES, WORDS, MatrixType, Role
from ..tile.block import WARPS, Traversal, ceil_div
from ..tile.contraction import Contraction
from ..tile.planner import COMPUTE_CORES, MAX_THREAD_ITEMS
from ..tile.shared import LINE_BYTES, LOCAL_LIMIT
from .grid import Grid, Rectangle
from .packing import Binding
from .placement import Allocation, Staging


@dataclass(frozen=True, slots=True)
class WarpPolicy:
    rectangle: Rectangle | None = None
    traversal: Traversal = Traversal()
    staging: Staging = Staging.AUTO
    slots: int = 1
    shared_limit: int = LOCAL_LIMIT
    min_resident: int = 1
    producers: int = 0

    def __post_init__(self):
        if self.rectangle is not None and type(self.rectangle) is not Rectangle:
            raise InvalidIR("expected an optional rectangle of whole warps")
        if type(self.traversal) is not Traversal:
            raise InvalidIR("expected a WMMA tile traversal")
        try:
            object.__setattr__(self, "staging", Staging(self.staging))
        except (ValueError, TypeError) as exc:
            raise InvalidIR("invalid WMMA operand staging mode") from exc
        integer(self.slots, "WMMA pipeline slots", 1, 2)
        integer(self.shared_limit, "WMMA local memory limit", 0, LOCAL_LIMIT)
        integer(self.min_resident, "minimum WMMA CTA residency", 1, WARPS)
        integer(self.producers, "dedicated producer warps", 0, WARPS - 1)
        if self.rectangle and self.rectangle.warps + self.producers > WARPS:
            raise InvalidIR("WMMA consumer and producer groups exceed the core warp count")
        if self.staging is Staging.DIRECT and self.producers:
            raise InvalidIR("dedicated producer warps require a staged matrix input")
        if self.staging is Staging.DIRECT and self.slots != 1:
            raise InvalidIR("double buffering requires a locally staged operand")
        if self.staging is Staging.DIRECT and self.shared_limit != LOCAL_LIMIT:
            raise InvalidIR("local memory budget is not applicable to direct WMMA")

    @classmethod
    def parse(cls, record) -> WarpPolicy:
        def checked(kind, data):
            if type(data) is not dict or set(data) != {f.name for f in fields(kind)}:
                raise InvalidIR(f"invalid {kind.__name__} record")
            return dict(data)

        values = checked(cls, record)
        if values["rectangle"] is not None:
            values["rectangle"] = Rectangle(**checked(Rectangle, values["rectangle"]))
        values["traversal"] = Traversal(**checked(Traversal, values["traversal"]))
        return cls(**values)

    def rectangles(self, block: int) -> tuple[Rectangle, ...]:
        integer(block, "CTA width", LANES, WARPS * LANES)
        if block <= self.producers * LANES:
            raise InvalidIR("at least one warp must consume matrix operands")
        legal = Rectangle.alternatives(block - self.producers * LANES)
        if self.rectangle is None:
            return legal
        if self.rectangle not in legal:
            raise InvalidIR("WMMA rectangle differs from the requested CTA size")
        return (self.rectangle,)

    def modes(self) -> tuple[Staging, ...]:
        if self.staging is not Staging.AUTO:
            return (self.staging,)
        # A request for two slots requires at least one panel in CTA memory.
        modes = (Staging.LEFT, Staging.RIGHT, Staging.BOTH)
        return modes if self.slots == 2 or self.producers else (Staging.DIRECT, *modes)


@dataclass(frozen=True, slots=True)
class Geometry:
    """Static execution counts including zero-padded collective work."""

    local_bytes: int
    resident: int
    waves: int
    estimated_work: int
    masked_scalars: int
    packed_words: int
    input_bytes: int
    bias_bytes: int
    output_bytes: int
    global_reads: int
    local_groups: int
    local_passes: int
    local_worst: int
    fences: int
    reductions: int
    fixed_fprs: int
    producer_copy_groups: int

    @classmethod
    def compute(cls, allocation: Allocation) -> Geometry:
        grid = allocation.grid
        product = grid.product
        steps = grid.depth.count
        slots = allocation.slots
        local = allocation.local_bytes
        if local % LINE_BYTES:
            raise InvalidIR("local WMMA storage is not bank-line aligned")
        resident = WARPS // grid.warps
        if local:
            resident = min(resident, LOCAL_LIMIT // local)
        active = min(grid.blocks, COMPUTE_CORES * resident)
        if active == 0:
            raise CapacityError("packed matrix block cannot reside on one core")
        traffic = allocation.left.local_traffic + allocation.right.local_traffic
        total_steps = grid.tiles * steps
        if slots == 2:
            barriers = steps + 1
        elif slots == 1:
            barriers = steps * 2
        else:
            barriers = 0
        words = sum(op.packed_words for op in allocation.operands)
        reads = sum(op.global_reads for op in allocation.operands)
        operand_bytes = sum(op.global_bytes for op in allocation.operands)
        scalars = words * grid.kind.packing
        masked = scalars - operand_bytes // product.operand_dtype.bytes
        bias = product.operation.type.nbytes if product.bias is not None else 0
        if masked < 0 or reads > scalars:
            raise InvalidIR("negative padding or excessive scalar access count")
        return cls(
            local_bytes=local,
            resident=resident,
            waves=ceil_div(grid.tiles, active),
            estimated_work=grid.issued_macs + scalars + product.operation.type.numel,
            masked_scalars=masked,
            packed_words=words,
            input_bytes=operand_bytes,
            bias_bytes=bias,
            output_bytes=product.operation.type.nbytes,
            global_reads=reads + (product.operation.type.numel if bias else 0),
            local_groups=traffic.groups * total_steps,
            local_passes=traffic.passes * total_steps,
            local_worst=traffic.worst,
            fences=barriers * grid.tiles,
            reductions=grid.matrix_ops,
            fixed_fprs=WORDS * len(Role),
            producer_copy_groups=allocation.workers.critical_copy * total_steps,
        )


@dataclass(frozen=True, slots=True)
class Estimate:
    """Dimensionless costs used for ranking, without cycle or performance claims."""

    transfer: int
    local: int
    synchronize: int
    compute: int
    imbalance: int

    @classmethod
    def compute_for(cls, grid: Grid, geometry: Geometry) -> Estimate:
        warps = grid.warps
        # Unit is one coalesced lane group. Weight off-core reads above local
        # grants. Scalar tail gathering has extra mask/pack instructions.
        outputs = grid.tiles * grid.rectangle.warps * WORDS
        transfer = ceil_div(geometry.global_reads, LANES) * 6 + outputs * 4
        transfer += ceil_div(geometry.packed_words, LANES)
        local = geometry.local_passes * 2 + geometry.producer_copy_groups
        sync = geometry.fences * warps * 8
        compute = geometry.reductions * 32
        ideal = ceil_div(grid.tiles, COMPUTE_CORES * (WARPS // warps))
        excess = geometry.waves - ideal
        imbalance = excess * ceil_div(transfer + local + compute + sync, max(ideal, 1))
        return cls(transfer, local, sync, compute, imbalance)

    @property
    def score(self) -> int:
        return self.transfer + self.local + self.synchronize + self.compute + self.imbalance


@dataclass(frozen=True, slots=True)
class Candidate:
    allocation: Allocation
    geometry: Geometry
    estimate: Estimate

    @classmethod
    def make(cls, allocation: Allocation) -> Candidate:
        geometry = Geometry.compute(allocation)
        return cls(allocation, geometry, Estimate.compute_for(allocation.grid, geometry))

    @property
    def grid(self) -> Grid:
        return self.allocation.grid

    @property
    def rank(self) -> tuple:
        g = self.geometry
        return (self.estimate.score, g.local_bytes, g.local_worst, g.input_bytes,
                self.grid.rectangle.rows, self.allocation.mode.value)

    def rejected(self, policy: WarpPolicy, max_work: int) -> str | None:
        if self.grid.items > MAX_THREAD_ITEMS:
            return "thread item count"
        if self.geometry.local_bytes > policy.shared_limit:
            return "local memory budget"
        if self.geometry.resident < policy.min_resident:
            return "minimum occupancy"
        if self.geometry.estimated_work > max_work:
            return "work budget"
        return None

    def verify(self):
        self.grid.verify()
        self.allocation.verify()
        if self != Candidate.make(self.allocation):
            raise InvalidIR("WMMA execution counts differ from the generated grid")

    def describe(self) -> dict:
        return {
            "grid": self.grid.describe(),
            "allocation": self.allocation.describe(),
            "geometry": asdict(self.geometry),
            "estimate": {**asdict(self.estimate), "score": self.estimate.score},
        }


@dataclass(frozen=True, slots=True)
class Trial:
    rectangle: Rectangle
    staging: Staging
    local_bytes: int
    resident: int
    work: int
    score: int
    rejection: str | None

    @classmethod
    def summarize(cls, option: Candidate, rejection: str | None) -> Trial:
        g = option.geometry
        return cls(option.grid.rectangle, option.allocation.mode, g.local_bytes, g.resident,
                   g.estimated_work, option.estimate.score, rejection)


@dataclass(frozen=True, slots=True)
class Search:
    best: Candidate
    trials: tuple[Trial, ...]

    def describe(self) -> dict:
        return {"selected": self.best.describe(), "trials": [asdict(t) for t in self.trials]}


def candidates(product: Contraction, block: int, policy: WarpPolicy, *,
               max_blocks: int = 32) -> Iterator[Candidate]:
    if type(product) is not Contraction or type(policy) is not WarpPolicy:
        raise InvalidIR("expected a checked product and WMMA policy")
    MatrixType.from_dtype(product.operand_dtype)
    for rectangle in policy.rectangles(block):
        grid = Grid(product, rectangle, policy.traversal, max_blocks, policy.producers)
        left = Binding(grid, Role.A)
        right = Binding(grid, Role.B)
        for mode in policy.modes():
            yield Candidate.make(Allocation.create(left, right, mode, policy.slots))


def search(product: Contraction, block: int, policy: WarpPolicy = WarpPolicy(), *,
           max_blocks: int = 32, max_work: int = (1 << 63) - 1) -> Search:
    integer(max_work, "WMMA work budget", 0, (1 << 63) - 1)
    trials = []
    best = None
    for candidate in candidates(product, block, policy, max_blocks=max_blocks):
        reason = candidate.rejected(policy, max_work)
        trials.append(Trial.summarize(candidate, reason))
        if reason is None and (best is None or candidate.rank < best.rank):
            best = candidate
    if best is None:
        failures = ", ".join(sorted({trial.rejection for trial in trials}))
        raise CapacityError(f"{product.operation.name}: all WMMA candidates exceed {failures}")
    return Search(best, tuple(trials))
