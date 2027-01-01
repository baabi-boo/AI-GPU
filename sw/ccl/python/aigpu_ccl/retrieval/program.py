# SPDX-License-Identifier: Apache-2.0
"""Exhaustive nearest-row retrieval and hard-negative training on distributed table shards."""

from __future__ import annotations

from dataclasses import dataclass
import struct

import numpy as np

from .._util import choice, instance, integer
from ..embedding import Embedding, Limits as RoutingLimits, Table, Tape
from ..embedding.inputs import immutable, indices
from ..group import Group
from ..managed import Budget, Receipt
from ..managed.protocol import Transaction
from ..sparse import State
from ..training.rules import real
from ..transport import Call
from . import dispatch, loss, operands, ranking, scorer
from .exchange import Exchange, Work
from .request import Batch, Limits
from .scorer import Scorer


_METRICS = ("dot", "cosine", "l2")


@dataclass(frozen=True, slots=True, eq=False)
class Matches:
    """Top rows for the local queries. Suffix padding uses row -1 and score -infinity."""

    ids: np.ndarray
    scores: np.ndarray
    counts: np.ndarray
    metric: str
    table: Table

    @property
    def k(self):
        return self.ids.shape[1]

    def ranks(self, targets):
        """Return one-based target positions or zero when the target was absent."""
        rows = indices(targets, "targets", self.table.rows - 1)
        if rows.shape != self.counts.shape:
            raise ValueError("one target per local query is required")
        matches = self.ids == rows.astype("i8")[:, None]
        return np.where(np.any(matches, axis=1), np.argmax(matches, axis=1) + 1, 0)

    def packed(self):
        """Return (offsets, ids) for an unpadded ragged lookup or exclusion list."""
        offsets = np.empty(self.counts.size + 1, dtype=np.intp)
        offsets[0] = 0
        np.cumsum(self.counts, out=offsets[1:])
        return offsets, self.ids[self.ids >= 0]


@dataclass(frozen=True, slots=True, eq=False)
class Search:
    """One completed distributed search. Work counts are local to the caller's rank."""

    matches: Matches
    work: Work
    receipt: Receipt
    context: bytes


@dataclass(frozen=True, slots=True, eq=False)
class Training:
    """A sampled softmax over the target and up to k negatives for each local query.

    Pass tape and objective.rows to the sparse optimizer. Use
    objective.queries to propagate into the query encoder. The two
    derivatives already include division by the global query count.
    """

    matches: Matches
    work: Work
    receipt: Receipt
    objective: loss.Objective
    tape: Tape
    offsets: np.ndarray
    rows: np.ndarray

    @property
    def pair(self):
        """One input pair for Optimizer.step_many."""
        return self.tape, self.objective.rows


