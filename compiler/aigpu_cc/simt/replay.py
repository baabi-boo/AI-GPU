# SPDX-License-Identifier: Apache-2.0
"""Bounded host replay and physical register captures for scheduled matrix programs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

import numpy as np

from ..ir import ArithmeticFault, InvalidIR, Tensor
from ..ir.tensor import storage_dtype
from ..ir.types import integer
from ..reference.arithmetic import activate
from ..rv64x import RegisterImage, Role
from ..rv64x.execution import clear, execute
from ..rv64x.matrix import LANES, WORDS
from .ir import Block, Opcode, Program
from .packing import Position
from .placement import Operand


@dataclass(frozen=True, slots=True)
class ReplayLimits:
    max_matrix: int = 256
    max_outputs: int = 65536

    def __post_init__(self):
        integer(self.max_matrix, "matrix replay instruction limit", 1, 1 << 24)
        integer(self.max_outputs, "matrix replay element limit", 1, 1 << 28)

    def check(self, count: int, outputs: int):
        if count > self.max_matrix:
            raise InvalidIR(f"replay needs {count} WMMA operations, limit is {self.max_matrix}")
        if outputs > self.max_outputs:
            raise InvalidIR(f"replay needs {outputs} elements, limit is {self.max_outputs}")


@dataclass(frozen=True, slots=True)
class Capture:
    tile: int
    step: int
    warp: int
    left: RegisterImage
    right: RegisterImage
    prior: RegisterImage
    result: RegisterImage

    def describe(self, *, lane: int | None = None) -> dict:
        lanes = range(LANES) if lane is None else (integer(lane, "lane", 0, LANES - 1),)

        def words(image):
            items = []
            for idx in lanes:
                contents = {f"f{reg}": f"0x{code:08x}" for reg, code in image.physical_words(idx).items()}
                items.append({"lane": idx, "registers": contents})
            return items

        return {
            "tile": self.tile, "step": self.step, "warp": self.warp,
            "input": self.left.fragment.dtype.value,
            "accumulator": self.result.fragment.dtype.value,
            "left": words(self.left),
            "right": words(self.right),
            "prior": words(self.prior),
            "result": words(self.result),
        }


@dataclass(slots=True)
class Traffic:
    global_bytes: int = 0
    global_reads: int = 0
    zeroes: int = 0
    packed_words: int = 0
    local_writes: int = 0
    local_reads: int = 0
    matrix_ops: int = 0
    fences: int = 0
    stores: int = 0

    def verify(self, program: Program):
        allocation = program.allocation
        stats = program.selection.best.geometry
        expected = Traffic(
            global_bytes=stats.input_bytes + stats.bias_bytes,
            global_reads=stats.global_reads,
            zeroes=stats.masked_scalars,
            packed_words=stats.packed_words,
            local_writes=sum(op.binding.copies for op in allocation.staged),
            local_reads=stats.reductions * LANES * WORDS * len(allocation.staged),
            matrix_ops=stats.reductions,
            fences=stats.fences,
            stores=stats.output_bytes // 4,
        )
        if self != expected:
            raise InvalidIR(f"observed matrix traffic differs from the plan\n{self}\n{expected}")


@dataclass(frozen=True, slots=True)
class Replay:
    output: Tensor
    traffic: Traffic


class _Local:
    """Visibility and reuse tracking for every physical 32-bit panel element."""

    def __init__(self, program: Program):
        self.allocation = program.allocation
        self.pending = {}
        self.ready = {}
        self.readers = {}

    def _address(self, role: Role, step: int, pos: Position) -> int:
        return self.allocation.address(role, step % self.allocation.slots, pos)

    def pack(self, role: Role, step: int, pos: Position, word: int):
        addr = self._address(role, step, pos)
        if addr in self.pending or addr in self.ready:
            raise InvalidIR("matrix replay detected an early local overwrite")
        self.pending[addr] = (role, step, pos, word)

    def read(self, role: Role, step: int, pos: Position, warp: int) -> int:
        addr = self._address(role, step, pos)
        entry = self.ready.get(addr)
        if entry is None or entry[:3] != (role, step, pos):
            raise InvalidIR("matrix replay read an unpublished or stale packed word")
        readers = self.readers.setdefault(addr, set())
        if warp in readers:
            raise InvalidIR("one warp read a packed word twice")
        readers.add(warp)
        return entry[-1]

    def barrier(self):
        for addr, readers in self.readers.items():
            role, _, position, _ = self.ready.pop(addr)
            binding = self.allocation.operand(role).binding
            expected = {warp for warp, _, _ in binding.consumers(position)}
            if readers != expected:
                raise InvalidIR("not all matrix warps consumed a packed word")
        self.readers.clear()
        self.ready.update(self.pending)
        self.pending.clear()

    def finish(self):
        if self.ready or self.pending or self.readers:
            raise InvalidIR("local fragments remain alive at the end of a SIMT block")


class Machine:
    """Replay one physical program. Specializations may bind implicit matrix operands."""

    _collective = staticmethod(execute)

    def _bind(self, program, inputs):
        if not isinstance(inputs, Mapping) or set(inputs) != set(program.product.operation.inputs):
            raise InvalidIR("expected the matrix operand mapping")
        tensors = tuple(inputs[key] for key in program.product.operation.inputs)
        for tensor, spec in zip(tensors, program.product.inputs):
            if type(tensor) is not Tensor or tensor.type != spec:
                raise InvalidIR("incorrect matrix replay operand type")
        return tensors

    def __init__(self, program: Program, inputs: Mapping[str, Tensor]):
        tensors = self._bind(program, inputs)
        self.program = program
        self.grid = program.grid
        self.output_type = program.product.operation.type
        self.inputs = tensors
        self.bias = None
        if len(tensors) == 3:
            self.bias = np.frombuffer(tensors[2].data, dtype=storage_dtype(tensors[2].type.dtype))
        self.local = _Local(program)
        self.stats = Traffic()
        self.tile = None
        self.accumulators = None
        self.snapshot = None
        self.capture = None

    def _read(self, operand, pos, step):
        return operand.binding.read(self.tile, step, pos)

    def _fetch(self, operand: Operand, pos: Position, step: int) -> int:
        read = self._read(operand, pos, step)
        self.stats.packed_words += 1
        self.stats.global_bytes += read.bytes
        self.stats.global_reads += read.requests
        self.stats.zeroes += len(read.offsets) - read.live
        return read.word(self.inputs[operand.binding.source].data)

    def _pack(self, role: Role, step: int):
        operand = self.program.allocation.operand(role)
        for worker in self.program.allocation.writers(role).threads:
            for pos in self.program.allocation.copies_by(role, worker):
                code = self._fetch(operand, pos, step)
                self.local.pack(role, step, pos, code)
                self.stats.local_writes += 1

    def _fragment(self, role: Role, warp: int, step: int, local: bool) -> RegisterImage:
        operand = self.program.allocation.operand(role)
        binding = operand.binding
        bank = bytearray(binding.fragment.spec.nbytes)
        for lane in range(LANES):
            for logical in range(WORDS):
                pos = binding.position(warp, lane, logical)
                if local:
                    code = self.local.read(role, step, pos, warp)
                    self.stats.local_reads += 1
                else:
                    code = self._fetch(operand, pos, step)
                register = role.physical(logical) - role.first_register
                offset = (lane * WORDS + register) * 4
                bank[offset:offset + 4] = code.to_bytes(4, "little")
        return RegisterImage(binding.fragment, bytes(bank))

    def _mma(self, inputs, step: int):
        result = []
        for warp, operands in enumerate(zip(*inputs, strict=True)):
            value = self._collective(self.program.instruction, *operands)
            self.stats.matrix_ops += 1
            if self.capture == (step, warp):
                self.snapshot = Capture(self.tile, step, warp, *operands, value)
            result.append(value)
        return result

    def _run(self, block: Block, step: int):
        registers = {}
        if block.argument is not None:
            registers[block.argument.id] = self.accumulators
        warps = self.grid.rectangle.warps
        for op in block.instructions:
            if op.code is Opcode.PACK:
                target = step + op.ahead
                if target < self.grid.depth.count:
                    self._pack(op.panel, target)
            elif op.code is Opcode.BARRIER:
                self.local.barrier()
                self.stats.fences += 1
            elif op.code is Opcode.CLEAR:
                registers[op.result.id] = [clear(self.grid.kind)] * warps
            elif op.code in (Opcode.LOCAL, Opcode.GLOBAL):
                local = op.code is Opcode.LOCAL
                registers[op.result.id] = [
                    self._fragment(op.result.role, warp, step, local) for warp in range(warps)
                ]
            elif op.code is Opcode.MMA:
                inputs = [registers[i] for i in op.operands]
                registers[op.result.id] = self._mma(inputs, step)
            else:
                raise InvalidIR("unrecognized collective in matrix interpreter")
        self.accumulators = registers[block.output]

    def _finish(self, destination, word):
        integral = self.program.product.accumulator.integral
        acc = (word - (1 << 32) if word >> 31 else word) if integral else np.uint32(word).view(np.float32)
        block = self.program.end
        registers = {block.argument.id: acc}
        for op in block.instructions:
            x = registers[op.operands[0]]
            if op.code is Opcode.BIAS:
                value = self.bias[destination.bias_byte // 4]
                y = x + (int(value) if integral else value)
                self.stats.global_bytes += 4
                self.stats.global_reads += 1
                if integral and not -(1 << 31) <= y < (1 << 31):
                    raise ArithmeticFault(f"WMMA bias overflows i32 at {destination.coordinates}")
            elif op.code in (Opcode.RELU, Opcode.GELU, Opcode.SILU):
                y = activate(op.code.value, np.asarray([x]))[0]
            elif op.code is Opcode.STORE:
                return x
            else:
                raise InvalidIR("unknown WMMA store operation")
            registers[op.result.id] = y
        raise InvalidIR("missing WMMA store")

    def _task(self, item):
        return self.grid.task(item)

    def _verify_traffic(self):
        self.stats.verify(self.program)

    def _write(self, values, seen):
        threads = self.grid.block_size
        for thread in self.program.allocation.workers.consumers.threads:
            task = self._task(self.tile * threads + thread)
            bank = self.accumulators[task.warp]
            for destination in task.destinations:
                index = destination.output_byte // 4
                if seen[index]:
                    raise InvalidIR("duplicate matrix output write")
                seen[index] = True
                word = bank.read(task.lane, destination.piece.physical)
                values[index] = self._finish(destination, word)
                self.stats.stores += 1

    def registers(self, tile: int, step: int, warp: int) -> Capture:
        self.tile = tile
        self.capture = step, warp
        self._run(self.program.begin, 0)
        for index in range(step + 1):
            self._run(self.program.loop, index)
        if self.snapshot is None:
            raise InvalidIR("requested collective did not execute")
        return self.snapshot

    def replay(self) -> Replay:
        spec = self.output_type
        values = np.empty(spec.numel, dtype=storage_dtype(spec.dtype))
        seen = np.zeros(spec.numel, dtype=np.bool_)
        with np.errstate(over="ignore", invalid="ignore", under="ignore"):
            for block in range(self.grid.blocks):
                for window in self.grid.persistent(block):
                    self.tile = window.ordinal
                    self._run(self.program.begin, 0)
                    for step in range(self.grid.depth.count):
                        self._run(self.program.loop, step)
                    self.local.finish()
                    self._write(values, seen)
        if not seen.all():
            raise InvalidIR("matrix replay did not populate every output")
        self._verify_traffic()
        return Replay(Tensor(spec, values.tobytes()), self.stats)


def capture(program: Program, inputs: Mapping[str, Tensor], *, tile: int = 0, step: int = 0,
            warp: int = 0, limits: ReplayLimits = ReplayLimits()) -> Capture:
    """Replay one CTA to its selected matrix instruction and return its physical register images."""
    if type(program) is not Program or type(limits) is not ReplayLimits:
        raise InvalidIR("expected a matrix program and replay limits")
    grid = program.grid
    integer(tile, "tile", 0, grid.tiles - 1)
    integer(step, "step", 0, grid.depth.count - 1)
    integer(warp, "warp", 0, grid.rectangle.warps - 1)
    limits.check(grid.rectangle.warps * (step + 1), 0)
    return Machine(program, inputs).registers(tile, step, warp)


def replay(program: Program, inputs: Mapping[str, Tensor], *,
           limits: ReplayLimits = ReplayLimits()) -> Replay:
    if type(program) is not Program or type(limits) is not ReplayLimits:
        raise InvalidIR("expected a matrix program and replay limits")
    limits.check(program.grid.matrix_ops, program.product.operation.type.numel)
    return Machine(program, inputs).replay()
