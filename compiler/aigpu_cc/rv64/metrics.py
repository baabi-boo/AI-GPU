# SPDX-License-Identifier: Apache-2.0
"""Decode and check SimX counters, command processor events and device completions."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import IntEnum
from struct import Struct

from ..ir import InvalidIR
from ..fold import Task as FoldTask
from ..moe import Router, Task as ExpertTask
from ..norm import Output as NormOutput, Task as NormTask
from ..sparse import Task as SparseTask
from ..wgmma import Task as GroupTask
from ..mx.routes import Task as ScaledTask
from ..simt import Task
from ..tile.routes import ThreadItem
from .elf import Image
from .plan import CORES, ISSUE_WIDTH, LANES, LOCAL_BYTES, MAGIC, VERSION, WARPS, Plan


_HEADER = Struct("<8I3Q")
_PC = Struct("<Q")
_BATCH = Struct("<II4Q")
_COUNTERS = Struct("<QQ")
_COMPLETION = Struct("<4I")
# RV64IMAFD, L2, LMEM, TCU, DXA and MUFU. See the public vx_device_query ABI.
_REQUIRED = sum(1 << i for i in (0, 3, 5, 8, 12, 34, 36, 41, 42, 44))
_GRAPHICS = sum(1 << i for i in (38, 39, 40, 43))


class Fault(IntEnum):
    NONE = 0
    INTEGER_OVERFLOW = 1
    DIVISION_BY_ZERO = 2
    INDEX_BOUNDS = 3
    INVALID_SCALE = 4
    NONFINITE_CAST = 5
    UNORDERED = 6
    INVALID_PACKING = 7


@dataclass(frozen=True, slots=True)
class DeviceFault:
    stage: int
    name: str
    item: int
    thread: int
    code: Fault

    def describe(self) -> dict:
        return {**asdict(self), "code": self.code.name}

    def cooperative_item(self, plan: Plan) -> (
        ThreadItem | Task | ScaledTask | GroupTask | NormTask | ExpertTask | SparseTask | FoldTask | None
    ):
        """Identify possible stores, without attributing the fault to one register."""
        if not 1 <= self.stage <= len(plan.stages):
            raise InvalidIR("device fault stage outside the current module")
        stage = plan.stages[self.stage - 1]
        if stage.operation.name != self.name:
            raise InvalidIR("device fault names a different stage")
        if stage.scan is not None:
            packet = stage.scan.grid.task(self.item)
            if (self.code != Fault.INTEGER_OVERFLOW or not stage.operation.type.dtype.integral
                    or packet.thread != self.thread or not packet.count):
                raise InvalidIR("unexpected cooperative scan fault or worker")
            return packet
        if stage.fold is not None:
            p = stage.fold.problem
            task = stage.fold.grid.task(self.item)
            if task.thread != self.thread or not task.count:
                raise InvalidIR("reduction fault attributed to an idle or different worker")
            if self.code == Fault.INTEGER_OVERFLOW and task.leader and p.checked_store:
                return task
            if self.code == Fault.UNORDERED and p.kind == "topk_indices" and p.source.dtype.floating:
                return task
            raise InvalidIR("unexpected fault for reduction worker")
        if stage.conv is not None:
            program = stage.conv
            task = program.task(self.item)
            if task.grid_thread != self.thread:
                raise InvalidIR("convolution fault names a different worker")
            if program.grid.kind.input.floating:
                if self.code == Fault.NONFINITE_CAST and program.may_read(task):
                    return task
            elif self.code == Fault.INTEGER_OVERFLOW and program.problem.bias and task.destinations:
                return task
            raise InvalidIR("convolution fault is inconsistent with this worker's assignments")
        if stage.sparse is not None:
            program = stage.sparse
            task = program.grid.task(self.item)
            if task.thread != self.thread:
                raise InvalidIR("sparse fault names a different worker")
            if self.code == Fault.INVALID_PACKING and program.storage.check_fault(task):
                return task
            if (self.code == Fault.INTEGER_OVERFLOW and program.problem.kind.input.integral
                    and program.problem.bias and task.destinations):
                return task
            raise InvalidIR("sparse fault does not correspond to this worker's tasks")
        if stage.moe is not None:
            task = stage.moe.grid.task(self.item)
            if not task.selects or self.item % stage.threads != self.thread:
                raise InvalidIR("expert fault attributed to a non-routing thread")
            p = stage.moe.problem
            permitted = {Fault.INDEX_BOUNDS} if p.router == Router.EXTERNAL else {Fault.UNORDERED}
            if p.mapped:
                permitted.add(Fault.INDEX_BOUNDS)
            if self.code not in permitted:
                raise InvalidIR("unexpected fault for expert routing mode")
            return task
        if stage.norm is not None:
            grid = stage.norm.grid
            item = grid.task(self.item)
            if item.row is None or item.block*grid.block+item.thread != self.thread:
                raise InvalidIR("normalization fault attributed to an inactive or different thread")
            p = grid.problem
            if p.output is NormOutput.FLOAT or self.code not in (Fault.INVALID_SCALE, Fault.NONFINITE_CAST):
                raise InvalidIR("unexpected fault for a normalization epilogue")
            if p.output is NormOutput.INTEGER and not item.count:
                raise InvalidIR("normalization thread has no quantization work")
            if p.output.packed:
                if not item.group_count:
                    raise InvalidIR("normalization warp has no pack groups")
                group = grid.group(item.row, item.first_group)
                # A warp beginning on a short final group may reach
                # another whole group on its next line. If two visits
                # land on tails, the warp stride repeats that residue.
                if item.group_count > 1 and group.features < p.blocks.format.group:
                    group = grid.group(item.row, item.first_group+p.warps)
                if (item.lane >= group.size and
                        (p.output is NormOutput.FIXED or item.lane >= group.features)):
                    raise InvalidIR("normalization lane has no packing work")
                if p.output is NormOutput.DYNAMIC and self.code == Fault.INVALID_SCALE:
                    raise InvalidIR("a computed normalization scale cannot be invalid")
            return item
        if stage.mx is not None:
            item = ScaledTask.decode(stage.mx, self.item)
            if item.grid_thread != self.thread:
                raise InvalidIR("MX fault attributed to the wrong grid thread")
            if self.code not in (Fault.INVALID_PACKING, Fault.INVALID_SCALE, Fault.NONFINITE_CAST):
                raise InvalidIR("unexpected fault for a scaled product")
            if self.code == Fault.INVALID_PACKING and not stage.mx.product.dot.lhs.padding:
                raise InvalidIR("MX product does not contain partial bytes")
            return item
        if stage.wmma is not None or stage.wgmma is not None:
            matrix = stage.wmma or stage.wgmma
            item = matrix.grid.task(self.item)
            product = matrix.product
        elif stage.tile is not None:
            item = ThreadItem.decode(stage.tile, self.item)
            product = stage.tile.product
        else:
            return None
        if item.grid_thread != self.thread:
            raise InvalidIR("cooperative fault attributed to the wrong grid thread")
        if not item.destinations:
            raise InvalidIR("fully masked cooperative thread reported a fault")
        # TensorIR bounds every integer reduction before tiling. Only
        # adding the optional i32 bias can overflow the declared result.
        if (self.code != Fault.INTEGER_OVERFLOW or not product.accumulator.integral
                or product.bias is None):
            raise InvalidIR("unexpected fault for the cooperative product signature")
        return item


@dataclass(frozen=True, slots=True)
class Progress:
    threads: int
    active: int
    items: int
    failures: int
    first_fault: DeviceFault | None

    def describe(self) -> dict:
        record = asdict(self)
        if self.first_fault:
            record["first_fault"] = self.first_fault.describe()
        return record


def completion_bytes(plan: Plan) -> int:
    return _COMPLETION.size * plan.completions


def decode_progress(plan: Plan, raw: bytes) -> Progress:
    if type(raw) is not bytes or len(raw) != completion_bytes(plan):
        raise InvalidIR("unexpected completion buffer length")
    records = _COMPLETION.iter_unpack(raw)
    active = items = failures = 0
    first_fault = None
    for stage in plan.stages:
        for thread in range(stage.threads):
            ordinal, number, position, work = next(records)
            if ordinal != stage.ordinal or work != stage.thread_work(thread):
                raise InvalidIR(f"incomplete {stage.symbol} at logical thread {thread}")
            if work:
                active += 1
                items += work
            if number == Fault.NONE:
                if position:
                    raise InvalidIR(f"{stage.symbol}: success contains an error location")
                continue
            try:
                code = Fault(number)
            except ValueError as exc:
                raise InvalidIR(f"{stage.symbol}: unknown device fault {number}") from exc
            if code == Fault.INVALID_PACKING and stage.operation.kind not in (
                    "block_dequantize", "dot_scaled", "dot_sparse"):
                raise InvalidIR(f"{stage.symbol}: unexpected packed operand fault")
            if stage.flash is not None:
                raise InvalidIR(f"{stage.symbol}: online attention cannot report a scalar conversion fault")
            if position >= stage.items or position % stage.threads != thread:
                raise InvalidIR(f"{stage.symbol}: inconsistent device fault location")
            fault = DeviceFault(ordinal, stage.operation.name, position, thread, code)
            if (stage.tile or stage.warp_program or stage.mx or stage.wgmma
                    or stage.norm or stage.moe or stage.sparse or stage.fold or stage.scan):
                fault.cooperative_item(plan)
            failures += 1
            if first_fault is None:
                first_fault = fault
    return Progress(plan.completions, active, items, failures, first_fault)


@dataclass(frozen=True, slots=True)
class Capabilities:
    cores: int
    warps: int
    lanes: int
    issue_width: int
    local_bytes: int
    global_bytes: int
    isa: int

    def check(self, plan: Plan):
        if (self.cores, self.warps, self.lanes, self.issue_width) != (CORES, WARPS, LANES, ISSUE_WIDTH):
            raise InvalidIR("unexpected SimX topology")
        if self.local_bytes != LOCAL_BYTES:
            raise InvalidIR("unexpected local memory capacity")
        minimum = plan.scheduled.plan.nbytes + completion_bytes(plan)
        if self.global_bytes < minimum:
            raise InvalidIR("insufficient global memory capacity")
        xlen = 1 << (((self.isa >> 30) & 3) + 4)
        if xlen != 64 or self.isa & _REQUIRED != _REQUIRED or self.isa & _GRAPHICS:
            raise InvalidIR("unexpected RV64 ISA capabilities")


@dataclass(frozen=True, slots=True)
class Counters:
    mcycle: int
    minstret: int

    def difference(self, earlier: Counters) -> Counters:
        if self.mcycle < earlier.mcycle or self.minstret < earlier.minstret:
            raise InvalidIR("SimX base counters decreased across a submission fence")
        return Counters(self.mcycle - earlier.mcycle, self.minstret - earlier.minstret)


@dataclass(frozen=True, slots=True)
class Event:
    queued_ns: int
    submit_ns: int
    start_ns: int
    end_ns: int

    def __post_init__(self):
        if not 0 < self.queued_ns <= self.submit_ns <= self.start_ns <= self.end_ns:
            raise InvalidIR("invalid queue event timestamps")


@dataclass(frozen=True, slots=True)
class Batch:
    first: int
    count: int
    event: Event
    cumulative: tuple[Counters, ...]
    delta: tuple[Counters, ...]

    @property
    def instructions(self) -> int:
        return sum(c.minstret for c in self.delta)

    @property
    def max_cycles(self) -> int:
        return max(c.mcycle for c in self.delta)

    def describe(self) -> dict:
        return {**asdict(self), "sum_minstret_delta": self.instructions,
                "max_mcycle_delta": self.max_cycles}


@dataclass(frozen=True, slots=True)
class Metrics:
    capabilities: Capabilities
    pcs: tuple[int, ...]
    batches: tuple[Batch, ...]

    def describe(self) -> dict:
        return {
            "counter_source": "simx.base",
            "timestamp_source": "vx_event_get_profiling",
            "capabilities": asdict(self.capabilities),
            "pcs": list(self.pcs),
            "batches": [batch.describe() for batch in self.batches],
            "sum_minstret": sum(batch.instructions for batch in self.batches),
            "max_core_mcycle": max(c.mcycle for c in self.batches[-1].cumulative),
        }


def metrics_bytes(plan: Plan) -> int:
    batches = len(plan.batches) * (_BATCH.size + CORES * _COUNTERS.size)
    return _HEADER.size + _PC.size * len(plan.stages) + batches


def decode_metrics(plan: Plan, image: Image, raw: bytes) -> Metrics:
    """Read cumulative counters at successive fences, retaining raw event clock units."""
    if type(raw) is not bytes or len(raw) != metrics_bytes(plan):
        raise InvalidIR("unexpected SimX metrics length")
    offset = 0

    def take(record: Struct):
        nonlocal offset
        values = record.unpack_from(raw, offset)
        offset += record.size
        return values

    magic, version, launches, groups, *caps = take(_HEADER)
    if (magic, version, launches, groups) != (MAGIC, VERSION, len(plan.stages), len(plan.batches)):
        raise InvalidIR("unexpected SimX metrics header")
    capabilities = Capabilities(*caps)
    capabilities.check(plan)
    pcs = tuple(take(_PC)[0] for _ in plan.stages)
    if pcs != image.entry_points:
        raise InvalidIR("launch PC differs from checked module entry point")
    previous = (Counters(0, 0),) * CORES
    end_ns = 0
    batches = []
    for stages in plan.batches:
        start, count, *timestamps = take(_BATCH)
        if start != stages[0].ordinal or count != len(stages):
            raise InvalidIR("submission spans unexpected stages")
        event = Event(*timestamps)
        if end_ns > event.queued_ns:
            raise InvalidIR("overlapping submissions despite serial fences")
        end_ns = event.end_ns
        counters = tuple(Counters(*take(_COUNTERS)) for _ in range(CORES))
        delta = tuple(now.difference(last) for now, last in zip(counters, previous))
        batch = Batch(start, count, event, counters, delta)
        if not batch.instructions or not batch.max_cycles:
            raise InvalidIR("no simulator work in a submitted batch")
        previous = counters
        batches.append(batch)
    return Metrics(capabilities, pcs, tuple(batches))
