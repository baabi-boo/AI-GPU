# SPDX-License-Identifier: Apache-2.0
"""Batched distributed ranking, quality and catalog exposure in one group transaction."""

from __future__ import annotations

from dataclasses import dataclass
import struct

import numpy as np

from .._util import instance, integer
from ..embedding.inputs import immutable
from ..group import Group
from ..managed import Budget, Receipt, Shard
from ..retrieval import Index, Matches, Profile, Work
from ..retrieval.request import Batch
from ..sparse import State
from ..transport import Call
from . import aggregation, quality
from .dataset import Dataset
from .exposure import Catalog, Traffic
from .report import Report
from .settings import Policy, Resources, Schedule, Window


@dataclass(frozen=True, slots=True)
class Round:
    """Logical work for one rank in one global round."""

    window: Window
    search: Work
    exposure: Traffic


@dataclass(frozen=True, slots=True)
class Result:
    """Global reports and schedule with rank-local work, activity and optional matches."""

    report: Report
    schedule: Schedule
    rounds: tuple[Round, ...]
    receipt: Receipt
    matches: Matches | None
    context: bytes

    def profile(self, *, group=False):
        """Summarize owner engine activity across every round of a scored evaluation."""
        return Profile.summarize((item.search for item in self.rounds), group=group)

    @property
    def products(self):
        """Local upper bound on coordinate products across all queries."""
        return sum(item.search.products for item in self.rounds)

    @property
    def impressions(self):
        """Number of positions displayed for this rank's queries up to the deepest cutoff."""
        return sum(item.exposure.selected for item in self.rounds)

    @property
    def exposure_bytes(self):
        """Sent logical record bytes, including records addressed to the same rank."""
        return sum(item.exposure.sent_bytes for item in self.rounds)


class _Retention:
    """Optional local rankings assembled in source order from the batched results."""

    def __init__(self, index, count):
        self.index = index
        self.ids = np.empty((count, index.k), dtype="i8")
        self.scores = np.empty((count, index.k), dtype="f8")
        self.counts = np.empty(count, dtype=np.intp)

    def add(self, window, matches):
        self.ids[window.local] = matches.ids
        self.scores[window.local] = matches.scores
        self.counts[window.local] = matches.counts

    def finish(self):
        return Matches(immutable(self.ids), immutable(self.scores), immutable(self.counts),
                       self.index.metric, self.index.table)


@dataclass(frozen=True, slots=True, init=False)
class Evaluator:
    """Evaluate one immutable table generation over an uneven distributed dataset.

    All ranks must choose the same index semantics, batch capacity
    and policy. Limits, block sizes, keep and the number of examples
    are rank-local. The default policy evaluates at the index depth.
    """

    index: Index
    policy: Policy
    capacity: int

    def __init__(self, index, policy=None, *, capacity=128):
        instance(index, Index, "retrieval index")
        if policy is None:
            policy = Policy((index.k,))
        instance(policy, Policy, "policy").check(index)
        width = integer(capacity, "batch capacity", 1 << 22, 1)
        object.__setattr__(self, "index", index)
        object.__setattr__(self, "policy", policy)
        object.__setattr__(self, "capacity", width)

    def _source(self, source, rank, versions, context):
        if isinstance(source, State):
            if versions is not None or type(context) is not bytes or context:
                raise ValueError("sealed states already include their own version and context")
            self.index._state(source, rank)
            return b"REVP", source._weights, source.identity
        if instance(source, Shard, "source").local != self.index.table.local(rank):
            raise ValueError("evaluation source belongs to a different rank or table")
        return b"REVD", source, context

    def _batch(self, tx, dataset, snapshot, window, limits, reserved):
        with tx.reserve(reserved):
            query = dataset.queries[window.local]
            batch = Batch.prepare(self.index.table, self.index.padding, query,
                                  dataset.exclude(window), None, False, limits, tx.budget)
            matches, work = self.index._search(tx, snapshot, batch, limits, None)
        if work.local_queries != window.stop - window.start or work.total_queries != window.size:
            raise ValueError("queried rows differ from agreed evaluation window")
        return matches, work

    def _evaluate(self, tx, dataset, snapshot, schedule, resources, keep):
        reserved = dataset.nbytes + quality.charge(self.policy, dataset)
        if keep:
            reserved += dataset.size * (32 * self.index.k + 16)
        tx.budget.admit(reserved)
        retained = _Retention(self.index, dataset.size) if keep else None
        quality_stats = quality.Quality(self.policy)
        exposure = Catalog(self.index, self.policy, tx.rank, resources)
        completed = []
        for window in schedule.windows(tx.rank):
            matches, work = self._batch(tx, dataset, snapshot, window, resources.batch,
                                        reserved + exposure.retained)
            staging = work.local_queries * (16 * self.index.k + 8)
            tx.budget.admit(reserved + staging + exposure.charge(window))
            quality_stats.add(dataset, window, matches)
            traffic = exposure.deliver(tx, dataset, window, matches)
            if retained is not None:
                retained.add(window, matches)
            completed.append(Round(window, work, traffic))
            del matches
        report = aggregation.gather(tx, self.policy, self.index, schedule, quality_stats,
                                    exposure, reserved)
        matches = retained.finish() if retained is not None else None
        return report, tuple(completed), matches

    def run(self, group, source, queries, judgments, *, exclude=None, versions=None, context=b"",
            keep=False, call=Call(), budget=Budget(), resources=Resources()):
        """Run a full evaluation, returning only after all ranks finalize.

        source may be a live or frozen managed shard or a sparse
        optimizer State. For live shards use versions for local
        optimistic checks and context for application generation
        agreement. Query and exclusion arrays are borrowed until
        this method returns. Use keep=True for immutable matches.
        """
        with instance(group, Group, "group")._transaction() as comm:
            if type(keep) is not bool:
                raise TypeError("keep must be bool")
            instance(resources, Resources, "resources")
            kind, shard, identity = self._source(source, group.rank, versions, context)
            tx = self.index._begin(group, comm, call, budget, kind, identity, self.policy.encode(),
                                   struct.pack("<I", self.capacity))
            return self._run(tx, shard, queries, judgments, exclude, versions, identity, resources, keep)

    def _run(self, tx, shard, queries, judgments, exclude, versions, identity, resources, keep):
        dataset = Dataset.prepare(self.index, self.policy, queries, judgments, exclude,
                                  tx.budget, resources)
        plan = Schedule.agree(tx, self.index, self.policy, dataset, self.capacity, resources)
        with shard.freeze(versions=versions, limits=tx.budget.image) as snapshot:
            outcome = self._evaluate(tx, dataset, snapshot, plan, resources, keep)
            report, rounds, matches = outcome
        tx.barrier("evaluated")
        return Result(report, plan, rounds, tx.receipt(), matches, identity)
