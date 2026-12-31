# SPDX-License-Identifier: Apache-2.0
"""Bind logical owners to changing, ordered subsets of a persistent CCL worker group."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import struct
from threading import Lock

from .. import _abi, sparse, training
from .._util import instance, integer
from ..group import Group
from ..managed import Budget, Receipt
from ..managed.protocol import Stage, Transaction, encode
from ..session import _epoch
from ..transport import Call
from . import history
from .membership import Bridge, _workers
from .migrate import Migration
from .schedule import Limits
from .transfer import Handoff


@dataclass(frozen=True, slots=True)
class Cohort:
    """The active optimizer and its ordered physical worker IDs in the parent group."""

    optimizer: sparse.Optimizer | training.Optimizer
    workers: tuple[int, ...]

    def __post_init__(self):
        count = history.program(self.optimizer).size
        object.__setattr__(self, "workers", _workers(self.workers, "workers", count))

    def rank(self, physical):
        """Return a logical rank or None for a standby worker."""
        worker = integer(physical, "physical worker", _abi.MAX_RANKS - 1)
        return self.workers.index(worker) if worker in self.workers else None

    def signature(self):
        layout = self.optimizer.layout
        return encode((bytes(self.workers), layout.definition, layout.placement.encode()))

    def _check(self, size):
        if max(self.workers) >= size:
            raise ValueError("cohort exceeds parent membership")

    def transition(self, target, *, limits=Limits()):
        """Compile the minimal worker union and migration for the requested cohort."""
        return Transition(self, target, limits=limits)


def _union(first, second):
    workers = tuple(sorted(set(first).union(second)))
    previous = tuple(workers.index(worker) for worker in first)
    hosts = tuple(workers.index(worker) for worker in second)
    return workers, Bridge(previous, hosts)


@dataclass(frozen=True, slots=True, init=False)
class Transition:
    """An optimizer handoff restricted to the current and next active workers."""

    before: Cohort
    after: Cohort
    union: tuple[int, ...]
    migration: Migration

    def __init__(self, before, after, *, limits=Limits()):
        instance(before, Cohort, "current cohort")
        instance(after, Cohort, "next cohort")
        workers, bridge = _union(before.workers, after.workers)
        plan = Migration(before.optimizer, after.optimizer, bridge, limits=limits)
        object.__setattr__(self, "before", before)
        object.__setattr__(self, "after", after)
        object.__setattr__(self, "union", workers)
        object.__setattr__(self, "migration", plan)

    def rank(self, physical):
        worker = integer(physical, "physical worker", _abi.MAX_RANKS - 1)
        return self.union.index(worker) if worker in self.union else None

    def storage(self, physical):
        """Extra page-rounded bytes at a physical worker, including sparse weights."""
        rank = self.rank(physical)
        return self.migration.storage(rank) if rank is not None else 0

    def arrays(self, physical):
        """Logical staging charge at a physical worker, excluding native workspaces."""
        rank = self.rank(physical)
        return self.migration.arrays(rank) if rank is not None else 0

    def signature(self):
        # The union itself gives physical meaning to the otherwise
        # relative worker IDs in the bridge.
        layout = self.before.optimizer.layout
        return encode((bytes(self.union), layout.definition, self.migration.schedule.signature()))


@dataclass(frozen=True, slots=True)
class Change:
    """Control traffic for every worker plus a handoff for each participating worker."""

    transition: Transition
    receipt: Receipt
    handoff: Handoff | None

    @property
    def state(self):
        """The new state borrowed from this result, or None while inactive."""
        return self.handoff.output if self.handoff else None

    def retain(self):
        return Change(self.transition, self.receipt, self.handoff.retain() if self.handoff else None)

    def __copy__(self):
        return self.retain()

    def close(self):
        if self.handoff is not None:
            self.handoff.close()

    def __enter__(self):
        if self.handoff is not None:
            self.handoff.__enter__()
        return self

    def __exit__(self, *args):
        self.close()


def _split(tx, workers, epoch, cleanup, kind):
    logical = workers.index(tx.rank) if tx.rank in workers else None
    color = None if logical is None else 0
    split = tx.group.session._split(tx.comm, epoch, color, logical or 0, tx.call)
    tx.stages.append(Stage(kind, split.report))
    if split.child is None:
        if logical is not None or split.members:
            raise RuntimeError("active worker is missing from child session")
        return None
    child = cleanup.enter_context(split.child)
    if child.rank != logical or split.members != workers:
        raise RuntimeError("child session has the wrong owner ordering")
    with tx.group._topology.subset(workers) as graph:
        return cleanup.enter_context(Group(child, topology=graph, options=tx.group.options))


def _epochs(parent, start, count):
    first = _epoch(start)
    stop = first + count
    if stop > 1 << 64 or first <= parent.session.epoch < stop:
        raise ValueError("fresh, non-overlapping child epochs are required")
    return first, stop


class Run:
    """Keep a persistent physical group while replacing training subgroups.

    A single thread at each parent worker coordinates membership
    changes. Finish all work on the current child before calling
    advance or close. The child and handoff sessions are owned here.
    The parent, optimizer states and output leases remain caller-owned.
    """

    def __init__(self, parent, cohort, epoch, *, call=Call(), budget=Budget()):
        self._parent = instance(parent, Group, "parent")
        self._lock = Lock()
        with self._parent._transaction() as comm, ExitStack() as cleanup:
            tx = Transaction(parent, comm, call, budget, parent.size)
            first, stop = _epochs(parent, epoch, 1)
            instance(cohort, Cohort, "cohort")._check(tx.size)
            tx.agree(b"EOPN", cohort.signature(), struct.pack("<Q", first))
            child = _split(tx, cohort.workers, first, cleanup, "initial")
            tx.barrier("online")
            self._cohort = cohort
            self._group = child
            self._ready = tx.receipt()
            self._epoch = first
            self._next = stop
            self._cleanup = cleanup.pop_all()

    def __copy__(self):
        raise TypeError("a training run has exclusive ownership of its active subgroup")

    def __deepcopy__(self, memo):
        raise TypeError("a training run has exclusive ownership of its active subgroup")

    @property
    def ready(self):
        """Receipt of the initial parent membership protocol."""
        return self._ready

    @property
    def closed(self):
        return self._cleanup is None

    @property
    def cohort(self):
        return self._cohort

    @property
    def epoch(self):
        """The current training child epoch, including on workers outside that child."""
        return self._epoch

    @property
    def group(self):
        """Borrow the current training subgroup or receive None on standby workers."""
        self._check()
        return self._group

    @property
    def worker(self):
        return self._parent.rank

    @property
    def rank(self):
        """Logical rank in the training subgroup or None."""
        return self.cohort.rank(self.worker)

    def _check(self):
        if self.closed:
            raise RuntimeError("training run is closed")

    @contextmanager
    def _exclusive(self):
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("training membership change already running")
        try:
            yield
        finally:
            self._lock.release()

    def _begin(self, tx, move):
        self._check()
        instance(move, Transition, "transition").after._check(tx.size)
        if move.before != self.cohort:
            raise ValueError("transition does not start at the current cohort")
        first, stop = _epochs(self._parent, self._next, 2)
        tx.agree(b"ENXT", move.signature(), struct.pack("<QQ", self.epoch, first))
        return first, stop

    def _handoff(self, tx, move, epoch, state, lease):
        with ExitStack() as bridge:
            group = _split(tx, move.union, epoch, bridge, "union")
            if group is None:
                if state is not None or lease is not None:
                    raise ValueError("standby worker expects no state or destination lease")
                return None
            return move.migration.run(group, state, lease, call=tx.call, budget=tx.budget)

    def _advance(self, tx, move, state, lease):
        first, stop = self._begin(tx, move)
        with ExitStack() as future, ExitStack() as outputs:
            # Construct the receiving subgroup up front. Failure leaves
            # the old subgroup untouched, with no new state published.
            child = _split(tx, move.after.workers, first + 1, future, "next")
            result = self._handoff(tx, move, first, state, lease)
            if result is not None:
                outputs.enter_context(result)
            tx.barrier("switched")
            change = Change(move, tx.receipt(), result)
            previous = self._cleanup
            self._cleanup = future.pop_all()
            self._cohort = move.after
            self._epoch = first + 1
            self._next = stop
            self._group = child
            previous.close()
            outputs.pop_all()
            return change

    def advance(self, transition, state, lease, *, call=Call(), budget=Budget()):
        """Migrate and replace the subgroup. Every physical parent rank must call.

        Pass state only from the current cohort and lease only for
        the next cohort. The result owns the next state. A worker in
        neither cohort waits at the parent barrier, subject to the
        per-call timeout. No parent is reused after a protocol error.
        """
        with self._exclusive():
            self._check()
            with self._parent._transaction() as comm:
                tx = Transaction(self._parent, comm, call, budget, self._parent.size)
                return self._advance(tx, transition, state, lease)

    def close(self):
        """Release the current private subgroup after completing local work."""
        with self._exclusive():
            if not self.closed:
                cleanup, self._cleanup = self._cleanup, None
                cleanup.close()

    def __enter__(self):
        self._check()
        return self

    def __exit__(self, kind, *args):
        try:
            if kind is not None and not self.closed:
                if self.group is not None and not self.group.session.closed:
                    self.group.session.abort()
                if not self._parent.session.closed:
                    self._parent.session.abort()
        finally:
            self.close()
