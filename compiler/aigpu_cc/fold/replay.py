# SPDX-License-Identifier: Apache-2.0
"""Numerical replay of lane packets, shuffle phases and warp leaders.

The CPU evaluator traverses the actual row and reduction axes with
the input's physical strides. It folds independent rows in bounded
packets and avoids expanding an entire BF16 input or top-k ranking
matrix. The retained output uses the declared TensorIR element type.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

from ..ir import ArithmeticFault, DType, InvalidIR, Tensor
from ..ir.tensor import storage_dtype
from ..ir.types import integer
from ..reference import Limits
from .problem import EXTREMA, LOGICAL, SELECTION
from .schedule import Program


CELLS = 1 << 16
_DTYPES = {"i64": "<i8", "i32": "<i4", "u32": "<u4", "fp64": "<f8", "fp32": "<f4"}


@dataclass(frozen=True, slots=True)
class Watch:
    row: int
    iteration: int = 0

    def check(self, problem):
        integer(self.row, "watched row", 0, problem.rows-1)
        integer(self.iteration, "watched pass", 0, problem.passes-1)


@dataclass(frozen=True, slots=True)
class Step:
    """Winning pair or arithmetic partial for each retained subtree, before output narrowing."""

    scope: str
    distance: int
    values: tuple[str, ...]
    indices: tuple[int | None, ...]

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Trace:
    watch: Watch
    precision: str
    steps: tuple[Step, ...]

    def describe(self):
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Receipt:
    rows: int
    width: int
    workers: int
    chunk: int
    passes: int
    precision: str
    groups: int
    packets: int
    fetched: int
    stored: int
    result_sha256: str


@dataclass(frozen=True, slots=True)
class Evaluation:
    output: Tensor
    receipt: Receipt
    trace: Trace | None

    def describe(self):
        return {"receipt": asdict(self.receipt), "trace": self.trace.describe() if self.trace else None}


def _offsets(values, dimensions, spec):
    ordinal = values
    offsets = np.zeros_like(ordinal)
    for axis in reversed(dimensions):
        ordinal, digit = divmod(ordinal, spec.shape[axis])
        offsets += digit*spec.strides[axis]
    return offsets


def _numeric(words, dtype, source):
    if source is DType.BF16:
        words = (words.astype("<u4") << 16).view("<f4")
    return words.astype(dtype, copy=False)


def _canonical(values):
    # RISC-V arithmetic produces the canonical positive quiet NaN.
    # Extrema selection instead copies the winning raw storage bits.
    if values.dtype.kind == "f":
        np.copyto(values, np.nan, where=np.isnan(values))
    return values


class _Packets:
    """Generate at most the admitted number of physical sample addresses per packet."""

    def __init__(self, program, source, budget):
        self.grid = program.grid
        self.p = program.problem
        self.dtype = np.dtype(_DTYPES[program.precision])
        self.raw = np.frombuffer(source.data, dtype=storage_dtype(self.p.source.dtype))
        self.depth = self.grid.visits(0)
        # Prefer large contiguous depth windows while retaining a
        # reasonable row batch when a single packet would not fit.
        cap = integer(budget, "replay packet elements", self.grid.workers, CELLS)
        self.rows = min(self.p.rows, max(1, cap//(self.grid.workers*self.depth)))
        self.window = min(self.depth, cap//(self.rows*self.grid.workers))
        self.packets = self.fetched = 0

    def base(self, first, stop=None):
        end = self.p.rows if stop is None else stop
        batch = np.arange(first, min(first+self.rows, end), dtype=np.int64)
        return _offsets(batch, self.p.free, self.p.source)

    def samples(self, base):
        workers = np.arange(self.grid.workers, dtype=np.int64)
        for start in range(0, self.depth, self.window):
            indices = np.arange(start, min(start+self.window, self.depth), dtype=np.int64)
            cycle, inner = divmod(indices, self.grid.chunk)
            position = (workers[:, None]*self.grid.chunk + cycle*self.grid.stride + inner)
            valid = position < self.p.width
            offsets = _offsets(np.where(valid, position, 0), self.p.axes, self.p.source)
            words = self.raw[base[:, None, None]+offsets]
            values = _numeric(words, self.dtype, self.p.source.dtype)
            self.packets += 1
            self.fetched += int(valid.sum())*len(base)
            yield position, valid, values

    def winner(self, base, indices):
        self.fetched += len(base)
        return self.raw[base+_offsets(indices, self.p.axes, self.p.source)]


def _local_sum(stream, base, mean):
    shape = (len(base), stream.grid.workers)
    carry = np.zeros(shape, dtype=stream.dtype)
    for _, valid, values in stream.samples(base):
        if mean is not None:
            values -= mean[:, None, None]
            np.square(values, out=values)
        partial = np.empty((*shape, values.shape[-1]+1), dtype=stream.dtype)
        partial[..., 0] = carry
        partial[..., 1:] = np.where(valid, values, 0)
        # Accumulate with the previous carry as the first addend. Do
        # not independently sum windows and then combine them.
        np.add.accumulate(partial, axis=-1, dtype=stream.dtype, out=partial)
        carry[:] = partial[..., -1]
    return _canonical(carry), None


def _local_logic(stream, base):
    all_items = stream.p.kind == "all"
    result = np.full((len(base), stream.grid.workers), int(all_items), dtype=stream.dtype)
    for _, valid, values in stream.samples(base):
        if all_items:
            result &= np.all(~valid | values.astype(bool), axis=-1)
        else:
            result |= np.any(valid & values.astype(bool), axis=-1)
    return result, None


def _better(p, best, chosen, alt, other):
    """Same total order in a local pass and each butterfly phase."""
    alt_nan = np.isnan(alt)
    best_nan = np.isnan(best)
    wins = (alt > best) if p.largest else (alt < best)
    ties = (other < chosen) if p.stable_first else (other > chosen)
    ordered = wins | ((alt == best) & ties)
    # First unordered value beats all ordered candidates, independently
    # of which lane visited each index or how many rounds they took.
    prefer = np.where(alt_nan, ~best_nan | (other < chosen), ~best_nan & ordered)
    take = (other != p.width) & ((chosen == p.width) | prefer)
    return np.where(take, alt, best), np.where(take, other, chosen)


def _local_select(stream, base, previous):
    p = stream.p
    shape = (len(base), stream.grid.workers)
    best = np.zeros(shape, dtype=stream.dtype)
    chosen = np.full(shape, p.width, dtype=np.int64)
    if stream.dtype.kind == "f":
        neutral = -np.inf if p.largest else np.inf
    else:
        limits = np.iinfo(stream.dtype)
        neutral = limits.min if p.largest else limits.max
    extreme = np.max if p.largest else np.min
    for position, valid, values in stream.samples(base):
        if p.kind == "topk_indices" and (np.isnan(values) & valid).any():
            raise ArithmeticFault("top-k input contains NaN")
        if previous is not None:
            prior, rank = (value[:, None, None] for value in previous)
            after = values < prior if p.largest else values > prior
            valid = valid & (after | ((values == prior) & (position > rank)))
        peak = extreme(np.where(valid, values, neutral), axis=-1, keepdims=True)
        selected = valid & (values == peak)
        if p.stable_first:
            index = selected.argmax(axis=-1)
        else:
            index = values.shape[-1]-1-selected[..., ::-1].argmax(axis=-1)
        bad = np.isnan(values) & valid
        index = np.where(bad.any(axis=-1), bad.argmax(axis=-1), index)
        find = index[..., None]
        alt = np.take_along_axis(values, find, axis=-1)[..., 0]
        other = np.take_along_axis(position[None, ...], find, axis=-1)[..., 0]
        other = np.where(valid.any(axis=-1), other, p.width)
        best, chosen = _better(p, best, chosen, alt, other)
    return best, chosen


def _observe(trace, row, p, scope, distance, values, indices):
    if row is None:
        return
    line = values[row].reshape(-1)
    n = line.dtype.itemsize
    words = tuple(f"0x{int(word):0{2*n}x}" for word in line.view(f"<u{n}"))
    offsets = () if indices is None else tuple(None if i == p.width else int(i)
                                              for i in indices[row].reshape(-1))
    trace.append(Step(scope, distance, words, offsets))


def _halves(p, values, indices, scope, trace, row):
    """Pair the lower and upper half repeatedly, retaining the leader's dependency tree."""
    while values.shape[-1] > 1:
        distance = values.shape[-1]//2
        left, right = values[..., :distance], values[..., distance:]
        if indices is not None:
            values, indices = _better(p, left, indices[..., :distance], right, indices[..., distance:])
        elif p.kind == "all":
            values = left & right
        elif p.kind == "any":
            values = left | right
        else:
            values = _canonical(left+right)
        _observe(trace, row, p, scope, distance, values, indices)
    return values[..., 0], None if indices is None else indices[..., 0]


