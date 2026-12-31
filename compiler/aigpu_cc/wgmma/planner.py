# SPDX-License-Identifier: Apache-2.0
"""Resource-admitted search across register counts, descriptors and staging layouts."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from itertools import product as cartesian

from ..ir import InvalidIR
from ..ir.types import integer
from ..passes import CapacityError
from ..rv64x.matrix import LANES, MatrixType, Role
from ..tile.block import WARPS, Traversal, ceil_div
from ..tile.contraction import Contraction
from ..tile.planner import COMPUTE_CORES, MAX_THREAD_ITEMS
from ..tile.shared import LOCAL_LIMIT
from .fetch import Demand, Fetch
from .grid import Grid
from .instruction import Instruction, Source, width
from .pipeline import Pipeline
from .storage import Binding, Storage


@dataclass(frozen=True, slots=True)
class Policy:
    accumulators: int | None = None
    left: Source | None = None
    right: Source | None = None
    traversal: Traversal = Traversal()
    slots: int = 1
    producers: int = 0
    shared_limit: int = LOCAL_LIMIT
    min_resident: int = 1
    max_fixed_fprs: int = 32

    def __post_init__(self):
        if self.accumulators is not None:
            width(self.accumulators)
        for name in ("left", "right"):
            selected = getattr(self, name)
            if selected is not None:
                try:
                    object.__setattr__(self, name, Source(selected))
                except (TypeError, ValueError) as exc:
                    raise InvalidIR(f"unknown WGMMA {name} layout") from exc
        if self.right is Source.REGISTER:
            raise InvalidIR("WGMMA requires an LMEM descriptor for B")
        if self.left is Source.REGISTER and self.accumulators == 32:
            raise InvalidIR("WGMMA RS supports up to 16 accumulators")
        if type(self.traversal) is not Traversal:
            raise InvalidIR("expected a WGMMA tile traversal")
        integer(self.slots, "WGMMA ring slots", 1, 4)
        integer(self.producers, "WGMMA producer warps", 0, WARPS-1)
        integer(self.shared_limit, "WGMMA local memory budget", 0, LOCAL_LIMIT)
        integer(self.min_resident, "minimum WGMMA blocks per core", 1, WARPS)
        integer(self.max_fixed_fprs, "WGMMA fixed FPR budget", 1, 32)

    @classmethod
    def parse(cls, data: dict):
        if type(data) is not dict or set(data) != {field.name for field in fields(cls)}:
            raise InvalidIR("invalid WGMMA policy")
        values = dict(data)
        record = values["traversal"]
        if type(record) is not dict or set(record) != {field.name for field in fields(Traversal)}:
            raise InvalidIR("invalid WGMMA traversal")
        values["traversal"] = Traversal(**record)
        return cls(**values)

    def consumers(self, block: int):
        if integer(block, "WGMMA CTA width", LANES, WARPS*LANES) % LANES:
            raise InvalidIR("WGMMA requires complete warps")
        count = block//LANES - self.producers
        if count < 1:
            raise InvalidIR("a WGMMA CTA needs at least one consumer warp")
        return count

    def layouts(self):
        counts = (self.accumulators,) if self.accumulators else (8, 16, 32)
        a_modes = (self.left,) if self.left else tuple(Source)
        b_modes = (self.right,) if self.right else (Source.BLOCK, Source.LINEAR)
        for count, left, right in cartesian(counts, a_modes, b_modes):
            if count != 32 or left is not Source.REGISTER:
                yield count, left, right


@dataclass(frozen=True, slots=True)
class Cost:
    """Per-product logical traffic, padded work and steady-state scheduling terms."""

    local_bytes: int
    resident: int
    waves: int
    packed_words: int
    masked_scalars: int
    input_bytes: int
    bias_bytes: int
    output_bytes: int
    global_reads: int
    local_stores: int
    copy_groups: int
    bank_passes: int
    critical_copy: int
    descriptor_words: int
    fences: int
    issues: int
    micro_ops: int
    fixed_fprs: int
    work: int
    refills: Demand

    @classmethod
    def compute(cls, schedule: Pipeline):
        storage = schedule.storage
        grid = storage.grid
        p = grid.product
        resident = min(WARPS//grid.warps, LOCAL_LIMIT//storage.local_bytes)
        active = min(grid.blocks, COMPUTE_CORES*resident)
        if active == 0:
            raise CapacityError("WGMMA cannot place one CTA on the tile")
        words = storage.left.copies + storage.right.copies
        values = storage.left.elements + storage.right.elements
        padded = words*grid.kind.packing
        output = p.operation.type
        operand_bytes = storage.left.packed_bytes + storage.right.packed_bytes
        bias = output.nbytes if p.bias else 0
        stores = sum(panel.copies for panel in storage.staged)
        reads = storage.left.requests + storage.right.requests + (output.numel if bias else 0)
        descriptors = sum(panel.readers*panel.copies for panel in storage.staged)
        groups = sum(panel.service.writes for panel in storage.staged)
        grants = sum(panel.service.grants for panel in storage.staged)
        return cls(
            local_bytes=storage.local_bytes,
            resident=resident,
            waves=ceil_div(grid.tiles, active),
            packed_words=words,
            masked_scalars=padded-values,
            input_bytes=operand_bytes,
            bias_bytes=bias,
            output_bytes=output.nbytes,
            global_reads=reads,
            local_stores=stores,
            copy_groups=groups*grid.steps,
            bank_passes=grants*grid.steps,
            critical_copy=storage.workers.critical_copy*grid.steps,
            descriptor_words=descriptors,
            fences=schedule.barriers*grid.tiles,
            issues=grid.issues,
            micro_ops=grid.issues*2*grid.width,
            fixed_fprs=grid.instruction.fixed_fprs,
            work=grid.macs+padded+output.numel,
            refills=Demand.account(storage),
        )

    def terms(self):
        """Dimensionless ranking model for a tile with two issue slots."""
        fetches = 6*ceil_div(self.global_reads, LANES)
        outputs = 4*ceil_div(self.output_bytes//4, LANES)
        local = self.bank_passes + self.refills.estimate(min(2, self.refills.consumers))
        setup = self.critical_copy + ceil_div(self.packed_words, LANES)
        control = self.fences*8 + self.issues
        # Leaving no free FPRs around the issue makes scalar bias, address
        # conversion and epilogue temporaries compete with the full tile.
        pressure = max(0, self.fixed_fprs-24)*self.issues
        base = fetches + outputs + local + setup + control + pressure + self.micro_ops
        return {
            "global": fetches+outputs,
            "local": local,
            "setup": setup,
            "control": control,
            "pressure": pressure,
            "compute": self.micro_ops,
            "wave_overhead": ceil_div(base*self.waves, self.issues),
        }

    @property
    def score(self):
        return sum(self.terms().values())

    def describe(self):
        return {**asdict(self), "refills": self.refills.describe(), "terms": self.terms(), "score": self.score}


@dataclass(frozen=True, slots=True)
class Trial:
    accumulators: int
    left: Source
    right: Source
    score: int | None
    local_bytes: int
    resident: int
    work: int
    fixed_fprs: int
    rejection: str | None

    @property
    def rank(self):
        if self.rejection is not None or self.score is None:
            raise InvalidIR("a rejected WGMMA trial cannot be ranked")
        return (self.score, self.local_bytes, self.fixed_fprs, self.accumulators,
                self.left.value, self.right.value)

    @classmethod
    def measure(cls, schedule: Pipeline, cost: Cost, policy: Policy, max_work: int):
        storage = schedule.storage
        grid = storage.grid
        rejection = None
        if grid.items > MAX_THREAD_ITEMS:
            rejection = "work item count"
        elif cost.work > max_work:
            rejection = "work budget"
        elif cost.fixed_fprs > policy.max_fixed_fprs:
            rejection = "fixed register budget"
        elif cost.local_bytes > policy.shared_limit:
            rejection = "local memory budget"
        elif cost.resident < policy.min_resident:
            rejection = "minimum occupancy"
        return cls(grid.width, storage.left.layout, storage.right.layout, cost.score,
                   storage.local_bytes, cost.resident, cost.work, cost.fixed_fprs, rejection)


@dataclass(frozen=True, slots=True)
class Program:
    pipeline: Pipeline
    cost: Cost
    trials: tuple[Trial, ...]

    def __post_init__(self):
        if type(self.pipeline) is not Pipeline or type(self.cost) is not Cost:
            raise InvalidIR("expected a WGMMA pipeline and cost")
        self.grid.verify()
        self.storage.verify()
        self.pipeline.verify()
        for warp in self.storage.workers.consumers.warps:
            Fetch(self.storage, 0, warp).verify()
        if self.cost != Cost.compute(self.pipeline):
            raise InvalidIR("WGMMA cost differs from its pipeline")
        if type(self.trials) is not tuple or any(type(t) is not Trial for t in self.trials):
            raise InvalidIR("invalid WGMMA trial record")
        expected = Trial.measure(self.pipeline, self.cost, Policy(), (1 << 63)-1)
        legal = [trial for trial in self.trials if trial.rejection is None]
        if not legal or min(legal, key=lambda t: t.rank) != expected:
            raise InvalidIR("WGMMA schedule is inconsistent with selection")

    @property
    def storage(self):
        return self.pipeline.storage

    @property
    def grid(self):
        return self.storage.grid

    @property
    def instruction(self):
        return self.grid.instruction

    @property
    def product(self):
        return self.grid.product

    def describe(self):
        return {
            "product": self.product.describe(),
            "instruction": self.instruction.describe(),
            "grid": self.grid.describe(),
            "storage": self.storage.describe(),
            "pipeline": self.pipeline.describe(),
            "cost": self.cost.describe(),
            "trials": [asdict(trial) for trial in self.trials],
        }


def lower(product: Contraction, block: int, policy: Policy = Policy(), *,
          max_blocks: int = 32, max_work: int = (1 << 63)-1):
    if type(product) is not Contraction or type(policy) is not Policy:
        raise InvalidIR("expected a dense contraction and WGMMA policy")
    integer(max_work, "WGMMA work bound", 0, (1 << 63)-1)
    kind = MatrixType.from_dtype(product.operand_dtype)
    consumers = policy.consumers(block)
    trials = []
    best = None
    for count, left, right in policy.layouts():
        instruction = Instruction(kind, count, left is Source.REGISTER)
        grid = Grid(product, instruction, consumers, policy.producers, policy.traversal, max_blocks)
        a = Binding(grid, Role.A, left)
        b = Binding(grid, Role.B, right)
        if policy.producers > (a.local_bytes+b.local_bytes)//(4*LANES):
            trials.append(Trial(count, left, right, None, (a.local_bytes + b.local_bytes)*policy.slots,
                                0, 0, instruction.fixed_fprs, "idle producer warps"))
            continue
        ring = Storage(grid, a, b, policy.slots)
        schedule = Pipeline.create(ring)
        cost = Cost.compute(schedule)
        trial = Trial.measure(schedule, cost, policy, max_work)
        trials.append(trial)
        if trial.rejection is None and (best is None or trial.rank < best[0]):
            best = (trial.rank, schedule, cost)
    if best is None:
        reasons = ", ".join(sorted({trial.rejection for trial in trials}))
        raise CapacityError(f"{product.operation.name}: no WGMMA variant meets {reasons}")
    return Program(best[1], best[2], tuple(trials))
