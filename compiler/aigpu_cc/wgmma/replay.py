# SPDX-License-Identifier: Apache-2.0
"""Bounded replay of WGMMA slot publication, descriptor reads and register stores."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Mapping

import numpy as np

from ..ir import ArithmeticFault, InvalidIR, Tensor
from ..ir.tensor import storage_dtype
from ..ir.types import integer
from ..reference.arithmetic import activate
from ..rv64x.dense import signed
from ..rv64x.matrix import LANES, Role
from ..simt.packing import Position
from ..simt.replay import ReplayLimits
from .fetch import Fetch
from .grid import Owner
from .instruction import ROWS
from .pipeline import Action
from .planner import Program
from .storage import Binding
from .warp import Capture, Inputs, Registers


def operands(program: Program, inputs: Mapping[str, Tensor]):
    names = program.product.operation.inputs
    if not isinstance(inputs, Mapping) or set(inputs) != set(names):
        raise InvalidIR("expected exactly the WGMMA stage operands")
    result = tuple(inputs[key] for key in names)
    for tensor, spec in zip(result, program.product.inputs, strict=True):
        if type(tensor) is not Tensor or tensor.type != spec:
            raise InvalidIR("unexpected WGMMA replay operand type")
    return result


@dataclass(frozen=True, slots=True)
class Traffic:
    global_reads: int = 0
    global_bytes: int = 0
    masked_scalars: int = 0
    packed_words: int = 0
    local_stores: int = 0
    descriptor_words: int = 0
    refill_reads: int = 0
    independent_refills: int = 0
    fences: int = 0
    issues: int = 0
    micro_ops: int = 0
    stores: int = 0

    def verify(self, program: Program):
        cost = program.cost
        demand = cost.refills
        expected = Traffic(
            global_reads=cost.global_reads,
            global_bytes=cost.input_bytes + cost.bias_bytes,
            masked_scalars=cost.masked_scalars,
            packed_words=cost.packed_words,
            local_stores=cost.local_stores,
            descriptor_words=cost.descriptor_words,
            refill_reads=demand.independent_reads,
            independent_refills=demand.left_refills + demand.right_refills_per_team*demand.consumers,
            fences=cost.fences,
            issues=cost.issues,
            micro_ops=cost.micro_ops,
            stores=cost.output_bytes//4,
        )
        if self != expected:
            raise InvalidIR(f"WGMMA traffic differs from its schedule\n{self}\n{expected}")


@dataclass(frozen=True, slots=True)
class Replay:
    output: Tensor
    traffic: Traffic


@dataclass(slots=True)
class _Cell:
    role: Role
    value: int
    readers: int
    ready: bool = False
    consumed: int = 0


class _Ring:
    """A word cannot be read until its writer fences. All promised readers must finish."""

    def __init__(self, program: Program):
        self.program = program
        self.live = {}
        self.used = set()

    def write(self, panel: Binding, step: int, pos: Position, word: int):
        base = self.program.storage.base(panel.role, step)
        byte = base + panel.slot(pos)*4
        if byte in self.live:
            raise InvalidIR("WGMMA copy overwrote a live local word")
        if panel.role is Role.A:
            readers = 1 << (pos.line//ROWS)
        else:
            readers = (1 << panel.readers)-1
        self.live[byte] = (step, _Cell(panel.role, word, readers))

    def read(self, role: Role, step: int, warp: int, byte: int):
        if byte not in self.live or self.live[byte][0] != step:
            raise InvalidIR("WGMMA descriptor read absent or stale local data")
        cell = self.live[byte][1]
        if not cell.ready or cell.role is not role:
            raise InvalidIR("WGMMA descriptor read an unpublished or incompatible panel")
        bit = 1 << warp
        if not (cell.readers & bit) or cell.consumed & bit:
            raise InvalidIR("unexpected WGMMA descriptor reader")
        cell.consumed |= bit
        self.used.add(byte)
        return cell.value

    def fence(self):
        for byte in self.used:
            _, cell = self.live.pop(byte)
            if cell.readers != cell.consumed:
                raise InvalidIR("WGMMA shared input was not read by every consumer")
        self.used.clear()
        for _, cell in self.live.values():
            cell.ready = True

    def drain(self):
        if self.live or self.used:
            raise InvalidIR("WGMMA kernel exits with live local buffers")


class _Machine:
    def __init__(self, program: Program, inputs: Mapping[str, Tensor]):
        self.program = program
        self.grid = program.grid
        self.inputs = operands(program, inputs)
        self.bias = None
        if program.product.bias:
            dtype = storage_dtype(program.product.accumulator)
            self.bias = np.frombuffer(self.inputs[2].data, dtype=dtype)
        self.activation = program.product.operation.options["activation"]
        self.local = _Ring(program)
        self.stats = Counter()

    def _pack(self, panel: Binding, tile: int, step: int, position: Position):
        read = panel.read(tile, step, position)
        self.stats["packed_words"] += 1
        self.stats["masked_scalars"] += len(read.offsets) - read.live
        self.stats["global_reads"] += read.requests
        self.stats["global_bytes"] += read.bytes
        return read.word(self.inputs[panel.source].data)

    def _copy(self, tile: int, step: int, role: Role):
        storage = self.program.storage
        panel = storage.binding(role)
        team = storage.workers.job(role).writers
        for worker in team.threads:
            for ordinal in team.assignments(worker, panel.words):
                pos = panel.order.position(ordinal, panel.lines)
                word = self._pack(panel, tile, step, pos)
                self.local.write(panel, step, pos, word)
                self.stats["local_stores"] += 1

    def _registers(self, tile: int, step: int, warp: int):
        if not self.program.instruction.register_left:
            return None
        panel = self.program.storage.left
        regs = []
        for reg in range(24, 28):
            lanes = []
            for lane in range(LANES):
                row, group = self.program.instruction.input_position(lane, reg)
                pos = Position(ROWS*warp + row, group)
                lanes.append(self._pack(panel, tile, step, pos))
            regs.append(tuple(lanes))
        return Registers(24, tuple(regs))

    def _issue(self, tile: int, step: int, warp: int, prior: Registers):
        registers = self._registers(tile, step, warp)

        def read(role, byte):
            self.stats["descriptor_words"] += 1
            return self.local.read(role, step, warp, byte)

        fetch = Fetch(self.program.storage, step, warp)
        inputs = Inputs.receive(fetch, registers, read)
        self.stats["independent_refills"] += len(inputs.payloads)
        self.stats["refill_reads"] += sum(payload.refill.reads for payload in inputs.payloads)
        result = inputs.execute(prior)
        self.stats["issues"] += 1
        self.stats["micro_ops"] += 2*self.grid.width
        return Capture(tile, inputs, prior, result)

    def _tile(self, tile: int, *, until: tuple[int, int] | None = None):
        accumulators = [Registers.clear(self.program.instruction)] * self.grid.consumers
        for event in self.program.pipeline.events():
            action = event.operation.action
            if action.copy:
                self._copy(tile, event.step, action.role)
            elif action is Action.FENCE:
                self.local.fence()
                self.stats["fences"] += 1
            elif action is Action.ISSUE:
                for warp in event.operation.team.warps:
                    issued = self._issue(tile, event.step, warp, accumulators[warp])
                    if until == (event.step, warp):
                        return issued
                    accumulators[warp] = issued.result
            else:
                raise InvalidIR("unknown WGMMA pipeline action")
        if until is not None:
            raise InvalidIR("WGMMA snapshot target did not execute")
        self.local.drain()
        return accumulators

    def _finish(self, owner: Owner, word: int):
        integral = self.program.product.accumulator.integral
        result = signed(word) if integral else np.uint32(word).view(np.float32)
        if self.bias is not None:
            bias = self.bias[owner.bias//4]
            result = result + (int(bias) if integral else bias)
            self.stats["global_reads"] += 1
            self.stats["global_bytes"] += 4
            if integral and not -(1 << 31) <= result < 1 << 31:
                raise ArithmeticFault(f"WGMMA bias overflows i32 at {owner.coordinates}")
        if self.activation != "none":
            result = activate(self.activation, np.asarray([result]))[0]
        return result

    def replay(self):
        spec = self.program.product.operation.type
        values = np.empty(spec.numel, dtype=storage_dtype(spec.dtype))
        written = np.zeros(spec.numel, dtype=np.bool_)
        with np.errstate(over="ignore", invalid="ignore", under="ignore"):
            for block in range(self.grid.blocks):
                for tile in self.grid.work(block):
                    result = self._tile(tile)
                    for worker in self.program.storage.workers.consumers.threads:
                        task = self.grid.task(tile*self.grid.block_size + worker)
                        for destination in task.destinations:
                            index = destination.offset//4
                            if written[index]:
                                raise InvalidIR("WGMMA output is written more than once")
                            written[index] = True
                            word = result[task.warp].word(task.lane, destination.register)
                            values[index] = self._finish(destination, word)
                            self.stats["stores"] += 1
        if not written.all():
            raise InvalidIR("WGMMA replay did not write every output")
        receipt = Traffic(**self.stats)
        receipt.verify(self.program)
        return Replay(Tensor(spec, values.tobytes()), receipt)


def capture(program: Program, inputs: Mapping[str, Tensor], *, tile: int = 0, step: int = 0,
            warp: int = 0, limits: ReplayLimits = ReplayLimits()):
    """Stop at a selected matrix instruction without allocating the product tensor."""
    if type(program) is not Program or type(limits) is not ReplayLimits:
        raise InvalidIR("expected a WGMMA program and replay limits")
    integer(tile, "WGMMA tile", 0, program.grid.tiles-1)
    integer(step, "WGMMA K step", 0, program.grid.depth.count-1)
    integer(warp, "WGMMA warp", 0, program.grid.consumers-1)
    limits.check(program.grid.consumers*step + warp+1, 0)
    return _Machine(program, inputs)._tile(tile, until=(step, warp))


def replay(program: Program, inputs: Mapping[str, Tensor], *, limits: ReplayLimits = ReplayLimits()):
    """Replay TFR register arithmetic followed by the TensorIR bias and activation."""
    if type(program) is not Program or type(limits) is not ReplayLimits:
        raise InvalidIR("expected a WGMMA program and replay limits")
    limits.check(program.grid.issues, program.product.operation.type.numel)
    return _Machine(program, inputs).replay()
