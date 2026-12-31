# SPDX-License-Identifier: Apache-2.0
"""Expert-parallel dispatch with global capacity decisions at the owner ranks."""

from __future__ import annotations

from dataclasses import dataclass
from math import prod

import numpy as np

from ._candidates import Configuration, Decisions, Outbound, OwnerLoad, phase
from ._util import array, instance, integer, scalar_format
from .experts import _combine, _features
from .group import Group
from .records import Statistics
from .routing import Source, Target
from .transport import Call, Counts, Report


@dataclass(frozen=True, slots=True)
class Transfer:
    """One shape round followed by the matching all-to-all payload round."""
    metadata: Report
    payload: Report
    totals: Statistics

    @classmethod
    def _from(cls, exchange):
        return cls(exchange.metadata, exchange.result.report, exchange.result.totals)

    @property
    def socket_bytes(self):
        return sum(item.traffic.sent_bytes + item.traffic.received_bytes
                   for item in (self.metadata, self.payload))


@dataclass(frozen=True, slots=True)
class RoutingReport:
    configuration: Report
    candidates: Transfer
    decisions: Transfer
    counts: Counts


@dataclass(frozen=True, slots=True)
class ExpertBatch:
    """Grouped inputs. Use the target slices to locate each owned expert."""
    rows: np.ndarray
    transfer: Transfer


@dataclass(frozen=True, slots=True)
class Combined:
    """FP32 token results after deterministic weighted combination."""
    output: np.ndarray
    transfer: Transfer
    ready: Report


@dataclass(frozen=True, slots=True)
class LocalExpertResult:
    output: np.ndarray
    dispatch: Transfer
    combine: Transfer
    ready: Report


def _receive(rank, matrix):
    return tuple(row[rank] for row in matrix)


def _exchange(group, comm, sequence_number, stage, rows, counts, call):
    return group._exchange(comm, "all_to_all", rows, None, call, lengths=counts,
                           context=phase(sequence_number, stage))


def _sizes(rows, shape, width, limit):
    if rows * prod(shape) * width > limit:
        raise ValueError("expert tensor exceeds the local per-buffer byte limit")


def _tensor(data, rows, name):
    item = array(data, name)
    features = _features(item.shape[1:], f"{name} features")
    if item.shape[0] != rows:
        raise ValueError(f"{name} requires {rows} rows")
    return features


def _process(target, batch, function, shape, dtype):
    values = np.empty((len(batch.rows), *shape), dtype=dtype)
    for owned in target.slices:
        count = owned.stop - owned.start
        if count:
            result = function(owned.expert, batch.rows[owned.rows])
            values[owned.rows] = array(result, f"expert {owned.expert} result",
                                       dtype=dtype, shape=(count, *shape))
    return values


