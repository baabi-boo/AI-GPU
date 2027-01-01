# SPDX-License-Identifier: Apache-2.0
"""Replay a Vortex packet scan, including its floating-point addition tree."""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from ..fold.grid import LANES
from ..ir import ArithmeticFault, DType, InvalidIR, Tensor
from ..ir.tensor import storage_dtype
from ..ir.types import integer
from ..reference import Limits
from ..reference.segments import _window
from .schedule import DISTANCES, Program, Route


MAX_CELLS = 1 << 18


class Overflow(ArithmeticFault):
    """A published integer prefix outside the signed 32-bit output domain."""

    def __init__(self, route: Route, value: int):
        self.route = route
        self.value = value
        point = route.sample
        super().__init__(f"scan row {point.row} step {point.step} at {point.index}: "
                         f"prefix {value} exceeds i32 range")


@dataclass(frozen=True, slots=True)
class Watch:
    row: int
    wave: int

    def check(self, grid):
        integer(self.row, "watched scan row", 0, grid.problem.rows-1)
        integer(self.wave, "watched scan wave", 0, grid.waves-1)


@dataclass(frozen=True, slots=True)
class Exchange:
    """Lane totals after one doubling distance. Zero denotes the local packet fold."""

    distance: int
    totals: tuple[str, ...]
    resets: tuple[bool, ...]


@dataclass(frozen=True, slots=True)
class Trace:
    row: int
    wave: int
    live: int
    producer: int
    precision: str
    samples: tuple[str, ...]
    heads: tuple[bool, ...]
    exchanges: tuple[Exchange, ...]
    incoming: tuple[str, ...]
    end: tuple[str, ...]
    outputs: tuple[str, ...]

    def describe(self):
        return {**asdict(self), "broadcast": self.end[self.producer]}


@dataclass(frozen=True, slots=True)
class Receipt:
    rows: int
    width: int
    waves: int
    chunk: int
    precision: str
    resets: int
    batches: int
    peak_cells: int
    output_sha256: str


@dataclass(frozen=True, slots=True)
class Evaluation:
    output: Tensor
    receipt: Receipt
    trace: Trace | None


def _words(values):
    bits = values.view(np.uint32 if values.itemsize == 4 else np.uint64)
    return tuple(f"0x{int(x):0{2*bits.itemsize}x}" for x in bits.flat)


def _flags(values):
    return tuple(map(bool, values.flat))


def _offsets(shape, stride, rows):
    base = np.zeros(len(rows), dtype=np.int64)
    for n, delta in reversed(tuple(zip(shape, stride, strict=True))):
        rows, index = divmod(rows, n)
        if delta:
            base += index*delta
    return base


def _read(value, addresses):
    data = np.frombuffer(value.data, dtype=storage_dtype(value.type.dtype))[addresses]
    if value.type.dtype is DType.BF16:
        return (data.astype("<u4") << 16).view("<f4")
    return data


def _seed(p, args, rows, dtype):
    if not p.seeded:
        return np.zeros(len(rows), dtype=dtype)
    strides = args[2].type.broadcast_strides(p.batch)
    return _read(args[2], _offsets(p.batch, strides, rows)).astype(dtype, copy=False)


def _operands(grid, args, rows, start, count, dtype):
    """Gather only the current packets, widening BF16 inside the scratch limit."""
    p = grid.problem
    steps = np.arange(start, start+count*grid.stride, dtype=np.int64)
    valid = steps < p.width
    positions = p.width-1-steps if p.reverse else steps
    positions = np.where(valid, positions, 0)
    shape = (len(rows), count, LANES, grid.chunk)

    def read(v):
        stride = v.type.broadcast_strides(p.source.shape)
        base = _offsets(p.batch, stride[:p.axis]+stride[p.axis+1:], rows)
        data = _read(v, base[:, None]+positions*stride[p.axis])
        data[:, ~valid] = 0
        return data.reshape(shape)

    x = read(args[0]).astype(dtype, copy=False)
    head = read(args[1]) if p.segmented else np.zeros(shape, dtype=bool)
    return x, head


def _pack(x, head, watch):
    """Return inclusive packet summaries for every (row, wave, lane)."""
    totals = np.zeros(x.shape[:-1], dtype=x.dtype)
    resets = np.zeros(totals.shape, dtype=bool)
    for i in range(x.shape[-1]):
        totals[head[..., i]] = 0
        totals += x[..., i]
        resets |= head[..., i]

    exchanges = []

    def capture(distance):
        if watch is not None:
            exchanges.append(Exchange(distance, _words(totals[watch]), _flags(resets[watch])))

    capture(0)
    for step in DISTANCES:
        current = totals[..., step:]
        peer = totals[..., :-step]
        # All reads at a distance see the same previous lane vector.
        current[...] = np.where(resets[..., step:], current, peer+current)
        resets[..., step:] = resets[..., step:] | resets[..., :-step]
        capture(step)
    return totals, resets, tuple(exchanges)


