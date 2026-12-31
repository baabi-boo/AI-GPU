# SPDX-License-Identifier: Apache-2.0
"""Functional sharded optimizers for software-board training loops."""

from __future__ import annotations

from contextlib import ExitStack, nullcontext
from dataclasses import dataclass

from aigpu_drm import Lease

from .._util import instance
from ..group import Group
from ..managed import Budget, Checkpoint, Receipt, Shard
from ..managed.protocol import Transaction
from ..replicated import BucketLimits, Reduction, ReplicaPlan, buffers
from ..transport import Call
from . import arithmetic
from .layout import CONTROL, PACKING, Layout, Storage, unpack
from .progress import Clock, Observation
from .rules import Parameters, Scale
from .state import State, Step, lineage
from .update import Proposal, Update


@dataclass(frozen=True, slots=True)
class Evaluation:
    """Fresh model replica for evaluation, without changing the ongoing optimizer clock."""

    weights: Shard
    receipt: Receipt

    def retain(self):
        return Evaluation(self.weights.retain(), self.receipt)

    def __copy__(self):
        return self.retain()

    def close(self):
        self.weights.close()

    def __enter__(self):
        self.weights.__enter__()
        return self

    def __exit__(self, *args):
        self.close()


@dataclass(frozen=True, slots=True, init=False)
class Optimizer:
    """Shard FP32 masters and optimizer slots with the same boxes as the parameters.

    Each worker supplies full FP32 gradients for its own local batch.
    The optimizer unscales and mean-reduces them to the unique owners,
    proposes an update on those workers, then all-gathers the narrowed
    model. The previous state remains usable on any attempt, including
    when a worker vetoes the update for numerical reasons.
    """

    layout: Layout
    reduce: ReplicaPlan
    gather: ReplicaPlan

    def __init__(self, placement, parameters=Parameters(), *, accumulation=1, scale=Scale(),
                 clip=None, ema=None, limits=BucketLimits()):
        layout = Layout(placement, parameters, accumulation, scale, clip, ema)
        reduction = ReplicaPlan(layout.master, "reduce_scatter", reductions=Reduction("mean"),
                                limits=limits)
        gather = ReplicaPlan(placement, "all_gather", limits=limits)
        object.__setattr__(self, "layout", layout)
        object.__setattr__(self, "reduce", reduction)
        object.__setattr__(self, "gather", gather)

    @property
    def size(self):
        return self.layout.placement.size

    @property
    def placement(self):
        return self.layout.placement

    def gradient(self, rank):
        """Input layout for one full FP32 gradient replica at this worker."""
        return self.reduce.input(rank)

    def model(self, rank):
        """Output layout for the full replicated model at this worker."""
        return self.gather.output(rank)

    def storage(self, rank):
        """Calculate rank-private admission charges before a collective is started.

        Charge both dense collective schedules, the prior and proposed
        slot sets, a second FP32 input for unscaling, an owner gradient
        and double-precision directions. Allow up to sixteen FP64 arrays
        for transient elementwise evaluation of the largest local field.
        """
        owner = self.layout.master.local(rank)
        slot = self.layout.storage.local(rank)
        model = self.model(rank)
        gradient = self.gradient(rank)
        parameters = model.packing(PACKING).storage
        slots = slot.packing(PACKING)
        peak = max((field.nbytes for field in owner.layouts.values()), default=0)
        working = (self.reduce.work(rank).arrays + self.gather.work(rank).arrays
                   + 2 * slot.logical_bytes + gradient.logical_bytes + 3 * owner.logical_bytes
                   + 32 * peak)
        return Storage(model.logical_bytes, gradient.logical_bytes, slot.logical_bytes,
                       parameters, slots.storage if slots else 0, working)

    def _begin(self, group, comm, call, budget, kind, state=None):
        tx = Transaction(group, comm, call, budget, self.size)
        extra = ()
        if state is not None:
            instance(state, State, "state")._check(self.layout, tx.rank)
            extra = (state.clock._encode(), state.identity)
        tx.agree(kind, self.layout.definition, self.reduce.signature(),
                 self.gather.signature(), *extra)
        return tx

    def _admit(self, tx, lease):
        instance(lease, Lease, "destination lease")
        tx.budget.admit(self.storage(tx.rank).working)

    def _replica(self, tx, lease, weights):
        fields = self.gather._exchange(tx, weights)
        return self.model(tx.rank).upload(lease, fields, options=PACKING, bits=True)

    def _publish(self, tx, lease, proposal, loaded=None):
        values = proposal.slots
        clock = proposal.observation.after
        if tx.rank == 0:
            values[CONTROL] = self.layout.control(clock)
        identity = lineage(tx, self.layout, values)
        local = self.layout.storage.local(tx.rank)
        source = (local.upload(lease, values, options=PACKING) if loaded is None
                  else nullcontext(loaded.shard))
        # Reserve all result references before acknowledging success.
        with source as slots, ExitStack() as refs:
            weights = refs.enter_context(self._replica(tx, lease, proposal.weights))
            state = refs.enter_context(State._new(self.layout, clock, identity, slots))
            tx.barrier("trained")
            result = Step(state, weights, proposal.observation, tx.receipt(),
                          loaded.token if loaded is not None else None)
            refs.pop_all()
            return result

    def initialize(self, group, source, lease, *, versions=None, call=Call(), budget=Budget()):
        """Decode one rank's assigned parameter shards, then publish the initial replica."""
        with instance(group, Group, "group")._transaction() as comm:
            tx = self._begin(group, comm, call, budget, b"OINI")
            self._admit(tx, lease)
            raw = buffers.capture(source, self.placement.local(tx.rank), versions, budget)
            master = arithmetic.widen(self.layout, raw, group.session._api.path)
            slots = self.layout.initialize(tx.rank, master)
            initial = Clock.initial(self.layout.scale)
            event = Observation("initialized", initial, initial)
            weights = arithmetic.weights(self.layout, slots, group.session._api.path)
            return self._publish(tx, lease, Proposal(slots, weights, event))

    def step(self, group, state, gradients, lease, *, versions=None, call=Call(), budget=Budget()):
        """Consume one equally weighted microbatch per worker, scaled by state.clock.scale."""
        with instance(group, Group, "group")._transaction() as comm:
            tx = self._begin(group, comm, call, budget, b"OSTP", instance(state, State, "state"))
            self._admit(tx, lease)
            proposal = Update(self, tx, state).run(gradients, versions)
            return self._publish(tx, lease, proposal)

    def evaluate(self, group, state, lease, *, average=False, call=Call(), budget=Budget()):
        """Materialize the current or exponentially averaged parameters, with no optimizer step."""
        with instance(group, Group, "group")._transaction() as comm:
            if type(average) is not bool:
                raise TypeError("average must be bool")
            if average and self.layout.ema is None:
                raise ValueError("model averaging was not enabled")
            kind = b"OEMA" if average else b"OGET"
            tx = self._begin(group, comm, call, budget, kind, instance(state, State, "state"))
            instance(lease, Lease, "destination lease")
            charged = self.gather.work(tx.rank).arrays
            budget.admit(self.layout.storage.local(tx.rank).logical_bytes + charged)
            values = state._read(budget)
            role = "average" if average else "master"
            weights = arithmetic.weights(self.layout, values, group.session._api.path, role)
            with self._replica(tx, lease, weights) as result:
                tx.barrier("evaluated")
                return Evaluation(result.retain(), tx.receipt())

    def save(self, group, state, *, expected, scratch=None, store=None, label="", generation=None,
             root=0, incremental=True, call=Call(), budget=Budget()):
        """Save all masters and slots, including a partial accumulation window, on the leader."""
        with instance(group, Group, "group")._transaction() as comm:
            tx = self._begin(group, comm, call, budget, b"OSAV", instance(state, State, "state"))
            plan = Checkpoint(self.layout.storage, root)
            return plan._save(tx, state._data, expected=expected, scratch=scratch, store=store,
                              generation=generation, label=label, versions=None,
                              incremental=incremental)

    def restore(self, group, lease, *, store=None, revision=0, generation=None, root=0,
                call=Call(), budget=Budget()):
        """Restore a trusted revision at a possibly different group size and ownership map."""
        with instance(group, Group, "group")._transaction() as comm:
            tx = self._begin(group, comm, call, budget, b"ORST")
            self._admit(tx, lease)
            plan = Checkpoint(self.layout.storage, root)
            with plan._load(tx, lease, store=store, revision=revision, generation=generation,
                            packing=PACKING) as restored:
                local = self.layout.storage.local(tx.rank)
                values = unpack(buffers.capture(restored.shard, local, None, budget))
                clock = self.layout.read(tx, values)
                self.layout.validate(values, clock)
                weights = arithmetic.weights(self.layout, values, group.session._api.path)
                event = Observation("restored", clock, clock)
                return self._publish(tx, lease, Proposal(values, weights, event), restored)