@dataclass(frozen=True, slots=True, eq=False)
class ExpertProgram:
    """Reusable local selection over a borrowed Group.

    Each member submits only its own token-by-lane IDs and weights.
    Positive candidates travel to their expert owner, which enforces one
    capacity across all source ranks. The source receives an acceptance
    bit per candidate before sending any activation bytes.

    Source and target permutations are immutable. The group retains
    native transfer programs under its own cache limits. All ranks must
    enter the same stage of the same prepared routing at each call.
    """

    group: Group
    source: Source
    target: Target
    loads: tuple[OwnerLoad, ...]
    report: RoutingReport
    buffer_bytes: int

    @classmethod
    def prepare(cls, group, owners, expert_ids, weights, *, capacity=None, policy="score",
                normalize=False, max_assignments=1 << 20, buffer_bytes=1 << 30, call=Call()):
        """Negotiate routing, including zero-token sources and idle destinations."""
        instance(group, Group, "group")
        with group._transaction() as comm:
            bound = integer(buffer_bytes, "buffer_bytes", lower=1)
            config = Configuration.create(group.size, owners, capacity, policy, normalize,
                                          max_assignments)
            layout = config.agree(group, comm, expert_ids, weights, call)
            number = layout.report.sequence
            local = Outbound.create(config, expert_ids, weights, group.size)
            candidates = _exchange(group, comm, number, 0, local.packets, local.counts, call)
            incoming = _receive(group.rank, candidates.request.lengths)
            selected = Decisions.select(config, layout, group.rank, candidates.output, incoming)
            decisions = _exchange(group, comm, number, 1, selected.mask, incoming, call)
            if _receive(group.rank, decisions.request.lengths) != local.counts:
                raise ValueError("candidate and decision counts disagree")
            source, outgoing = local.source(weights, decisions.output, normalize)
            agreed = group.session._counts(comm, outgoing, call)
            if agreed.incoming(group.rank) != selected.counts:
                raise ValueError("expert owners and sources disagree on accepted rows")
            report = RoutingReport(layout.report, Transfer._from(candidates),
                                   Transfer._from(decisions), agreed)
            return cls(group, source, selected.target, selected.loads, report, bound)

    @property
    def sequence(self):
        """Session-local identity established during the configuration round."""
        return self.report.configuration.sequence

    @property
    def outgoing(self):
        return self.report.counts.matrix[self.group.rank]

    @property
    def incoming(self):
        return self.report.counts.incoming(self.group.rank)

    @property
    def assigned_rows(self):
        return self.target.from_wire.size

    def _check_activations(self, shape, dtype):
        _sizes(max(self.source.rows.size, self.assigned_rows), shape, dtype.itemsize,
               self.buffer_bytes)

    def _check_returns(self, shape, dtype):
        self._check_activations(shape, dtype)
        _sizes(self.source.tokens, shape, np.dtype(np.float64).itemsize, self.buffer_bytes)

    def _transfer(self, comm, stage, packed, counts, expected, call):
        exchange = _exchange(self.group, comm, self.sequence, stage, packed, counts, call)
        if _receive(self.group.rank, exchange.request.lengths) != expected:
            raise ValueError("payload counts differ from accepted expert rows")
        return exchange.output, Transfer._from(exchange)

    def _dispatch(self, comm, inputs, call):
        shape = _tensor(inputs, self.source.tokens, "expert input")
        self._check_activations(shape, inputs.dtype)
        packed = inputs[self.source.rows]
        rows, stats = self._transfer(comm, 2, packed, self.outgoing, self.incoming, call)
        return ExpertBatch(rows[self.target.from_wire], stats)

    def _combine(self, comm, outputs, call):
        shape = _tensor(outputs, self.assigned_rows, "expert output")
        self._check_returns(shape, outputs.dtype)
        packed = outputs[self.target.to_wire]
        rows, stats = self._transfer(comm, 3, packed, self.incoming, self.outgoing, call)
        session = self.group.session
        reduced = _combine(self.source, rows, shape, session._api.path)
        # A nonfinite callback result can fail only at its source.
        # Keep the other ranks from returning before validation finishes.
        ready = session._barrier(comm, call)
        return Combined(reduced, stats, ready)

    def dispatch(self, inputs, *, call=Call()):
        """Route [tokens, *features] into this owner's contiguous expert slices."""
        with self.group._transaction() as comm:
            return self._dispatch(comm, inputs, call)

    def combine(self, outputs, *, call=Call()):
        """Return grouped outputs to sources, reduce lanes and synchronize."""
        with self.group._transaction() as comm:
            return self._combine(comm, outputs, call)

    def run(self, inputs, expert, *, output_shape=None, output_dtype=None, call=Call()):
        """Call expert(global_id, contiguous_rows) once per nonempty local expert.

        The session remains reserved throughout. Use an independent
        subgroup for any collective inside the expert implementation.
        A local callback failure interrupts waiting peers.
        """
        with self.group._transaction() as comm:
            if not callable(expert):
                raise TypeError("expert must be callable")
            batch = self._dispatch(comm, inputs, call)
            shape = (batch.rows.shape[1:] if output_shape is None
                     else _features(output_shape, "expert output shape"))
            dtype = batch.rows.dtype if output_dtype is None else np.dtype(output_dtype)
            scalar_format(dtype)
            self._check_returns(shape, dtype)
            outputs = _process(self.target, batch, expert, shape, dtype)
            combined = self._combine(comm, outputs, call)
            return LocalExpertResult(combined.output, batch.transfer, combined.transfer,
                                     combined.ready)