def _round(stream, base, previous, mean, trace, row):
    p = stream.p
    if p.kind in SELECTION:
        values, indices = _local_select(stream, base, previous)
    elif p.kind in LOGICAL:
        values, indices = _local_logic(stream, base)
    else:
        values, indices = _local_sum(stream, base, mean)
    _observe(trace, row, p, "lane", 0, values, indices)
    shape = (len(base), stream.grid.warps, 8)
    values = values.reshape(shape)
    if indices is not None:
        indices = indices.reshape(shape)
    values, indices = _halves(p, values, indices, "warp", trace, row)
    values, indices = _halves(p, values, indices, "row", trace, row)
    if indices is not None and (indices == p.width).any():
        raise InvalidIR("no reduction winner")
    return values, indices


def _batch(stream, first, output, trace, watch):
    p = stream.p
    base = stream.base(first)
    prior = mean = None
    target = output[first:first+len(base)]
    for iteration in range(p.passes):
        row = None
        if watch and watch.iteration == iteration and first <= watch.row < first+len(base):
            row = watch.row-first
        values, chosen = _round(stream, base, prior, mean, trace, row)
        if p.kind == "variance" and iteration == 0:
            mean = values / stream.dtype.type(p.width)
            continue
        if p.kind in ("mean", "variance"):
            values = _canonical(values / stream.dtype.type(p.width-p.adjustment))
        if p.kind in EXTREMA:
            target[:, 0] = stream.winner(base, chosen)
        elif p.kind == "topk_indices":
            target[:, iteration] = chosen
            prior = values, chosen
        elif chosen is not None:
            target[:, 0] = chosen
        else:
            if p.checked_store:
                lo, hi = p.output.dtype.bounds
                if ((values < lo) | (values > hi)).any():
                    raise ArithmeticFault("sum exceeds signed 32-bit range")
            target[:, 0] = values


