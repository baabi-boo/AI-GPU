# SPDX-License-Identifier: Apache-2.0
"""Checked tensor command plans for the software driver's page-limited queues."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace

from .._base import DriverError, checked, number
from ..device import Lease, Runtime
from ..host import Bridge
from ..program import Budget, Instruction, PacketLimits
from .geometry import Geometry
from .spans import Limits
from .tensor import Tensor


@dataclass(frozen=True, slots=True)
class CopyLimits:
    """Whole-plan limits. PacketLimits.commands applies across both legs of a staged move."""

    packet: PacketLimits = PacketLimits()
    batch: int = 256
    boxes: int = 4096
    programs: int = 4096
    tensor: Limits = Limits()

    def __post_init__(self):
        options = checked(self.packet, PacketLimits)._record()
        object.__setattr__(self, "packet", PacketLimits(options.pages, options.bytes, options.commands))
        object.__setattr__(self, "batch", number(self.batch, "batch", 256, 1))
        object.__setattr__(self, "boxes", number(self.boxes, "boxes", 4096, 1))
        object.__setattr__(self, "programs", number(self.programs, "programs", 4096, 1))
        checked(self.tensor, Limits)


@dataclass(frozen=True, slots=True)
class CopyCost:
    """Wire payload includes both legs if the caller supplies scratch space."""

    lane: int
    logical_bytes: int
    legs: int
    boxes: int
    programs: int
    packets: int
    payload_bytes: int
    wire_bytes: int
    page_references: int
    peak_pages: int
    reverse: int


@dataclass(frozen=True, slots=True)
class CopyReceipt:
    """Backend counters through the last complete or failed submission."""

    boxes: int = 0
    programs: int = 0
    retired: int = 0
    faults: int = 0
    read_bytes: int = 0
    written_bytes: int = 0

    def _extend(self, info):
        return CopyReceipt(self.boxes + int(info.status == 0), self.programs + info.complete,
                           self.retired + info.retired, self.faults + info.service_count,
                           self.read_bytes + info.read_bytes, self.written_bytes + info.written_bytes)


class CopyError(DriverError):
    """The partial receipt includes retired packets in the failed box, if any."""

    def __init__(self, cause, receipt, lane):
        self.receipt = receipt
        self.lane = lane
        super().__init__(cause.operation, cause.status, cause.detail, cause.progress)


def _overlap(destination, source):
    """Do the bounding intervals intersect in a common physical allocation?"""
    dst, src = destination.layout, source.layout
    with destination.storage() as out, source.storage() as inp:
        with out.slice(dst.bounds[0], dst.span) as a, inp.slice(src.bounds[0], src.span) as b:
            return a.overlaps(b)


def _geometry(destination, source, limits):
    # Blit requires disjoint enclosing intervals. Interleaved but
    # disjoint views on a common storage use explicit linear copies.
    crossing = _overlap(destination, source)
    geometry = Geometry(destination.layout, source.layout, max_boxes=limits.boxes, linear_only=crossing)
    if crossing and not geometry.linear and destination.overlaps(source, limits=limits.tensor):
        raise ValueError("overlapping strided copy requires disjoint scratch storage")
    return geometry


def _operands(lease, destination, source, scratch, limits):
    for tensor in (destination, source) if scratch is None else (destination, source, scratch):
        limits.tensor.admit(tensor.layout)
        with tensor.storage() as storage:
            if not lease.owns(storage):
                raise ValueError("tensor copy crosses lease boundaries")
            if storage.info.address is None:
                raise ValueError("queue copy requires mapped storage")
    if not destination.writable(limits=limits.tensor):
        raise ValueError("copy destination must have distinct writable elements")
    if scratch is None:
        return ((destination, source),)
    if not scratch.writable(limits=limits.tensor) or not scratch.layout.contiguous:
        raise ValueError("copy scratch must be writable and contiguous")
    if _overlap(destination, scratch) or _overlap(source, scratch):
        raise ValueError("scratch must be disjoint from both copy operands")
    return (scratch, source), (destination, scratch)


def _move(destination, source, box, limits):
    with destination.slice(box.destination, box.dst_bytes) as dst:
        with source.slice(box.source, box.src_bytes) as src:
            if box.linear:
                instruction = Instruction.copy(dst, src)
            else:
                instruction = Instruction.blit(dst, src, box.width, box.rows, planes=box.planes,
                                               dst_row=box.dst_row, src_row=box.src_row,
                                               dst_plane=box.dst_plane, src_plane=box.src_plane)
            return instruction.plan(limits)


def _record(stack, pairs, lane, limits):
    shapes = tuple(_geometry(*pair, limits) for pair in pairs)
    if sum(g.boxes for g in shapes) > limits.boxes:
        raise ValueError("combined tensor copy exceeds box limit")
    if sum(g.runs for g in shapes) > limits.packet.commands:
        raise ValueError("combined tensor copy exceeds packet limit")
    batches = []
    programs = commands = payload = wire = references = peak = reverse = 0
    for (destination, source), geometry in zip(pairs, shapes):
        with destination.storage() as out, source.storage() as inp:
            for box in geometry:
                if commands == limits.packet.commands:
                    raise ValueError("combined tensor copy exceeds packet limit")
                packet = replace(limits.packet, commands=limits.packet.commands - commands)
                with _move(out, inp, box, packet) as move:
                    work = move.cost
                    count = (work.commands + limits.batch - 1) // limits.batch
                    if count > limits.programs - programs:
                        raise ValueError("combined tensor copy exceeds program limit")
                    batch = stack.enter_context(move.batches(lane, packets=limits.batch))
                    if work.payload_bytes != box.payload or len(batch) != count:
                        raise RuntimeError("native packetization differs from tensor geometry")
                    programs += count
                    commands += work.commands
                    payload += work.payload_bytes
                    wire += batch.cost.wire_bytes
                    references += work.page_references
                    peak = max(peak, work.peak_pages)
                    reverse += work.reverse
                    batches.append(batch)
    cost = CopyCost(lane, shapes[0].source.nbytes, len(shapes), len(batches), programs, commands,
                    payload, wire, references, peak, reverse)
    return shapes, cost, tuple(batches)


class CopyPlan:
    """Immutable packet plan owning its queue programs and all storage references.

    Each copy box is one native schedule. Calls to run() execute
    consecutive boxes in order and stop at the first failed command.
    The caller must synchronize concurrent writers to all operands.
    """

    def __init__(self, lease, destination, source, *, scratch=None, lane=None, limits=CopyLimits()):
        lease = checked(lease, Lease)
        checked(limits, CopyLimits)
        with ExitStack() as refs, ExitStack() as recording:
            hold = refs.enter_context
            owner = hold(lease.retain())
            dst = hold(checked(destination, Tensor).retain())
            src = hold(checked(source, Tensor).retain())
            temp = None if scratch is None else hold(checked(scratch, Tensor).retain())
            lanes = owner.reservation.lanes
            chosen = lanes[0] if lane is None else number(lane, "lane", 63)
            if chosen not in lanes:
                raise ValueError("lane is outside the reservation")
            pairs = _operands(owner, dst, src, temp, limits)
            self._geometry, self._cost, self._batches = _record(recording, pairs, chosen, limits)
            recording.pop_all()

    @property
    def geometry(self):
        return self._geometry

    @property
    def cost(self):
        return self._cost

    @property
    def closed(self):
        return self._batches[0].closed

    def close(self):
        for batch in self._batches:
            batch.close()

    def __enter__(self):
        if self.closed:
            raise RuntimeError("tensor copy plan is closed")
        return self

    def __exit__(self, *args):
        self.close()

    def __copy__(self):
        return self.retain()

    def retain(self):
        owner = object.__new__(type(self))
        with ExitStack() as refs:
            owner._batches = tuple(refs.enter_context(b.retain()) for b in self._batches)
            owner._geometry = self.geometry
            owner._cost = self.cost
            refs.pop_all()
        return owner

    def batches(self, box):
        """A retained native schedule for one flattened box across both legs."""
        return self._batches[number(box, "box", len(self._batches) - 1)].retain()

    def run(self, budget=None):
        """Execute synchronously. Read CopyError.receipt on failure."""
        if budget is not None:
            checked(budget, Budget)._record()
        receipt = CopyReceipt()
        with self.retain() as held:
            for batch in held._batches:
                with batch.run(budget) as report:
                    info = report.info
                    receipt = receipt._extend(info)
                    try:
                        report.check()
                    except DriverError as error:
                        lane = None
                        if info.reports:
                            with report.report(info.reports - 1) as last:
                                if last.info.lanes:
                                    lane = last.lane(0)
                        raise CopyError(error, receipt, lane) from error
        return receipt

    @contextmanager
    def commands(self, bridge, *, budget=None):
        """Borrow the ordered B2 commands for embedding into larger host graphs."""
        checked(bridge, Bridge)
        with self.retain() as held, ExitStack() as refs:
            commands = []
            for schedule in held._batches:
                for i in range(len(schedule)):
                    with schedule.program(i) as program:
                        commands.append(refs.enter_context(bridge.execute(program, budget)))
            yield tuple(commands)

    def compile(self, runtime, bridge, *, budget=None):
        """Capture one graph node per queue program and serialize all dependencies."""
        with checked(runtime, Runtime).graph() as graph, ExitStack() as refs:
            after = ()
            with self.commands(bridge, budget=budget) as commands:
                for command in commands:
                    node = refs.enter_context(graph.add(command, after=after))
                    after = (node,)
            return graph.instantiate()