def _incoming(x, head, totals, resets, carry):
    """Vectorize many waves without changing a producer's accumulation order.

    Only complete waves feed a subsequent wave in this batch. For
    each of them lane seven receives the sum through lane six (one
    rounded packet summary), then sequentially accumulates its own
    packet. These additions compose the entire inter-wave recurrence.
    """
    rows, waves, _, chunk = x.shape
    prefix = np.empty((rows, waves), dtype=x.dtype)
    prefix[:, 0] = carry
    if waves > 1:
        shape = (rows, waves-1, 1+chunk)
        data = np.empty(shape, dtype=x.dtype)
        flags = np.empty(shape, dtype=bool)
        data[..., 0] = totals[:, :-1, -2]
        data[..., 1:] = x[:, :-1, -1, :]
        flags[..., 0] = resets[:, :-1, -2]
        flags[..., 1:] = head[:, :-1, -1, :]
        out = np.empty_like(data)
        _window(data.reshape(-1), flags.reshape(-1), carry, 0,
                (waves-1)*(1+chunk), 0, False, out.reshape(-1))
        prefix[:, 1:] = out[..., -1]
    incoming = np.empty_like(totals)
    incoming[..., 0] = prefix
    previous = totals[..., :-1]
    incoming[..., 1:] = np.where(resets[..., :-1], previous, prefix[..., None]+previous)
    return incoming


def _publish(p, x, head, incoming):
    running = incoming.copy()
    result = np.empty_like(x)
    for j in range(x.shape[-1]):
        running[head[..., j]] = 0
        if p.exclusive:
            result[..., j] = running
        running += x[..., j]
        if not p.exclusive:
            result[..., j] = running
    return running, result


def _batch(program, args, rows, wave, count, carry, watch, output):
    p, grid = program.problem, program.grid
    first = int(rows[0])
    slot = None
    if watch and first <= watch.row <= rows[-1] and wave <= watch.wave < wave+count:
        slot = (watch.row-first, watch.wave-wave)
    start = wave*grid.stride
    width = min(p.width-start, count*grid.stride)
    x, head = _operands(grid, args, rows, start, count, carry.dtype)
    totals, resets, exchanges = _pack(x, head, slot)
    incoming = _incoming(x, head, totals, resets, carry)
    end, result = _publish(p, x, head, incoming)
    values = result.reshape(len(rows), -1)[:, :width]
    if p.output.dtype.integral:
        lo, hi = DType.I32.bounds
        bad = np.flatnonzero((values < lo) | (values > hi))
        if len(bad):
            row, col = divmod(int(bad[0]), width)
            route = grid.route(p.logical(row+first, start+col))
            raise Overflow(route, int(values[row, col]))
    output[first:first+len(rows), start:start+width] = values
    trace = None
    if slot is not None:
        live = grid.live(watch.wave)
        trace = Trace(watch.row, watch.wave, live, grid.producer(watch.wave), program.precision,
                      _words(x[slot])[:live], _flags(head[slot])[:live], exchanges,
                      _words(incoming[slot]), _words(end[slot]), _words(result[slot])[:live])
    tail = end[:, -1, grid.producer(wave+count-1)].copy()
    return tail, int(head.sum()), trace


def replay(program: Program, operands: tuple[Tensor, ...], *, limits=Limits(),
           packet_cells=65536, watch: Watch | None = None):
    """Run the admitted arithmetic network and optionally retain one wave of register evidence."""
    if type(program) is not Program or type(limits) is not Limits:
        raise InvalidIR("expected a scan program and reference limits")
    p, grid = program.problem, program.grid
    p.validate(operands)
    limits.check_node(p.operation, p.inputs)
    if program.cost.work > limits.max_work:
        raise InvalidIR("scheduled scan exceeds replay work limit")
    integer(packet_cells, "scan packet cells", grid.stride, MAX_CELLS)
    if watch is not None:
        if type(watch) is not Watch:
            raise InvalidIR("expected a scan wave watch")
        watch.check(grid)
    nr = max(1, packet_cells//(grid.waves*grid.stride))
    dtype = {"fp32": np.float32, "fp64": np.float64, "i64": np.int64}[program.precision]
    output = np.empty((p.rows, p.width), dtype=storage_dtype(p.output.dtype))
    resets = batches = peak = 0
    captured = None
    with np.errstate(invalid="ignore", over="ignore", under="ignore"):
        for first in range(0, p.rows, nr):
            rows = np.arange(first, min(p.rows, first+nr), dtype=np.int64)
            carry = _seed(p, operands, rows, dtype)
            take = packet_cells//(grid.stride*len(rows))
            for wave in range(0, grid.waves, take):
                count = min(take, grid.waves-wave)
                carry, flags, trace = _batch(program, operands, rows, wave, count, carry, watch, output)
                resets += flags
                batches += 1
                peak = max(peak, count*grid.stride*len(rows))
                if trace is not None:
                    captured = trace
    ordered = output[:, ::-1] if p.reverse else output
    data = np.moveaxis(ordered.reshape(*p.batch, p.width), -1, p.axis)
    tensor = Tensor.from_array(data, p.output)
    record = Receipt(p.rows, p.width, grid.waves, grid.chunk, program.precision, resets,
                     batches, peak, tensor.digest())
    return Evaluation(tensor, record, captured)
