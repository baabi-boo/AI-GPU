# SPDX-License-Identifier: Apache-2.0
"""End-to-end next-item recommendation on a sharded, collectively updated table."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass, replace
import struct

import numpy as np

from .. import embedding, evaluation, retrieval, sparse
from .._util import instance
from ..checkpoint import Encoding, Schema, Vault
from ..elastic import Limits as Recovery
from ..group import Group
from ..managed import Budget
from ..retrieval.scorer import signature
from ..transport import Call
from . import initial, prediction, settings
from .dataset import Sessions
from .results import Activity, Counts, Step, Validation
from .schedule import Schedule, partition
from .settings import Options, Resources


def _training_charge(result):
    """Keep the second lookup tape and its retained loss arrays live through the update."""
    matches = result.matches
    objective = result.objective
    arrays = (matches.ids, matches.scores, matches.counts, result.offsets, result.rows,
              objective.local, objective.queries, objective.rows)
    return result.tape.work.forward_bytes + sum(value.nbytes for value in arrays)


def _evaluation_limits(overall, resources):
    """Enforce both the caller's search limits and the evaluation-specific ceilings."""
    first, second = overall.batch, resources.search
    batch = retrieval.Limits(queries=min(first.queries, second.queries),
                             exclusions=min(first.exclusions, second.exclusions),
                             products=min(first.products, second.products),
                             links=first.links.intersect(second.links))
    return replace(overall, batch=batch)


