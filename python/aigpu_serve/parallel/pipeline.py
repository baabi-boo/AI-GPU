# SPDX-License-Identifier: Apache-2.0
"""Wavefront execution across logical CCL stages in a single KV transaction."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import time

import numpy as np

from ..batch import Batch
from ..errors import ResourceLimit, array, check, integer, readonly, state
from ..layers import LayerStats
from ..routing import DispatchStats
from .mesh import Interval, balance_stages, partition


@dataclass(frozen=True, slots=True)
class Piece:
    index: int
    sequences: Interval
    tokens: Interval


@dataclass(frozen=True, slots=True)
class Task:
    clock: int
    stage: int
    part: int
    layers: Interval


@dataclass(frozen=True, slots=True)
class Timeline:
    pieces: tuple[Piece, ...]
    stages: tuple[Interval, ...]
    first: int

    @classmethod
    def build(cls, layout, batch, parts, *, start=0, stop=None):
        check(isinstance(batch, Batch), "pipeline expects a packed batch")
        count = min(batch.sequences, integer(parts, "microbatches", 1, 128))
        check(count > 0, "cannot schedule an empty batch")
        depth = layout.config.layers
        start = integer(start, "first layer", 0, depth)
        stop = depth if stop is None else integer(stop, "end layer", start, depth)
        interval = Interval(start, stop)
        if not interval:
            return cls((), (), 0)
        assignments = []
        # A sequence's entire query suffix stays on the same wave. This
        # leaves every KV slot with one writer and preserves causal masks.
        spans = batch.spans
        if count == 1:
            ranges = (Interval(0, batch.sequences),)
        elif batch.sequences <= 4096:
            ranges = balance_stages([s.stop - s.start for s in spans], count)
        else:
            ranges = partition(batch.sequences, count)
        for i, section in enumerate(ranges):
            tokens = Interval(spans[section.start].start, spans[section.stop - 1].stop)
            assignments.append(Piece(i, section, tokens))
        first = layout.stage(start)
        last = layout.stage(stop - 1)
        stages = tuple(item.layers.intersect(interval) for item in layout.stages[first:last + 1])
        state(sum(map(len, stages)) == len(interval), "incomplete stage cover")
        return cls(tuple(assignments), stages, first)

    @property
    def clocks(self):
        if not self.stages:
            return 0
        return len(self.stages) + len(self.pieces) - 1

    @property
    def slots(self):
        return self.clocks * len(self.stages)

    @property
    def busy(self):
        return len(self.stages) * len(self.pieces)

    @property
    def utilization(self):
        return self.busy / self.slots if self.slots else 0.

    def tick(self, clock):
        index = integer(clock, "pipeline tick", 0, self.clocks - 1)
        start = max(0, index + 1 - len(self.pieces))
        stop = min(index + 1, len(self.stages))
        # Drain downstream before issuing another microbatch into a stage.
        return tuple(Task(index, self.first + stage, index - stage, self.stages[stage])
                     for stage in range(stop - 1, start - 1, -1))

    def __iter__(self):
        for index in range(self.clocks):
            yield from self.tick(index)

    def audit(self, count):
        position = 0
        next_stage = [self.first] * len(self.pieces)
        for part in self.pieces:
            state(position == part.tokens.start and part.tokens, "pipeline token coverage is invalid")
            position = part.tokens.stop
        if self.pieces:
            state(count == position, "incorrect pipeline token count")
        for clock in range(self.clocks):
            tick = self.tick(clock)
            state(len(set(task.stage for task in tick)) == len(tick), "duplicate stage at one tick")
            for task in tick:
                state(next_stage[task.part] == task.stage, "pipeline order mismatch")
                next_stage[task.part] += 1
        state(all(stage == self.first + len(self.stages) for stage in next_stage), "unfinished pipeline")


class _Reservation:
    """Restrict an active scheduler reservation to a contiguous set of sequences."""

    def __init__(self, parent, spans):
        self._parent = parent
        self._spans = {span.work.name: span for span in spans}
        self.names = tuple(self._spans)
        self.geometry = parent.geometry
        self.count = spans[-1].stop

    def _check(self, name):
        state(self._parent.open, "expired pipeline reservation")
        state(name in self._spans, "sequence is outside microbatch")

    def ids(self, name):
        self._check(name)
        return self._parent.ids(name)

    def view(self, name):
        self._check(name)
        return self._parent.view(name)

    def positions(self, name):
        self._check(name)
        return self._parent.positions(name)

    def write_batch(self, layer, keys, values):
        array(keys, self.geometry.vector_shape(self.count), "pipeline keys")
        array(values, self.geometry.vector_shape(self.count, value=True), "pipeline values")
        for name, span in self._spans.items():
            self._parent.write(name, layer, keys[span.token_slice], values[span.token_slice])


class _Microbatch:
    def __init__(self, batch, piece):
        spans = batch.spans[piece.sequences.slice]
        origin = spans[0].logits
        self.spans = tuple(replace(span, offset=span.offset-piece.tokens.start,
                                   logits=span.logits-origin) for span in spans)
        self.count = len(piece.tokens)
        self.geometry = batch.geometry
        self.positions = batch.positions[piece.tokens.slice]
        self.token_ids = batch.token_ids[piece.tokens.slice]
        self.kv = _Reservation(batch.kv, self.spans)
        state(self.kv.count == self.count, "microbatch size mismatch")


def _merge_reports(reports):
    first = reports[0]
    if len(reports) == 1:
        return first
    costs = {}
    for item in reports:
        state(item.index == first.index and costs.keys().isdisjoint(item.attention),
              "overlapping microbatch layer reports")
        costs.update(item.attention)
    tokens = sum(report.tokens for report in reports)
    experts = [item.experts for item in reports if item.experts is not None]
    stats = None
    if experts:
        state(len(experts) == len(reports), "inconsistent expert reports")
        counts = tuple(map(sum, zip(*(e.counts for e in experts), strict=True)))
        assignments = sum(counts)
        load = max(counts) * len(counts) / assignments if assignments else 0.
        stats = DispatchStats(tokens, sum(e.calls for e in experts), assignments,
                              sum(n > 0 for n in counts), max(counts), load, counts)
    return LayerStats(first.index, tokens, costs, stats)


class _Observations:
    """Reassemble a full-layer observer event with bounded scratch memory."""

    def __init__(self, fn, shape, timeline, budget):
        self.fn = fn
        self.shape = shape
        self._pieces = len(timeline.pieces)
        self._remaining = budget
        self._buffers = {}
        self._reports = {}
        self.peak = 0
        self._budget = budget

    def collect(self, task, piece, hidden, report):
        layer = report.index
        state(layer in task.layers, "wrong layer returned from pipeline stage")
        seen = self._reports.setdefault(layer, [])
        state(len(seen) == task.part, "unordered stage results")
        seen.append(report)
        if self.fn is None:
            return
        if self._pieces == 1:
            self.fn(layer, readonly(hidden), report)
            return
        if layer not in self._buffers:
            size = self.shape[0] * self.shape[1] * 4
            check(self._remaining >= size, "pipeline observation budget exhausted", ResourceLimit)
            self._buffers[layer] = np.empty(self.shape, np.float32)
            self._remaining -= size
            self.peak = max(self.peak, self._budget - self._remaining)
        self._buffers[layer][piece.tokens.slice] = hidden
        if len(seen) == self._pieces:
            value = self._buffers.pop(layer)
            self._remaining += value.nbytes
            self.fn(layer, readonly(value), _merge_reports(seen))

    def finish(self, start, stop):
        state(not self._buffers and len(self._reports) == stop - start,
              "pipeline observers incomplete")
        results = []
        for index in range(start, stop):
            reports = self._reports[index]
            state(len(reports) == self._pieces, "lost microbatch layer report")
            results.append(_merge_reports(reports))
        return tuple(results)


@dataclass(frozen=True, slots=True)
class Run:
    clocks: int
    slots: int
    busy_slots: int
    stages: int
    microbatches: int
    token_counts: tuple[int, ...]
    transfers: int
    transfer_bytes: int
    peak_observer_bytes: int
    stage_elapsed_ns: tuple[int, ...]

    def as_record(self):
        return {**asdict(self), "scheduled_utilization": self.busy_slots / self.slots if self.slots else 0.}


class Pipeline:
    """Sequential host executor for the dependency-checked pipeline wavefront."""

    def __init__(self, tensor, layers, *, parts=1, observer_bytes=1 << 28):
        self.parts = integer(parts, "microbatches", 1, 128)
        self.observer_bytes = integer(observer_bytes, "observer bytes", 0, 1 << 50)
        self.tensor = tensor
        self.layers = layers
        self.layout = tensor.layout
        self.crossing = self.layout.mesh.stages()
        self.last = None
        self.completed = 0
        self.failures = 0

    def run(self, hidden, batch, *, start, stop, observe):
        self.last = None
        try:
            return self._execute(hidden, batch, start=start, stop=stop, observe=observe)
        except BaseException:
            self.failures += 1
            raise

    def _execute(self, hidden, batch, *, start, stop, observe):
        schedule = Timeline.build(self.layout, batch, self.parts, start=start, stop=stop)
        if not schedule.stages:
            return hidden, ()
        schedule.audit(batch.count)
        reports = _Observations(observe, hidden.shape, schedule, self.observer_bytes)
        work = [_Microbatch(batch, piece) for piece in schedule.pieces]
        activations = [hidden[part.tokens.slice] for part in schedule.pieces]
        elapsed = [0] * len(self.layout.stages)
        sent = payload = 0
        for task in schedule:
            begin = time.perf_counter_ns()
            section = work[task.part]
            values = activations[task.part]
            if task.stage != schedule.first:
                values = self.tensor.fabric.transfer(self.crossing, task.stage-1, task.stage,
                                                      values, f"pipeline/{task.stage}")
                sent += 1
                payload += values.nbytes
            for index in range(task.layers.start, task.layers.stop):
                values, report = self.layers[index](values, section)
                reports.collect(task, schedule.pieces[task.part], values, report)
            activations[task.part] = values
            elapsed[task.stage] += time.perf_counter_ns() - begin
        result = activations[0] if len(activations) == 1 else np.concatenate(activations, axis=0)
        state(result.shape == hidden.shape, "pipeline activation shape changed")
        state(sent == (len(schedule.stages) - 1) * len(schedule.pieces), "missing pipeline message")
        summary = reports.finish(schedule.stages[0].start, schedule.stages[-1].stop)
        self.last = Run(schedule.clocks, schedule.slots, schedule.busy, len(schedule.stages),
                        len(schedule.pieces), tuple(part.count for part in work), sent, payload,
                        reports.peak, tuple(elapsed))
        self.completed += 1
        return result, summary