def _check(program, source, limits):
    if type(program) is not Program or type(limits) is not Limits:
        raise InvalidIR("expected a checked fold and reference limits")
    p = program.problem
    if type(source) is not Tensor or source.type != p.source:
        raise InvalidIR("wrong reduction operand")
    limits.check_node(p.operation, (p.source,))
    if program.replay_work > limits.max_work:
        raise InvalidIR("cooperative reduction exceeds reference work budget")
    return p


def winning_positions(program, source, first, stop, limits):
    """Recover data-dependent final extrema accesses for a bounded row slice."""
    p = _check(program, source, limits)
    if p.kind not in EXTREMA:
        raise InvalidIR("winner accesses require value extrema")
    integer(first, "first winner", 0, p.rows-1)
    integer(stop, "winner limit", first+1, p.rows)
    stream = _Packets(program, source, CELLS)
    result = np.empty(stop-first, dtype="<i4")
    with np.errstate(invalid="ignore"):
        for start in range(first, stop, stream.rows):
            base = stream.base(start, stop)
            _, chosen = _round(stream, base, None, None, [], None)
            result[start-first:start-first+len(chosen)] = chosen
    return result


def replay(program: Program, source: Tensor, *, watch=None, limits=Limits(), packet_cells=CELLS) -> Evaluation:
    """Compute scheduled results on the host with one optional row/pass trace."""
    p = _check(program, source, limits)
    if watch is not None:
        if type(watch) is not Watch:
            raise InvalidIR("expected a watched row and iteration")
        watch.check(p)
    trace = []
    stream = _Packets(program, source, packet_cells)
    result = np.empty((p.rows, p.columns), dtype=storage_dtype(p.output.dtype))
    groups = 0
    with np.errstate(over="ignore", invalid="ignore", under="ignore"):
        for first in range(0, p.rows, stream.rows):
            _batch(stream, first, result, trace, watch)
            groups += 1
    if p.kind == "topk_indices":
        result = np.moveaxis(result.reshape(p.batch+(p.columns,)), -1, p.axes[0])
    output = Tensor(p.output, result.tobytes(order="C"))
    if stream.fetched != program.cost.reads or output.type.numel != program.cost.writes:
        raise InvalidIR("replayed global traffic does not match the reduction plan")
    receipt = Receipt(p.rows, p.width, program.grid.workers, program.grid.chunk, p.passes,
                      program.precision, groups, stream.packets, stream.fetched, output.type.numel, output.digest())
    return Evaluation(output, receipt, Trace(watch, program.precision, tuple(trace)) if watch else None)
