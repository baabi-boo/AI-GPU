# SPDX-License-Identifier: Apache-2.0
"""Bounded CPU replay of a single checked TileIR program for debugging lowerings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

import numpy as np

from ..ir import ArithmeticFault, DType, InvalidIR, Tensor
from ..ir.tensor import storage_dtype
from ..ir.types import integer
from ..reference.arithmetic import activate
from .block import OutputTile
from .ir import Opcode, Program
from .pipeline import Action, schedule
from .routes import Store, TileRoutes
from .shared import Side


class _Source:
    """Decode one physically addressed scalar, keeping BF16 storage narrow."""

    def __init__(self, tensor: Tensor):
        self.spec = tensor.type
        self.data = np.frombuffer(tensor.data, dtype=storage_dtype(self.spec.dtype))

    def read(self, address: int):
        width = self.spec.dtype.bytes
        if not 0 <= address < self.spec.nbytes or address % width:
            raise InvalidIR(f"invalid {self.spec} operand byte offset {address}")
        value = self.data[address // width]
        if self.spec.dtype == DType.BF16:
            return np.uint32(int(value) << 16).view(np.float32)
        if self.spec.dtype.floating:
            return np.float32(value)
        return int(value)


def _sources(program: Program, values: Mapping[str, Tensor]) -> tuple[_Source, ...]:
    if type(program) is not Program or not isinstance(values, Mapping):
        raise InvalidIR("expected a tile program and operand mapping")
    p = program.product
    if set(values) != set(p.operation.inputs):
        raise InvalidIR("expected exactly the operand names of this product")
    sources = []
    for name, spec in zip(p.operation.inputs, p.inputs):
        value = values[name]
        if type(value) is not Tensor or value.type != spec:
            raise InvalidIR(f"{name}: expected {spec}")
        sources.append(_Source(value))
    return tuple(sources)


@dataclass(frozen=True, slots=True)
class ReplayLimits:
    """Bound scratch and scalar work before touching the operands."""

    max_work: int = 1_000_000
    max_steps: int = 65536
    max_outputs: int = 262144

    def __post_init__(self):
        for field in self.__slots__:
            integer(getattr(self, field), field, 1, (1 << 31) - 1)

    def check(self, program: Program, first: int, count: int):
        grid = program.candidate.grid
        integer(first, "first tile", 0, grid.tiles - 1)
        integer(count, "tile count", 1, grid.tiles - first)
        if grid.depth.count > self.max_steps:
            raise InvalidIR("tile replay exceeds reduction limit")
        work = program.candidate.geometry.estimated_work // grid.tiles
        if work * count > self.max_work:
            raise InvalidIR("tile replay exceeds work limit")
        if count * grid.shape.rows * grid.shape.columns > self.max_outputs:
            raise InvalidIR("tile replay exceeds fragment budget")


@dataclass(frozen=True, slots=True)
class ReplayStats:
    tiles: int = 0
    barriers: int = 0
    global_read_bytes: int = 0
    global_write_bytes: int = 0
    zero_fills: int = 0
    panel_writes: int = 0
    register_loads: int = 0
    issued_macs: int = 0
    useful_macs: int = 0

    def __add__(self, other: ReplayStats) -> ReplayStats:
        return ReplayStats(*(getattr(self, n) + getattr(other, n) for n in self.__slots__))

    def verify(self, program: Program):
        grid = program.candidate.grid
        product = program.product
        geom = program.candidate.geometry
        shape = program.shape
        expected = ReplayStats(
            tiles=grid.tiles,
            barriers=geom.barriers,
            global_read_bytes=geom.read_bytes,
            global_write_bytes=geom.written_bytes,
            zero_fills=geom.copied_scalars - (
                geom.read_bytes - (geom.written_bytes if product.bias else 0)
            ) // product.operand_dtype.bytes,
            panel_writes=geom.copied_scalars,
            register_loads=(shape.thread_rows + shape.thread_columns) * grid.thread_items * product.k,
            issued_macs=geom.issued_macs,
            useful_macs=product.macs,
        )
        if self != expected:
            raise InvalidIR(f"observed tile replay differs from schedule\n{self}\n{expected}")


@dataclass(frozen=True, slots=True)
class TileResult:
    output: OutputTile
    values: Tensor
    stats: ReplayStats


@dataclass(frozen=True, slots=True)
class Replay:
    values: Tensor
    stats: ReplayStats


class _Local:
    """Track the generation of each physical slot through publication and retirement."""

    def __init__(self, program: Program):
        shared = program.candidate.shared
        dtype = "<f4" if program.product.accumulator.floating else "<i4"
        self._data = np.empty(shared.bytes // 4, dtype=dtype)
        self._tags = [-1] * len(self._data)
        self._published = set()
        self._pending = set()
        self._retiring = set()
        self.loaded = 0
        self.stored = 0

    def _index(self, byte: int) -> int:
        if byte % 4 or not 0 <= byte < self._data.nbytes:
            raise InvalidIR("replay attempted an invalid local access")
        return byte // 4

    def store(self, byte: int, step: int, scalar):
        index = self._index(byte)
        owner = self._tags[index]
        if owner in self._pending or owner in self._published:
            raise InvalidIR("replay detected an early or duplicate panel write")
        self._data[index] = scalar
        self._tags[index] = step
        self._pending.add(step)
        self.stored += 1

    def read(self, byte: int, step: int):
        index = self._index(byte)
        if self._tags[index] != step or step not in self._published:
            raise InvalidIR("replay read a stale or unpublished panel operand")
        self._retiring.add(step)
        self.loaded += 1
        return self._data[index]

    def barrier(self):
        self._published.difference_update(self._retiring)
        self._published.update(self._pending)
        self._pending.clear()
        self._retiring.clear()

    def complete(self):
        if self._published or self._pending or self._retiring:
            raise InvalidIR("replay ended with live local data")


class _Block:
    def __init__(self, program: Program, ordinal: int, inputs: tuple[_Source, ...]):
        self.routes = TileRoutes(program, ordinal)
        self.sources = inputs
        self.program = program
        self.shape = program.shape
        self.integral = program.product.accumulator.integral
        self.memory = _Local(program)
        self.registers = np.zeros((self.shape.threads, self.shape.thread_rows,
                                   self.shape.thread_columns), dtype="<i8" if self.integral else "<f4")
        self.zeros = 0
        self.barriers = 0
        self.read_bytes = 0
        self.products = 0

    def _copy(self, step: int):
        for side in self.program.copy_order:
            source = self.sources[0 if side is Side.LEFT else 1]
            for transfer in self.routes.transfers(side, step):
                if transfer.masked:
                    self.zeros += 1
                    value = 0
                else:
                    value = source.read(transfer.global_byte)
                    self.read_bytes += source.spec.dtype.bytes
                self.memory.store(transfer.local_byte, step, value)

    def _multiply(self, step: int):
        shared = self.routes.shared
        a = shared.offset(Side.LEFT, step)
        b = shared.offset(Side.RIGHT, step)
        rows = self.shape.thread_rows
        cols = self.shape.thread_columns
        for inner in range(self.routes.grid.depth.valid(step)):
            for thread, fragment in enumerate(self.registers):
                y, x = divmod(thread, self.shape.threads_x)
                left = []
                right = []
                for i in range(rows):
                    row = y + i * self.shape.threads_y
                    left.append(self.memory.read(a + shared.left.layout.address(row, inner), step))
                for j in range(cols):
                    col = x + j * self.shape.threads_x
                    right.append(self.memory.read(b + shared.right.layout.address(inner, col), step))
                for i in range(rows):
                    for j in range(cols):
                        fragment[i, j] += left[i] * right[j]
                        self.products += 1

    def _finish(self, store: Store):
        owner = store.owner
        value = self.registers[owner.thread, owner.row_slot, owner.column_slot]
        end = self.program.end
        values = {end.arguments[0].id: value}
        for instruction in end.instructions:
            code = instruction.code
            if code is Opcode.READ_BIAS:
                result = self.sources[2].read(store.bias_byte)
                self.read_bytes += 4
            elif code is Opcode.ADD:
                a, b = (values[n] for n in instruction.operands)
                result = a + b
                if self.integral and not -(1 << 31) <= result < (1 << 31):
                    raise ArithmeticFault(f"tile bias overflows i32 at output byte {store.output_byte}")
            elif code in (Opcode.RELU, Opcode.GELU, Opcode.SILU):
                arg = values[instruction.operands[0]]
                result = activate(code.value, np.asarray([arg]))[0]
            elif code is Opcode.STORE:
                return values[instruction.operands[0]]
            else:
                raise InvalidIR("unrecognized tile replay epilogue")
            values[instruction.result.id] = result
        raise InvalidIR("tile epilogue did not store a result")

    def _write(self) -> Tensor:
        product = self.program.product
        output = self.routes.output
        result = np.empty((output.height, output.width), dtype=storage_dtype(product.accumulator))
        offsets = set()
        for store in self.routes.stores():
            if store.masked:
                continue
            if store.output_byte in offsets:
                raise InvalidIR("two register owners store the same output")
            offsets.add(store.output_byte)
            row, col = store.owner.row, store.owner.column
            expected = ((output.batch * product.m + output.row + row) * product.n
                        + output.column + col) * product.accumulator.bytes
            if expected != store.output_byte:
                raise InvalidIR("register owner and global address disagree")
            result[row, col] = self._finish(store)
        if len(offsets) != output.elements:
            raise InvalidIR("missing tile stores")
        return Tensor.from_array(result, dtype=product.accumulator)

    def run(self, limit: int) -> TileResult:
        pipeline = schedule(self.program)
        with np.errstate(over="ignore", invalid="ignore", under="ignore"):
            for tick in pipeline.trace(limit=limit):
                if tick.action is Action.COPY:
                    self._copy(tick.step)
                elif tick.action is Action.COMPUTE:
                    self._multiply(tick.step)
                else:
                    self.memory.barrier()
                    self.barriers += 1
            self.memory.complete()
            result = self._write()
        item = self.routes.output
        stats = ReplayStats(
            tiles=1,
            barriers=self.barriers,
            global_read_bytes=self.read_bytes,
            global_write_bytes=result.type.nbytes,
            zero_fills=self.zeros,
            panel_writes=self.memory.stored,
            register_loads=self.memory.loaded,
            issued_macs=self.products,
            useful_macs=item.elements * self.program.product.k,
        )
        return TileResult(item, result, stats)


def replay_tile(program: Program, ordinal: int, values: Mapping[str, Tensor], *,
                limits: ReplayLimits = ReplayLimits()) -> TileResult:
    """Execute one output tile without allocating the complete output or widened inputs."""
    limits.check(program, ordinal, 1)
    return _Block(program, ordinal, _sources(program, values)).run(limits.max_steps)


def replay(program: Program, values: Mapping[str, Tensor], *,
           limits: ReplayLimits = ReplayLimits()) -> Replay:
    """Execute every persistent CTA on the CPU and verify traffic against the launch geometry."""
    grid = program.candidate.grid
    limits.check(program, 0, grid.tiles)
    sources = _sources(program, values)
    spec = program.product.operation.type
    storage = np.empty((program.product.batches, program.product.m, program.product.n),
                       dtype=storage_dtype(spec.dtype))
    stats = ReplayStats()
    blocks = program.candidate.geometry.grid_size
    for block in range(blocks):
        for tile in grid.persistent(block, blocks):
            result = _Block(program, tile.ordinal, sources).run(limits.max_steps)
            storage[tile.batch, tile.row:tile.row + tile.height,
                    tile.column:tile.column + tile.width] = result.values.array()
            stats += result.stats
    stats.verify(program)
    return Replay(Tensor(spec, storage.tobytes()), stats)
