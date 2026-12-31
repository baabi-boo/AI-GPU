# SPDX-License-Identifier: Apache-2.0
"""Admit scaled warp programs against CTA, LMEM, issue and completion budgets."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..ir import InvalidIR
from ..ir.types import integer
from ..passes import CapacityError
from ..rv64x.matrix import LANES, Role, WORDS
from ..simt.grid import Rectangle
from ..simt.placement import Staging
from ..simt.planner import WarpPolicy
from ..tile.block import WARPS, ceil_div
from ..tile.planner import COMPUTE_CORES, MAX_THREAD_ITEMS
from ..tile.shared import LOCAL_LIMIT
from .grid import Grid
from .instruction import METADATA_BYTES
from .pipeline import Pipeline
from .problem import Problem
from .storage import Panel, Storage


@dataclass(frozen=True, slots=True)
class Traffic:
    """Algorithmic traffic per operand before coalescing, cache and ISA optimization."""

    source_value_bytes: int
    source_value_requests: int
    source_scale_bytes: int
    validation_scale_bytes: int
    masked_value_bytes: int
    local_metadata_bytes: int
    local_value_bytes: int
    metadata_loads: int
    local_writes: int
    local_reads: int
    bank_replays: int

    @classmethod
    def estimate(cls, panel: Panel):
        grid = panel.grid
        total = grid.depth.count * grid.tiles
        source = panel.source
        visits = grid.columns.count if panel.role is Role.A else grid.rows.count
        valid_lines = visits * grid.product.batches * source.lines
        repeat = 1 if panel.staged else panel.reuse
        values = valid_lines * source.blocks.width * repeat
        words = valid_lines * ceil_div(source.blocks.width, 4) * repeat
        padded = total * panel.lines * WORDS * 4 * repeat
        reads = grid.issued * LANES * WORDS if panel.staged else 0
        return cls(
            source_value_bytes=values,
            source_value_requests=words if source.whole_words else values,
            source_scale_bytes=valid_lines*source.blocks.groups,
            validation_scale_bytes=words,
            masked_value_bytes=padded-values,
            local_metadata_bytes=total*panel.metadata_words*4,
            local_value_bytes=total*panel.data_words*4,
            metadata_loads=grid.issued,
            local_writes=total*panel.copies,
            local_reads=reads + grid.issued*METADATA_BYTES//4,
            # Every metadata pack writes eight consecutive 32-bit
            # addresses on the tile's 64-bit banks, requiring two grants.
            bank_replays=total*(panel.groups + (panel.placement.total.replays if panel.staged else 0)),
        )

    @property
    def input_bytes(self):
        return self.source_value_bytes + self.source_scale_bytes + self.validation_scale_bytes

    @property
    def requests(self):
        return self.source_value_requests + self.source_scale_bytes + self.validation_scale_bytes

    @property
    def local_groups(self):
        return ceil_div(self.local_reads + self.local_writes, LANES)

    def describe(self):
        return {**asdict(self), "input_bytes": self.input_bytes, "requests": self.requests}


@dataclass(frozen=True, slots=True)
class Cost:
    left: Traffic
    right: Traffic
    local_bytes: int
    resident: int
    waves: int
    barriers: int
    critical_pack_groups: int
    issued: int
    work: int
    outputs: int

    @classmethod
    def compute(cls, pipeline: Pipeline):
        placement = pipeline.storage
        grid = placement.grid
        local = placement.local_bytes
        resident = min(WARPS // grid.warps, LOCAL_LIMIT // local)
        active = min(grid.blocks, COMPUTE_CORES*resident)
        if not active:
            raise CapacityError("an MX block cannot reside on one core")
        left, right = (Traffic.estimate(panel) for panel in placement.panels)
        packed_bytes = sum(t.source_value_bytes + t.masked_value_bytes for t in (left, right))
        values = packed_bytes * (8 // grid.product.instruction.format.bits)
        metadata = left.local_metadata_bytes + right.local_metadata_bytes
        outputs = grid.product.operation.type.numel
        critical = grid.tiles * grid.depth.count * placement.assignment.selected.critical
        return cls(left, right, local, resident, ceil_div(grid.tiles, active),
                   grid.tiles * pipeline.barriers, critical, grid.issued,
                   grid.products + values + metadata + outputs, outputs)

    @property
    def input_bytes(self):
        return self.left.input_bytes + self.right.input_bytes

    @property
    def output_bytes(self):
        return self.outputs * 4

    @property
    def local_requests(self):
        return sum(t.local_groups+t.bank_replays for t in (self.left, self.right))

    @property
    def global_requests(self):
        return self.left.requests + self.right.requests + self.outputs

    @property
    def score(self):
        """Dimensionless ranking estimate. Prefer reuse, full matrices and fewer waves."""
        transfers = 6*ceil_div(self.global_requests, LANES)
        synchronization = 8*self.barriers + self.critical_pack_groups
        contraction = self.issued*32
        base = transfers + 2*self.local_requests + synchronization + contraction
        return base + ceil_div(base*self.waves, self.issued)

    def describe(self):
        return {
            **asdict(self),
            "left": self.left.describe(),
            "right": self.right.describe(),
            "input_bytes": self.input_bytes,
            "output_bytes": self.output_bytes,
            "global_requests": self.global_requests,
            "local_groups_with_replays": self.local_requests,
            "score": self.score,
        }


@dataclass(frozen=True, slots=True)
class Trial:
    rectangle: Rectangle
    staging: Staging
    work: int
    local_bytes: int
    resident: int
    score: int
    rejection: str | None

    @property
    def rank(self):
        return self.score, self.local_bytes, self.rectangle.rows, self.staging.value

    @classmethod
    def evaluate(cls, pipeline: Pipeline, policy: WarpPolicy, cost: Cost, max_work: int):
        storage = pipeline.storage
        grid = storage.grid
        message = None
        if cost.work > max_work:
            message = "work budget"
        elif grid.items > MAX_THREAD_ITEMS:
            message = "thread item count"
        elif cost.local_bytes > policy.shared_limit:
            message = "local memory budget"
        elif cost.resident < policy.min_resident:
            message = "minimum occupancy"
        return cls(grid.rectangle, storage.staging, cost.work, cost.local_bytes,
                   cost.resident, cost.score, message)


@dataclass(frozen=True, slots=True)
class Program:
    pipeline: Pipeline
    cost: Cost
    trials: tuple[Trial, ...]

    def __post_init__(self):
        if type(self.pipeline) is not Pipeline or type(self.cost) is not Cost:
            raise InvalidIR("expected a checked MX pipeline and cost")
        if type(self.trials) is not tuple or not self.trials or any(type(t) is not Trial for t in self.trials):
            raise InvalidIR("missing MX search history")
        self.pipeline.verify()
        self.storage.verify()
        if self.cost != Cost.compute(self.pipeline):
            raise InvalidIR("MX schedule cost does not match its pipeline")
        legal = [trial for trial in self.trials if trial.rejection is None]
        if not legal:
            raise InvalidIR("MX selection contains no legal trial")
        chosen = min(legal, key=lambda t: t.rank)
        expected = Trial.evaluate(self.pipeline, WarpPolicy(), self.cost, (1 << 63)-1)
        if chosen != expected:
            raise InvalidIR("MX program is not the selected candidate")

    @property
    def storage(self):
        return self.pipeline.storage

    @property
    def grid(self):
        return self.storage.grid

    @property
    def product(self):
        return self.grid.product

    @property
    def instruction(self):
        return self.product.instruction

    def describe(self):
        return {
            "product": self.product.describe(),
            "grid": self.grid.describe(),
            "storage": self.storage.describe(),
            "pipeline": self.pipeline.describe(),
            "cost": self.cost.describe(),
            "trials": [asdict(item) for item in self.trials],
        }


def lower(product: Problem, block: int, policy: WarpPolicy = WarpPolicy(), *,
          max_blocks: int = 32, max_work: int = (1 << 63)-1):
    if type(product) is not Problem or type(policy) is not WarpPolicy:
        raise InvalidIR("expected an MX problem and warp policy")
    integer(max_work, "MX work budget", 0, (1 << 63)-1)
    best = None
    trials = []
    for shape in policy.rectangles(block):
        grid = Grid(product, shape, policy.traversal, max_blocks, policy.producers)
        for staging in policy.modes():
            schedule = Pipeline.create(Storage(grid, staging, policy.slots))
            cost = Cost.compute(schedule)
            trial = Trial.evaluate(schedule, policy, cost, max_work)
            trials.append(trial)
            if trial.rejection is None and (best is None or trial.rank < best[0]):
                best = (trial.rank, schedule, cost)
    if best is None:
        reasons = ", ".join(sorted({trial.rejection for trial in trials}))
        raise CapacityError(f"{product.operation.name}: all MX candidates exceed {reasons}")
    return Program(best[1], best[2], tuple(trials))