@dataclass(frozen=True, slots=True)
class Index:
    """A stateless, exhaustive search plan. Each call scans one snapshot of each owner.

    Query counts may differ across ranks. Exclude specific rows with
    a pair (offsets, ids) of integer vectors. Padding is globally
    excluded. All metrics rank larger scores first, breaking ties by
    smaller global row ID. L2 scores are negated squared distances.
    """

    table: Table
    k: int
    metric: str = "dot"
    padding: int | None = None
    block_rows: int = 512
    scorer: Scorer | None = None

    def __post_init__(self):
        instance(self.table, Table, "retrieval table")
        object.__setattr__(self, "k", integer(self.k, "k", min(self.table.rows, 65536), 1))
        if type(self.metric) is not str:
            raise TypeError("metric must be a string")
        choice(self.metric, _METRICS, "retrieval metric")
        if self.scorer is not None:
            instance(self.scorer, Scorer, "scorer")
            if self.metric == "l2":
                raise ValueError("owner engines support dot and cosine scoring only")
        if self.padding is not None:
            pad = integer(self.padding, "padding", self.table.rows - 1)
            object.__setattr__(self, "padding", pad)
        tile = integer(self.block_rows, "block rows", 1 << 20, 1)
        object.__setattr__(self, "block_rows", tile)

    @property
    def encoding(self):
        """Required source and owner scalars, independent of rank and tile dimensions."""
        return operands.encoding(self.scorer, self.table)

    def forecast(self, rank, counts, *, exclusions=None, layout=None,
                 limits=Limits(), budget=Budget()):
        """Plan one owner scan for a global batch, without reading a shard.

        Specify rank-ordered query counts and numbers of canonical
        exclusions after deduplication, target insertion and padding
        removal. Use a shard's actual layout for strided storage.
        """
        return scorer.forecast(self, rank, counts, exclusions, layout, limits, budget)

    def _state(self, state, rank):
        instance(state, State, "sparse optimizer state")
        state._check(state.layout, rank)
        if state.layout.table != self.table or state.layout.padding != self.padding:
            raise ValueError("index and sparse state must use the same table and padding")

    def _begin(self, group, comm, call, budget, kind, context, *extra):
        if type(context) is not bytes or len(context) > 1024:
            raise ValueError("retrieval context must be at most 1024 bytes")
        tx = Transaction(group, comm, call, budget, self.table.size)
        padding = self.padding if self.padding is not None else -1
        settings = struct.pack("<4sIBi", b"RET1", self.k, _METRICS.index(self.metric), padding)
        tx.agree(kind, self.table.placement.encode(), settings + scorer.signature(self.scorer),
                 context, *extra)
        return tx

    def _search(self, tx, source, batch, limits, versions):
        plan = Exchange.negotiate(self, tx, batch, limits)
        if self.scorer is None:
            work = plan.work(self)
            tx.budget.admit(work.arrays)
            limits.links.admit(work.volume)
            integer(work.products, "owner coordinate products", limits.products)
            queries, blocked = plan.gather(self, tx, batch)
            outgoing = ranking.scan(self, tx, plan, source, queries, blocked, versions)
        else:
            outgoing, blocked, work = dispatch.execute(self, tx, plan, source, batch, limits, versions)
        incoming = plan.replies(tx, outgoing)
        ids, scores, counts = ranking.merge(self, plan, incoming, blocked)
        matches = Matches(immutable(ids), immutable(scores), immutable(counts), self.metric,
                          self.table)
        return matches, work

    def search(self, group, source, queries, *, exclude=None, versions=None, context=b"",
               limits=Limits(), call=Call(), budget=Budget()):
        """Search a live or frozen managed shard, optionally protected by coherent versions."""
        with instance(group, Group, "group")._transaction() as comm:
            tx = self._begin(group, comm, call, budget, b"RQRY", context)
            batch = Batch.prepare(self.table, self.padding, queries, exclude, None, False,
                                  limits, tx.budget, self.encoding)
            matches, work = self._search(tx, source, batch, limits, versions)
            tx.barrier("retrieved")
            return Search(matches, work, tx.receipt(), context)

    def evaluate(self, group, state, queries, *, exclude=None, limits=Limits(), call=Call(),
                 budget=Budget()):
        """Use a sealed model shard and agree on the complete optimizer history."""
        with instance(group, Group, "group")._transaction() as comm:
            self._state(state, group.rank)
            tx = self._begin(group, comm, call, budget, b"REVL", state.identity)
            batch = Batch.prepare(self.table, self.padding, queries, exclude, None, False,
                                  limits, tx.budget, self.encoding)
            matches, work = self._search(tx, state._weights, batch, limits, None)
            tx.barrier("evaluated")
            return Search(matches, work, tx.receipt(), state.identity)

    def train(self, group, state, queries, targets, *, exclude=None, margin=0.0,
              temperature=1.0, limits=Limits(), routing=RoutingLimits(), call=Call(),
              budget=Budget()):
        """Mine hard negatives from the current state and differentiate a sampled dot-product loss.

        Each query scores one positive target and its best eligible
        negatives. The margin increases negative logits before
        temperature scaling. The optimizer state remains unchanged.
        """
        with instance(group, Group, "group")._transaction() as comm:
            self._state(state, group.rank)
            if self.metric != "dot":
                raise ValueError("hard-negative training requires dot product scores")
            gap = real(margin, "margin")
            scale = real(temperature, "temperature", positive=True)
            tx = self._begin(group, comm, call, budget, b"RNEG", state.identity,
                             struct.pack("<dd", gap, scale))
            return self._train(tx, state, queries, targets, exclude, limits, routing, scale, gap)

    def _train(self, tx, state, queries, targets, exclude, limits, routing, scale, gap):
        batch = Batch.prepare(self.table, self.padding, queries, exclude, targets, True,
                              limits, tx.budget, self.encoding)
        matches, work = self._search(tx, state._weights, batch, limits, None)
        objective, tape, offsets, rows = self._loss(tx, state, batch, matches, work,
                                                    routing, scale, gap)
        tx.barrier("differentiated")
        return Training(matches, work, tx.receipt(), objective, tape, offsets, rows)

    def _loss(self, tx, state, batch, matches, work, routing, scale, margin):
        total = int(matches.counts.sum(dtype=np.uint64)) + batch.size
        width = self.table.width
        # Reserve the retained answers, ragged row vectors, query
        # reductions, FP64 seed storage and one row of temporaries.
        extra = (24 * batch.size * self.k + 32 * batch.size
                 + total * (48 + 24 * width) + batch.size * width * 40
                 + (width * 64 if batch.size else 0))
        if self.encoding.queries != "f32":
            extra += batch.size * width * 4
        tx.budget.admit(extra + 1)
        offsets, rows = loss.requests(batch.labels, matches)
        lookup = Embedding(self.table, padding=self.padding)
        with tx.reserve(extra):
            vectors, tape = lookup._lookup(tx, state._weights, rows, None, None, None,
                                           state.identity, routing)
        objective = loss.differentiate(tx, operands.floats(batch.queries, tx), offsets, vectors,
                                       work.total_queries, scale, margin)
        return objective, tape, immutable(offsets), immutable(rows)
