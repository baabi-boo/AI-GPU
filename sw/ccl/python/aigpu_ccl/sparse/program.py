# SPDX-License-Identifier: Apache-2.0
"""Train a sparse sharded table with coordinated owner updates and portable checkpoints."""

from __future__ import annotations

from contextlib import ExitStack, nullcontext
from dataclasses import dataclass
import struct

from aigpu_drm import Lease

from .._util import instance
from ..embedding import Embedding, Forward, Limits
from ..group import Group
from ..managed import Budget, Checkpoint
from ..managed.protocol import Transaction
from ..replicated import buffers
from ..training import arithmetic
from ..training.layout import PACKING
from ..training.state import lineage
from ..transport import Call
from . import reduction
from .layout import CONTROL, Layout
from .rules import Policy
from .state import Observation, State, Step


@dataclass(frozen=True, slots=True, init=False)
class Optimizer:
    """Sparse state transitions over row-sharded managed embedding tables.

    The model is never replicated. A lookup retains its state identity
    on a tape. A step consumes one or more such tapes collectively,
    exchanging sparse gradients and voting on each owner's candidate.
    Successful transitions publish new, sealed owner-local storage.
    """

    layout: Layout

    def __init__(self, table, policy=Policy(), *, padding=None):
        object.__setattr__(self, "layout", Layout(table, policy, padding))

    @property
    def table(self):
        return self.layout.table

    @property
    def policy(self):
        return self.layout.policy

    @property
    def size(self):
        return self.table.size

    def storage(self, rank):
        """Logical and page-rounded charges for one newly published owner state."""
        return self.layout.requirements(rank)

    def _begin(self, group, comm, call, budget, kind, state=None):
        tx = Transaction(group, comm, call, budget, self.size)
        fields = ()
        if state is not None:
            instance(state, State, "state")._check(self.layout, tx.rank)
            fields = (struct.pack("<Q", state.updates), state.identity)
        tx.agree(kind, self.layout.definition, self.layout.placement.encode(), *fields)
        return tx

    def _admit(self, tx, lease):
        instance(lease, Lease, "destination lease")
        storage = self.storage(tx.rank)
        tx.budget.admit(storage.working)
        return storage

    def _publish(self, tx, lease, fields, model, event, samples=(), loaded=None):
        if tx.rank == 0:
            fields[CONTROL] = self.layout.control(event.after)
        identity = lineage(tx, self.layout, fields)
        local = self.layout.storage.local(tx.rank)
        source = (local.upload(lease, fields, options=PACKING) if loaded is None
                  else nullcontext(loaded.shard))
        with source as data, self.table.local(tx.rank).upload(
                lease, model, options=PACKING, bits=True) as weights, ExitStack() as refs:
            state = State._new(self.layout, event.after, identity, data, weights)
            refs.enter_context(state)
            tx.barrier("published")
            output = Step(state, event, tx.receipt(), samples,
                          loaded.token if loaded is not None else None)
            refs.pop_all()
            return output

    def initialize(self, group, source, lease, *, versions=None, call=Call(), budget=Budget()):
        """Widen local model shards to FP32 masters and create the initial owner histories."""
        with instance(group, Group, "group")._transaction() as comm:
            tx = self._begin(group, comm, call, budget, b"SINI")
            self._admit(tx, lease)
            raw = buffers.capture(source, self.table.local(tx.rank), versions, budget)
            masters = arithmetic.widen(self.layout, raw, group.session._api.path)
            fields = self.layout.initialize(tx.rank, masters)
            model = arithmetic.weights(self.layout, fields, group.session._api.path)
            return self._publish(tx, lease, fields, model, Observation("initialized", 0, 0))

    def lookup(self, group, state, ids, *, pool="none", offsets=None, weights=None,
               frequency=False, average=False, limits=Limits(), call=Call(), budget=Budget()):
        """Return FP32 activations and a tape bound to this optimizer history.

        Supply sample weights on every rank, including empty arrays
        for empty batches, or omit them on every rank. Frequency and
        rank averaging are applied independently for each lookup.
        """
        with instance(group, Group, "group")._transaction() as comm:
            tx = self._begin(group, comm, call, budget, b"SGET", instance(state, State, "state"))
            plan = Embedding(self.table, pool=pool, padding=self.layout.padding,
                             weighted=weights is not None, frequency=frequency, average=average)
            result, tape = plan._lookup(tx, state._weights, ids, offsets, weights, None,
                                        state.identity, limits)
            tx.barrier("lookup")
            return Forward(result, tape, tx.receipt())

    def step(self, group, state, lookup, upstream, lease, *, call=Call(), budget=Budget()):
        """Train on one distributed lookup. Pass its Forward result or its tape."""
        return self.step_many(group, state, ((lookup, upstream),), lease, call=call, budget=budget)

    def step_many(self, group, state, inputs, lease, *, average=True, call=Call(), budget=Budget()):
        """Train once on 1 to 64 ordered (lookup, upstream) pairs from the same state.

        Average over all submitted lookups by default. Missing rows
        contribute zero. Set average=False to sum instead. The update,
        visit history and any weight decay apply once per accessed row.
        """
        with instance(group, Group, "group")._transaction() as comm:
            tx = self._begin(group, comm, call, budget, b"SSTP", instance(state, State, "state"))
            return self._step_many(tx, state, inputs, lease, average)

    def _step_many(self, tx, state, inputs, lease, average):
        storage = self._admit(tx, lease)
        proposal = reduction.reduce(tx, state, inputs, average, storage)
        if proposal.fields is None:
            with ExitStack() as refs:
                kept = refs.enter_context(state.retain())
                tx.barrier("unchanged")
                result = Step(kept, proposal.observation, tx.receipt(), proposal.samples)
                refs.pop_all()
                return result
        return self._publish(tx, lease, proposal.fields, proposal.model,
                             proposal.observation, proposal.samples)

    def save(self, group, state, *, expected, scratch=None, store=None, label="", generation=None,
             root=0, incremental=True, call=Call(), budget=Budget()):
        """Commit one portable global checkpoint using the leader's private Store and scratch."""
        with instance(group, Group, "group")._transaction() as comm:
            tx = self._begin(group, comm, call, budget, b"SSAV", instance(state, State, "state"))
            checkpoint = Checkpoint(self.layout.storage, root)
            return checkpoint._save(tx, state._data, expected=expected, scratch=scratch, store=store,
                                    generation=generation, label=label, versions=None,
                                    incremental=incremental)

    def restore(self, group, lease, *, store=None, revision=0, generation=None, root=0,
                call=Call(), budget=Budget()):
        """Restore the portable history, reshard as requested and rebuild each model shard."""
        with instance(group, Group, "group")._transaction() as comm:
            tx = self._begin(group, comm, call, budget, b"SRST")
            self._admit(tx, lease)
            checkpoint = Checkpoint(self.layout.storage, root)
            with checkpoint._load(tx, lease, store=store, revision=revision, generation=generation,
                                  packing=PACKING) as loaded:
                local = self.layout.storage.local(tx.rank)
                raw = buffers.capture(loaded.shard, local, None, budget)
                values = self.layout.unpack(raw)
                updates = self.layout.restore(tx, values)
                model = arithmetic.weights(self.layout, values, group.session._api.path)
                event = Observation("restored", updates, updates)
                return self._publish(tx, lease, values, model, event, loaded=loaded)