@dataclass(frozen=True, slots=True, init=False)
class Trainer:
    """One tied table serves as both the history encoder and the candidate catalog.

    A training step consumes one global batch. The immutable input
    state and the owned output are independent. A numerical veto
    leaves the optimizer clock and therefore the data cursor unchanged.
    """

    optimizer: sparse.Optimizer
    sessions: Sessions
    options: Options
    schedule: Schedule
    identity: bytes

    def __init__(self, optimizer, sessions, options=Options(), *, shuffle_bytes=256 << 20):
        instance(optimizer, sparse.Optimizer, "sparse optimizer")
        instance(sessions, Sessions, "sessions")
        instance(options, Options, "options")
        if isinstance(optimizer.policy.method, sparse.FTRL):
            raise ValueError("FTRL starts at zero, which cannot train tied dot products")
        if sessions.rows != optimizer.table.rows:
            raise ValueError("corpus and table row counts differ")
        if sessions.minimum > options.context.width:
            raise ValueError("history window is shorter than the required prefix")
        padding = optimizer.layout.padding
        if padding is not None:
            if sessions.rows < 3:
                raise ValueError("at least two non-padding items are required")
            items = sessions.items
            for start in range(0, len(items), 65536):
                if np.any(items[start:start + 65536] == padding):
                    raise ValueError("sessions may not contain padding events")
        schedule = Schedule(sessions.training, options.batch_size, options.seed, shuffle_bytes)
        object.__setattr__(self, "optimizer", optimizer)
        object.__setattr__(self, "sessions", sessions)
        object.__setattr__(self, "options", options)
        object.__setattr__(self, "schedule", schedule)
        object.__setattr__(self, "identity", options.identity(sessions, schedule, optimizer))

    @property
    def table(self):
        return self.optimizer.table

    @property
    def negatives(self):
        """Maximum negative count before optional history exclusions."""
        capacity = self.table.rows - 1 - int(self.optimizer.layout.padding is not None)
        return min(self.options.negatives, capacity)

    def label(self, updates):
        """Portable revision label for this recipe at a successful-update boundary."""
        return settings.label(self.identity, updates)

    def initialize(self, group, lease, *, seed, radius=0.125, budget=Budget(), call=Call()):
        """Create owner-local uniform FP32 masters, then round the forward table once."""
        with instance(group, Group, "group")._transaction() as comm:
            tx = self.optimizer._begin(group, comm, call, budget, b"RINI")
            return initial.initialize(self, tx, lease, seed, radius)

    def _enter(self, group, comm, call, budget, kind, state, resources=Resources()):
        instance(resources, Resources, "resources")
        tx = self.optimizer._begin(group, comm, call, budget, kind,
                                   instance(state, sparse.State, "sparse state"))
        tx.agree(b"RSEQ", self.identity + signature(resources.scorer))
        return tx

    def _encoder(self):
        return embedding.Embedding(self.table, padding=self.optimizer.layout.padding, pool="sum",
                                   weighted=True)

    def _index(self, depth, resources):
        return retrieval.Index(self.table, depth, padding=self.optimizer.layout.padding,
                               block_rows=resources.block_rows, scorer=resources.scorer)

    def _encode(self, tx, state, examples, resources):
        return self._encoder()._lookup(tx, state._weights, examples.ids, examples.offsets,
                                       examples.weights, None, state.identity, resources.routing)

    def _batch(self, tx, ordinals, validation, resources):
        with tx.reserve(ordinals.nbytes) as available:
            return self.sessions.batch(ordinals, validation=validation, context=self.options.context,
                                       max_tokens=resources.routing.tokens, max_bytes=available.arrays)

    def _update(self, tx, state, lease, window, examples, resources):
        options = self.options
        queries, tape = self._encode(tx, state, examples, resources)
        index = self._index(self.negatives, resources)
        with tx.reserve(tape.work.forward_bytes):
            mined = index._train(tx, state, queries, examples.targets, examples.exclusions,
                                 resources.search, resources.routing, options.temperature, options.margin)
            if mined.work.total_queries != window.size or mined.work.local_queries != window.local_size:
                raise ValueError("sampled query count differs from scheduled batch")
            counts = Counts.measure(self, tx, state.updates, examples, mined.matches)
            activity = Activity(tape.work, mined.work, mined.tape.work)
            # The two derivatives already include division by the
            # global target count. Add them once before clipping.
            inputs = ((tape, mined.objective.queries), mined.pair)
            with tx.reserve(_training_charge(mined)), ExitStack() as live:
                update = live.enter_context(self.optimizer._step_many(tx, state, inputs, lease, False))
                if update.observation.occurrences != counts.occurrences:
                    raise RuntimeError("optimizer occurrence count disagrees with both lookup tapes")
                result = Step(update, window, counts, mined.objective.mean, mined.objective.local,
                              mined.matches, activity)
                live.pop_all()
                return result

    def step(self, group, state, lease, *, resources=Resources(), budget=Budget(), call=Call()):
        """Encode contexts, mine hard negatives, differentiate and apply a single update.

        All phases run under one exclusive group reservation. Apply
        this method on every rank even if its source interval is empty.
        """
        with instance(group, Group, "group")._transaction() as comm:
            tx = self._enter(group, comm, call, budget, b"RNXT", state, resources)
            window = self.schedule.window(state.updates, tx.rank, tx.size)
            budget.admit(8 * window.local_size)
            ids = self.schedule.ordinals(state.updates, tx.rank, tx.size)
            batch = self._batch(tx, ids, False, resources)
            del ids
            with tx.reserve(batch.nbytes):
                return self._update(tx, state, lease, window, batch, resources)

    def evaluate(self, group, state, *, cutoffs=(1,), capacity=128, keep=False,
                 resources=Resources(), evaluation_limits=evaluation.Resources(),
                 budget=Budget(), call=Call()):
        """Score the holdout in chronological order, without applying any updates.

        'new' means absent from this context, 'repeat' means present.
        When excluding history items, repeated targets remain in the
        denominator. Their answers cannot be returned by the ranker.
        """
        with instance(group, Group, "group")._transaction() as comm:
            tx = self._enter(group, comm, call, budget, b"RHLD", state, resources)
            instance(evaluation_limits, evaluation.Resources, "evaluation limits")
            evaluation_limits = _evaluation_limits(evaluation_limits, resources)
            if type(keep) is not bool:
                raise TypeError("keep must be bool")
            policy = evaluation.Policy(cutoffs, cohorts=("new", "repeat"), filtered="retain")
            index = self._index(policy.depth, resources)
            evaluator = evaluation.Evaluator(index, policy, capacity=capacity)
            tx.agree(b"RHDP", policy.encode(), struct.pack("<I", evaluator.capacity))
            start, stop = partition(self.sessions.validation, tx.rank, tx.size)
            if self.sessions.validation > evaluation_limits.queries:
                raise ValueError("holdout exceeds the global validation limit")
            budget.admit(4 * (stop - start))
            ids = np.arange(start, stop, dtype="<u4")
            batch = self._batch(tx, ids, True, resources)
            del ids
            with tx.reserve(batch.nbytes):
                queries, tape = self._encode(tx, state, batch, resources)
                encoding = tape.work
                del tape
                with tx.reserve(queries.nbytes) as label_budget:
                    targets = evaluation.Judgments.single(
                        batch.targets, cohorts=batch.repeated, max_bytes=label_budget.arrays)
                result = evaluator._run(tx, state._weights, queries, targets, batch.exclusions,
                                        None, state.identity, evaluation_limits, keep)
            return Validation(state.updates, start, stop, encoding, result)

    def recommend(self, group, state, ids, offsets, *, k, exclude=None, explain=False,
                  resources=Resources(), budget=Budget(), call=Call()):
        """Rank fresh source-local sessions with optional additive score explanations.

        Supply a flat item vector and one terminal session offset.
        Extra (offsets, ids) exclusions apply even if history items
        are eligible. The depth and explanation flag must agree on
        every rank. A rank with no sessions passes empty ids and [0].
        """
        with instance(group, Group, "group")._transaction() as comm:
            tx = self._enter(group, comm, call, budget, b"RPRE", state, resources)
            return prediction.recommend(tx, self, state, ids, offsets, k, exclude, explain, resources)

    def save(self, group, state, vault, *, expected, generation=None, leader=0, encoding=Encoding(),
             budget=Budget(), call=Call()):
        """Save the sparse state and bind the exact corpus, objective and cursor in its label."""
        with instance(group, Group, "group")._transaction() as comm:
            tx = self._enter(group, comm, call, budget, b"RSAV", state)
            instance(vault, Vault, "vault")
            schema = Schema.optimizer(self.optimizer)
            return vault._save(tx, schema, self.optimizer, state, leader=leader, encoding=encoding,
                               expected=expected, generation=generation, label=self.label(state.updates))

    def restore(self, group, lease, vault, *, updates, generation=None, leader=0, limits=Recovery(),
                budget=Budget(), call=Call()):
        """Recover the requested update boundary without depending on prior rank counts."""
        with instance(group, Group, "group")._transaction() as comm:
            tx = self.optimizer._begin(group, comm, call, budget, b"RRST")
            tx.agree(b"RSEQ", self.identity)
            instance(vault, Vault, "vault")
            schema = Schema.optimizer(self.optimizer)
            result = vault._restore(tx, schema, self.optimizer, lease, leader=leader,
                                    revision=self.label(updates), generation=generation, limits=limits)
            if result.output.updates != updates:
                result.close()
                raise ValueError("checkpoint label and optimizer clock disagree")
            return result
