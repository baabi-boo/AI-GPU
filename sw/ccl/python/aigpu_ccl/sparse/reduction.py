# SPDX-License-Identifier: Apache-2.0
"""Distributed sparse gradient accumulation, clipping and atomic numerical decisions."""

from __future__ import annotations

from dataclasses import dataclass
import struct

from .._util import instance, sequence
from ..embedding import Forward, RowGradient, Tape
from ..embedding import norm
from ..training.arithmetic import NumericalIssue, weights
from .layout import LIMIT
from .state import Failure, Observation
from .update import propose


_COUNTS = struct.Struct("<QQ")
_STAGES = ("", "first", "second", "velocity", "maximum", "accumulator", "linear",
           "master", "weights")


def _vote(tx, stage):
    """Return every veto in rank order. No rank publishes until all have voted."""
    records = tx._gather("proposal", bytes((_STAGES.index(stage),)))
    failures = []
    for rank, vote in enumerate(records):
        if len(vote) != 1 or vote[0] >= len(_STAGES):
            raise ValueError("invalid optimizer vote")
        if vote[0]:
            failures.append(Failure(rank, _STAGES[vote[0]]))
    return tuple(failures)


def _activity(tx, table, gradient):
    payload = _COUNTS.pack(gradient.size, sum(map(int, gradient.counts)))
    records = tx._gather("activity", payload)
    rows, tokens = 0, 0
    for rank, record in enumerate(records):
        if len(record) != _COUNTS.size:
            raise ValueError("invalid sparse activity record")
        touched, occurrences = _COUNTS.unpack(record)
        first, end = table.interval(rank)
        if touched > end - first or touched > occurrences or bool(touched) != bool(occurrences):
            raise ValueError("impossible owner row counts")
        rows += touched
        tokens += occurrences
    return rows, tokens


def _frame(tx):
    limits = tx.group.session.limits
    room = (limits.gathered_bytes - 4 * (tx.size + 1)) // tx.size
    return min(norm.PACKED_BYTES, limits.metadata_bytes, room)


def _norm(tx, gradient):
    """Gather exact owner statistics, framing even under small metadata limits."""
    local = norm.squares(gradient.values).to_bytes(norm.PACKED_BYTES, "little")
    width = _frame(tx)
    squares = [0] * tx.size
    for start in range(0, len(local), width):
        frame = local[start:start + width]
        records = tx._gather("norm", frame)
        if len(records) != tx.size or records[tx.rank] != frame:
            raise ValueError("invalid local gradient statistic")
        for rank, data in enumerate(records):
            if len(data) != len(frame):
                raise ValueError("invalid gradient statistic")
            squares[rank] |= int.from_bytes(data, "little") << (8 * start)
    table = gradient.table
    for rank, value in enumerate(squares):
        first, end = table.interval(rank)
        if value > (end - first) * table.width * norm.MAX_SQUARE:
            raise ValueError("invalid squared gradient norm")
    return norm.finish(sum(squares))


def _pair(value, state):
    tape, seed = sequence(value, "lookup and upstream", 2, 2)
    if isinstance(tape, Forward):
        tape = tape.tape
    instance(tape, Tape, "embedding tape")
    if tape.options.table != state.layout.table or tape.options.padding != state.layout.padding:
        raise ValueError("incompatible embedding lookup")
    if tape.context != state.identity:
        raise ValueError("lookup does not match the current sparse optimizer history")
    return tape, seed


def _transpose(tx, state, pairs, average):
    """Accumulate an ordered collection of tapes that all observed the same model."""
    if type(average) is not bool:
        raise TypeError("batch averaging must be bool")
    inputs = sequence(pairs, "input gradients", 64, 1)
    tx.agree(b"SBV2", struct.pack("<B?B", len(inputs), average, _frame(tx)))
    tapes = tuple(_pair(value, state) for value in inputs)
    tx.budget.admit(sum(tape.work.backward_bytes for tape, _ in tapes))
    gradients = []
    samples = []
    for tape, seed in tapes:
        gradient, local = tape._backward(tx, seed)
        gradients.append(gradient)
        samples.append(local)
    reserved = sum(item.nbytes for item in samples if item is not None)
    if len(gradients) == 1:
        return gradients[0], tuple(samples), reserved
    required = sum(item.nbytes for item in gradients) + reserved
    scratch = sum(item.size for item in gradients) * (64 + 32 * state.layout.table.width)
    tx.budget.admit(required + scratch)
    result = RowGradient.combine(gradients, average=average, max_bytes=tx.budget.arrays)
    return result, tuple(samples), reserved


@dataclass(frozen=True, slots=True)
class Proposal:
    """A local candidate. Both field mappings are absent for a globally unchanged step."""

    fields: dict | None
    model: dict | None
    observation: Observation
    samples: tuple


def reduce(tx, state, pairs, average, storage):
    """Finish every transpose and agree on scaling before reading any local optimizer slots."""
    gradient, samples, reserved = _transpose(tx, state, pairs, average)
    layout, step = state.layout, state.updates
    count = len(samples)
    rows, occurrences = _activity(tx, layout.table, gradient)
    if rows == 0:
        return Proposal(None, None, Observation("empty", step, step, count), samples)
    if step == LIMIT:
        raise OverflowError("sparse optimizer step counter exhausted")
    tx.budget.admit(storage.working + storage.proposal(gradient.size) + reserved + gradient.nbytes)
    norm = _norm(tx, gradient)
    clip = layout.policy.clip
    factor = clip / norm if clip is not None and norm > clip else 1.0
    rate = layout.policy.learning_rate(step + 1)
    fields = state._read(tx.budget)
    model = None
    error = ""
    try:
        propose(layout.policy, fields, gradient, step + 1, rate, factor)
        model = weights(layout, fields, tx.group.session._api.path)
    except NumericalIssue as problem:
        error = problem.stage
    failures = _vote(tx, error)
    if failures:
        event = Observation("skipped", step, step, count, rows, occurrences, norm, factor,
                            rate, failures)
        return Proposal(None, None, event, samples)
    event = Observation("updated", step, step + 1, count, rows, occurrences, norm, factor, rate)
    return Proposal(fields, model, event, samples)
