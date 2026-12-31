# SPDX-License-Identifier: Apache-2.0
"""Run a bounded model of the emitted MX CTA schedule on host tensors."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping

from ..ir import ArithmeticFault, InvalidIR, Tensor
from ..ir.types import integer
from ..rv64x.matrix import LANES, WORDS, Role
from ..simt.replay import ReplayLimits
from .fedp import checked_scale, checked_word
from .instruction import METADATA_WORDS
from .pipeline import Action, Event
from .planner import Program, Traffic
from .routes import Transfer, Window
from .warp import Capture, InputBank, Registers, Warp


@dataclass(slots=True)
class Accesses:
    values: int = 0
    scales: int = 0
    validation: int = 0
    masked: int = 0
    local_stores: int = 0
    local_loads: int = 0
    metadata_loads: int = 0

    def check(self, expected: Traffic):
        counts = Accesses(expected.source_value_bytes, expected.source_scale_bytes,
                          expected.validation_scale_bytes, expected.masked_value_bytes,
                          expected.local_writes, expected.local_reads, expected.metadata_loads)
        if self != counts:
            raise InvalidIR(f"MX replay counts differ from the planner: {self} vs {counts}")


@dataclass(frozen=True, slots=True)
class Receipt:
    left: Accesses
    right: Accesses
    matrices: int
    barriers: int
    stored: int

    def check(self, program: Program):
        self.left.check(program.cost.left)
        self.right.check(program.cost.right)
        if (self.matrices != program.grid.issued or self.barriers != program.cost.barriers
                or self.stored != program.cost.outputs):
            raise InvalidIR("MX replay differs from planned matrix, fence or result counts")

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Replay:
    output: Tensor
    receipt: Receipt


class Sources:
    """Masked source gather shared by full replay and single-result inspection."""

    def __init__(self, program: Program, operands: Mapping[str, Tensor]):
        if type(program) is not Program or not isinstance(operands, Mapping):
            raise InvalidIR("expected an MX program and tensor mapping")
        names = program.product.operation.inputs
        if set(operands) != set(names):
            raise InvalidIR("unexpected MX operand names")
        tensors = tuple(operands[name] for name in names)
        for tensor, spec in zip(tensors, program.product.inputs, strict=True):
            if type(tensor) is not Tensor or tensor.type != spec:
                raise InvalidIR("unexpected MX replay operand type")
        self.encoded = tuple(tensor.data for tensor in tensors)
        self.program = program
        self.format = program.instruction.format
        self.accesses = {Role.A: Accesses(), Role.B: Accesses()}

    def read(self, transfer: Transfer):
        role = transfer.role
        operand = self.program.product.operand(role)
        stats = self.accesses[role]
        scales = self.encoded[operand.port+1]
        kind = self.format
        if transfer.metadata:
            stats.scales += transfer.active
            output = 0
            for i, address in enumerate(transfer.bytes):
                value = kind.scale.neutral if address is None else checked_scale(kind, scales[address])
                output |= value << (8*i)
            return output
        stats.masked += 4 - transfer.active
        stats.values += transfer.active
        if not transfer.active:
            return 0
        if transfer.scale_byte is None:
            raise InvalidIR("MX register lacks a scale address")
        stats.validation += 1
        values = self.encoded[operand.port]
        output = 0
        for i, address in enumerate(transfer.bytes):
            if address is not None:
                output |= values[address] << (8*i)
        blocks = operand.blocks
        if blocks.padding and transfer.step*32 + transfer.slot*4 + transfer.active == blocks.width:
            valid = transfer.active * 8 - blocks.padding
            if output >> valid:
                raise ArithmeticFault("nonzero padding in the high MX nibble")
        return checked_word(kind, output, scales[transfer.scale_byte])


@dataclass(slots=True)
class _Cell:
    role: Role
    step: int
    value: int
    expected: frozenset[int]
    observed: set[int]


class _Local:
    """Separate pending writes, readable snapshots and releases at complete CTA fences."""

    def __init__(self, program: Program):
        self.storage = program.storage
        self.pending = {}
        self.ready = {}

    def publish(self, transfer: Transfer, value: int):
        if not transfer.writer:
            raise InvalidIR("direct MX register cannot be published to local memory")
        address = transfer.writer.offset
        if address in self.ready or address in self.pending:
            raise InvalidIR("an MX producer overwrote an unreleased local slot")
        if address % 4 or not 0 <= address <= self.storage.local_bytes-4:
            raise InvalidIR("invalid MX local write")
        panel = self.storage.panel(transfer.role)
        group = transfer.slot//METADATA_WORDS if transfer.metadata else self._data_group(transfer)
        warps = frozenset(w for w in self.storage.workers.consumers.warps if panel.warp_base(w) == group)
        if len(warps) != panel.reuse:
            raise InvalidIR("MX local word has the wrong number of consumers")
        self.pending[address] = _Cell(transfer.role, transfer.step, value, warps, set())

    def _data_group(self, transfer: Transfer):
        panel = self.storage.panel(transfer.role)
        line, _ = panel.coordinates(transfer.writer.ordinal)
        return line//8

    def read(self, role: Role, step: int, warp: int, address: int):
        cell = self.ready.get(address)
        if cell is None or cell.role is not role or cell.step != step:
            raise InvalidIR("MX warp encountered an unpublished or stale local slot")
        if warp not in cell.expected or warp in cell.observed:
            raise InvalidIR("unexpected MX local consumer")
        cell.observed.add(warp)
        return cell.value

    def barrier(self):
        for cell in self.ready.values():
            if cell.observed != cell.expected:
                raise InvalidIR("not every expected MX warp consumed its data")
        self.ready, self.pending = self.pending, {}

    def finish(self):
        if self.ready or self.pending:
            raise InvalidIR("MX collective ended with outstanding local allocations")


class _Machine:
    def __init__(self, program: Program, operands: Mapping[str, Tensor]):
        self.memory = Sources(program, operands)
        self.local = _Local(program)
        self.program = program
        self.storage = program.storage
        self.matrix_ops = 0
        self.barriers = 0

    def _produce(self, window: Window, event: Event):
        role = event.operation.action.role
        panel = self.storage.panel(role)
        team = event.operation.group
        for worker in team.threads:
            for iteration, ordinal in enumerate(team.assignments(worker, panel.copies)):
                transfer = window.copy(role, ordinal)
                writer = transfer.writer
                if writer.worker != worker or writer.iteration != iteration:
                    raise InvalidIR("MX cooperative local writer mismatch")
                self.local.publish(transfer, self.memory.read(transfer))
                self.memory.accesses[role].local_stores += 1

    def _input(self, window: Window, role: Role, warp: int):
        panel = self.storage.panel(role)
        stats = self.memory.accesses[role]
        base = self.storage.metadata(role, window.step, warp)
        metadata = bytearray()
        for index in range(METADATA_WORDS):
            raw = self.local.read(role, window.step, warp, base + index*4)
            metadata.extend(raw.to_bytes(4, "little"))
            stats.local_loads += 1
        stats.metadata_loads += 1
        words = []
        for lane in range(LANES):
            for reg in role.registers:
                line, word = panel.position(lane, role.logical(reg))
                line += panel.warp_base(warp)*8
                if panel.staged:
                    offset = self.storage.base(role, window.step) + panel.data_slot(line, word)*4
                    value = self.local.read(role, window.step, warp, offset)
                    stats.local_loads += 1
                else:
                    value = self.memory.read(window.data(role, line, word))
                words.append(value)
        return InputBank(Registers(role, tuple(words)), bytes(metadata), base)

    def run_tile(self, tile: int, *, capture: tuple[int, int] | None = None):
        warps = self.storage.workers.consumers.warps
        accumulators = [Registers.clear() for _ in warps]
        for event in self.program.pipeline.events():
            action = event.operation.action
            window = Window(self.program, tile, event.step)
            if action is Action.FENCE:
                self.local.barrier()
                self.barriers += 1
            elif action is Action.ISSUE:
                for warp in event.operation.group.warps:
                    left = self._input(window, Role.A, warp)
                    right = self._input(window, Role.B, warp)
                    operands = Warp(self.program.instruction, left, right, accumulators[warp])
                    value = operands.execute()
                    self.matrix_ops += 1
                    if capture == (event.step, warp):
                        return Capture(tile, warp, event.step, operands, value)
                    accumulators[warp] = value
            else:
                self._produce(window, event)
        self.local.finish()
        if capture is not None:
            raise InvalidIR("did not reach requested MX instruction")
        return accumulators

    def run(self):
        grid = self.program.grid
        output = self.program.product.operation.type
        data = bytearray(output.nbytes)
        stores = 0
        for block in range(grid.blocks):
            for tile in grid.work(block):
                result = self.run_tile(tile)
                for worker in self.storage.workers.consumers.threads:
                    for owner in grid.destinations(tile, worker):
                        value = result[owner.warp].get(owner.lane, owner.physical)
                        data[owner.output_byte:owner.output_byte+4] = value.to_bytes(4, "little")
                        stores += 1
        accesses = self.memory.accesses
        summary = Receipt(accesses[Role.A], accesses[Role.B], self.matrix_ops, self.barriers, stores)
        summary.check(self.program)
        return Replay(Tensor(output, bytes(data)), summary)


def replay(program: Program, operands: Mapping[str, Tensor], *, limits: ReplayLimits = ReplayLimits()) -> Replay:
    if type(program) is not Program or type(limits) is not ReplayLimits:
        raise InvalidIR("expected a checked MX program and replay limits")
    limits.check(program.grid.issued, program.product.operation.type.numel)
    return _Machine(program, operands).run()


def capture(program: Program, operands: Mapping[str, Tensor], *, tile: int, warp: int, step: int,
            limits: ReplayLimits = ReplayLimits()) -> Capture:
    if type(program) is not Program or type(limits) is not ReplayLimits:
        raise InvalidIR("expected a checked MX program and replay limits")
    grid = program.grid
    integer(tile, "MX tile", 0, grid.tiles-1)
    integer(warp, "MX consumer warp", 0, grid.rectangle.warps-1)
    integer(step, "MX K tile", 0, grid.depth.count-1)
    limits.check(step * grid.rectangle.warps + warp + 1, 0)
    return _Machine(program, operands).run_tile(tile, capture=(step, warp))
