# SPDX-License-Identifier: Apache-2.0
"""Explicit, bounded CPU interpretation of the scheduled attention program."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping

import numpy as np

from ..ir import InvalidIR, Tensor
from ..ir.types import integer
from ..tile.block import LANES
from .grid import Tile
from .online import Sample, State, number, read, reduce, score
from .pipeline import Action, Ring
from .planner import Program, Traffic
from .problem import Operand, Row
from .routes import copy


@dataclass(frozen=True, slots=True)
class ReplayLimits:
    max_work: int = 10_000_000
    max_elements: int = 1 << 20

    def __post_init__(self):
        integer(self.max_work, "attention replay work limit", 1, (1 << 63)-1)
        integer(self.max_elements, "attention replay output limit", 1, (1 << 31)-1)

    def check(self, work: int, elements: int):
        if work > self.max_work:
            raise InvalidIR(f"attention replay needs {work} work units, limit is {self.max_work}")
        if elements > self.max_elements:
            raise InvalidIR(f"attention replay needs {elements} output elements, limit is {self.max_elements}")


@dataclass(frozen=True, slots=True)
class Watch:
    """Capture one result channel and a bounded range of contributing keys."""

    row: Row
    channel: int
    start: int = 0
    count: int = 1

    def __post_init__(self):
        if type(self.row) is not Row:
            raise InvalidIR("expected an attention query row")
        integer(self.channel, "attention watch channel", 0, (1 << 31)-1)
        integer(self.start, "attention watch first key", 0, (1 << 31)-1)
        integer(self.count, "attention watch key count", 1, 1024)

    def check(self, program: Program):
        program.problem.number(self.row)
        if self.channel >= program.problem.channels or self.start+self.count > program.problem.keys:
            raise InvalidIR("watched attention point is outside the program domain")


@dataclass(frozen=True, slots=True)
class Observation:
    watch: Watch
    tile: int
    warp: int
    samples: tuple[Sample, ...]
    value: float
    logsumexp: float
    mass: float

    def describe(self):
        return {
            **asdict(self.watch),
            "tile": self.tile, "warp": self.warp,
            "observations": [sample.describe() for sample in self.samples],
            "before_store": number(self.value), "logsumexp": number(self.logsumexp),
            "final_mass": number(self.mass),
        }


@dataclass(frozen=True, slots=True)
class Receipt:
    tiles: int
    epochs: int
    readers: int
    empties: int
    invalid_rows: int
    scores: int
    masked: int
    peak_updates: int
    underflows: int
    traffic: Traffic

    def describe(self):
        return {**asdict(self), "traffic": self.traffic.describe()}


@dataclass(frozen=True, slots=True)
class Evaluation:
    output: Tensor
    receipt: Receipt
    observation: Observation | None

    def describe(self):
        return {
            "host_model": "eight-lane-online-attention",
            "output_sha256": self.output.digest(),
            "receipt": self.receipt.describe(),
            "observation": self.observation.describe() if self.observation else None,
        }


class _Meter:
    def __init__(self):
        self.tiles = self.epochs = self.readers = self.empties = self.invalid_rows = 0
        self.scores = self.masked = self.peaks = self.underflows = 0
        self.query = self.key = self.value = self.mask = self.stores = 0
        self.local_reads = self.local_writes = self.zero_fills = 0

    def reader(self, state: State):
        self.readers += 1
        self.empties += state.empty
        self.invalid_rows += state.invalid > 0
        self.scores += state.count
        self.masked += state.masked
        self.peaks += state.peaks
        self.underflows += state.underflows

    def finish(self, program: Program):
        g = program.grid
        size = g.problem.dtype.bytes
        traffic = Traffic(size*self.query, size*self.key, size*self.value, self.mask,
                          size*self.stores, 4*self.local_writes, 4*self.local_reads, self.zero_fills)
        if traffic != program.cost.traffic:
            raise InvalidIR("attention replay bytes disagree with the compiled schedule")
        if self.tiles != g.tiles or self.epochs != program.cost.fences:
            raise InvalidIR("attention replay tile or barrier count mismatch")
        if self.readers != g.active_rows or self.scores != g.dot_count:
            raise InvalidIR("attention replay reader count differs from launch geometry")
        if self.masked < (g.problem.rows*g.problem.keys-g.problem.active_scores)*g.columns.count:
            raise InvalidIR("attention replay violated a structural mask")
        return Receipt(self.tiles, self.epochs, self.readers, self.empties, self.invalid_rows,
                       self.scores, self.masked, self.peaks, self.underflows, traffic)


class _Scratch:
    """Physical local addresses, including zero-fill and ring overwrite checks."""

    def __init__(self, program: Program, meter: _Meter):
        self.program = program
        self.meter = meter
        self.local = np.empty(program.storage.local_bytes//4, dtype=np.float32)
        self.tags = np.full(self.local.size, -1, dtype=np.int64)
        self.ring = Ring(program.pipeline)

    def publish(self, tile: Tile, step: int, args):
        storage = self.program.storage
        for panel, tensor in zip(storage.panels, args[1:3], strict=True):
            mapping = storage.job(panel.operand).writers
            for worker in mapping.threads:
                for ordinal in mapping.assignments(worker, panel.words):
                    assignment = copy(self.program, tile, panel.operand, step, ordinal)
                    if assignment.worker != worker:
                        raise InvalidIR("attention writer differs from assigned warp")
                    offset = assignment.cell.byte//4
                    if self.tags[offset] == step:
                        raise InvalidIR("attention ring cell written twice")
                    if assignment.zero:
                        value = 0.0
                        self.meter.zero_fills += 1
                    else:
                        value = read(tensor, assignment.source)
                        if panel.operand is Operand.KEY:
                            self.meter.key += 1
                        else:
                            self.meter.value += 1
                    self.local[offset] = value
                    self.tags[offset] = step
                    self.meter.local_writes += 1

    def load(self, operand: Operand, step: int, row: int):
        storage = self.program.storage
        panel = storage.panel(operand)
        vector = np.empty(panel.columns, dtype=np.float32)
        base = storage.base(operand, step)
        for column in range(panel.columns):
            offset = (base+panel.offset(row, column))//4
            if self.tags[offset] != step:
                raise InvalidIR("attention ring cell read before publication or after overwrite")
            vector[column] = self.local[offset]
        self.meter.local_reads += panel.columns
        return vector


class _Reader:
    def __init__(self, run, tile: Tile, warp: int, row: Row):
        self.run = run
        self.warp = warp
        self.row = row
        self.tile = tile
        self.query = np.zeros(run.program.grid.padded_width, dtype=np.float32)
        self.state = State(run.program.grid.shape.channels)
        p = run.program.problem
        for feature in range(p.width):
            self.query[feature] = read(run.args[0], p.offset(Operand.QUERY, row.point(feature)))
        run.meter.query += p.width
        self.samples = []
        self.watch = run.watch
        if self.watch is not None and (row != self.watch.row or not
                tile.channel <= self.watch.channel < tile.channel+tile.channels):
            self.watch = None

    def consume(self, scratch: _Scratch, step: int):
        g = self.run.program.grid
        p = g.problem
        for r in range(g.keys.valid(step)):
            key = g.keys.start(step)+r
            values = scratch.load(Operand.KEY, step, r)
            mask = None
            if p.mask:
                mask = read(self.run.args[3], p.offset(Operand.MASK, self.row.point(key)))
                self.run.meter.mask += p.mask.dtype.bytes
            current = score(p, self.row, key, reduce(self.query, values), mask)
            payload = scratch.load(Operand.VALUE, step, r)
            update = self.state.advance(current, payload)
            if self.watch and self.watch.start <= key < self.watch.start+self.watch.count:
                index = self.watch.channel-self.tile.channel
                self.samples.append(Sample(current, update, float(payload[index]), float(self.state.numerator[index])))

    def store(self):
        g = self.run.program.grid
        values = self.state.finish(g.problem)
        self.run.meter.reader(self.state)
        for lane in range(LANES):
            task = g.task(self.tile.index*g.block_size+self.warp*LANES+lane)
            if task.row != self.row:
                raise InvalidIR("attention writer assigned to the wrong row")
            for store in task.destinations:
                channel = self.tile.channel+store.slot*LANES+lane
                if store.channel != channel or self.run.visited[self.row.point(channel)]:
                    raise InvalidIR("overlapping online attention outputs")
                self.run.out[self.row.point(channel)] = values[store.slot*LANES+lane]
                self.run.visited[self.row.point(channel)] = True
                self.run.meter.stores += 1
        if self.watch:
            if self.run.observation or len(self.samples) != self.watch.count:
                raise InvalidIR("inconsistent attention watch coverage")
            channel = self.watch.channel-self.tile.channel
            self.run.observation = Observation(self.watch, self.tile.index, self.warp, tuple(self.samples),
                                               float(values[channel]), self.state.logsumexp, self.state.mass)


class _Run:
    def __init__(self, program: Program, args, watch: Watch | None):
        self.program = program
        self.args = args
        self.watch = watch
        self.meter = _Meter()
        self.observation = None
        self.out = np.empty(program.problem.operation.type.shape, dtype=np.float32)
        self.visited = np.zeros(self.out.shape, dtype=bool)

    def tile(self, index):
        grid = self.program.grid
        tile = grid.tile(index)
        scratch = _Scratch(self.program, self.meter)
        readers = []
        for warp in range(grid.shape.consumers):
            row = grid.row(tile, warp)
            if row is not None:
                readers.append(_Reader(self, tile, warp, row))
        for command in self.program.pipeline.commands():
            scratch.ring.execute(command)
            if command.action is Action.COPY:
                scratch.publish(tile, command.step, self.args)
            elif command.action is Action.CONSUME:
                for reader in readers:
                    reader.consume(scratch, command.step)
            else:
                self.meter.epochs += 1
        scratch.ring.finish()
        for reader in readers:
            reader.store()
        self.meter.tiles += 1

    def finish(self):
        for block in range(self.program.grid.blocks):
            for index in self.program.grid.work(block):
                self.tile(index)
        if not self.visited.all() or self.watch and not self.observation:
            raise InvalidIR("incomplete attention output coverage")
        output = Tensor.from_array(self.out, self.program.problem.operation.type)
        return Evaluation(output, self.meter.finish(self.program), self.observation)


def replay(program: Program, inputs: Mapping[str, Tensor], *, limits: ReplayLimits = ReplayLimits(),
           watch: Watch | None = None):
    """Execute the scheduled program using host math and no device artifacts."""
    if type(program) is not Program or type(limits) is not ReplayLimits:
        raise InvalidIR("expected a checked attention program and replay limits")
    limits.check(program.cost.work, program.problem.operation.type.numel)
    if watch is not None:
        if type(watch) is not Watch:
            raise InvalidIR("expected a checked attention watch")
        watch.check(program)
    return _Run(program, program.problem.arguments(inputs), watch).finish()
