# SPDX-License-Identifier: Apache-2.0
"""Atomic publication of adapter tables and verified sequence transitions."""

from __future__ import annotations

from dataclasses import dataclass, field
from threading import Lock

from .. import routing
from ..ir import InvalidIR
from .plan import Plan
from .prompt import Completion, Prompt
from .request import Turn
from .state import Snapshot
from .step import Step
from .verify import Checked


class Stale(RuntimeError):
    """A concurrent writer changed the store before this transaction could commit."""


@dataclass(frozen=True, slots=True, eq=False)
class Publication:
    """Store-local identity, independent of whether a later publication restores the same bits."""

    epoch: int
    model: routing.Model = field(repr=False)
    state: Snapshot = field(repr=False)

    @property
    def needs_reset(self):
        return self.state.incompatible(self.model)

    def describe(self):
        return {
            "epoch": self.epoch, "model_sha256": self.model.digest,
            "snapshot_sha256": self.state.digest, "needs_reset": self.needs_reset,
        }


@dataclass(frozen=True, slots=True, eq=False)
class Pending:
    publication: Publication
    step: Step | Prompt = field(repr=False)

    def __post_init__(self):
        if type(self.publication) is not Publication or type(self.step) not in (Step, Prompt):
            raise InvalidIR("expected a decoder publication and proposed step or prompt")
        model = self.step.model if type(self.step) is Prompt else self.step.turn.model
        if self.step.before is not self.publication.state or model is not self.publication.model:
            raise InvalidIR("decoder request and publication must refer to the same state and weights")


@dataclass(frozen=True, slots=True, eq=False)
class Switch:
    """A prepared model publication and the first prompt to consume it.

    The proposed replacement is private until the prompt finishes and
    its verified durable successor can be published together with it.
    """

    publication: Publication
    step: Prompt = field(repr=False)

    def __post_init__(self):
        if type(self.publication) is not Publication or type(self.step) is not Prompt:
            raise InvalidIR("expected a decoder publication and a proposed prompt")
        old = self.publication
        if (self.step.before is not old.state or self.step.model.plan is not old.model.plan
                or self.step.model is old.model):
            raise InvalidIR("switch requires a replacement image on the same resident plan and predecessor")

    @property
    def affected(self):
        return self.publication.state.incompatible(self.step.model)

    @property
    def changed_slots(self):
        old = self.publication.model
        return tuple(key for key, bank in self.step.model.banks.items() if bank.digest != old.banks[key].digest)

    def describe(self):
        impacted = set(self.affected)
        return {
            "previous": self.publication.describe(), "model_sha256": self.step.model.digest,
            "prompt_sha256": self.step.digest, "changed_slots": self.changed_slots,
            "reset": [r.key for r in self.step.requests if r.key in impacted],
            "retired": [key for key in self.step.retire if key in impacted],
        }


class Store:
    """Publish whole snapshots under a short lock. Prepare, execute and verify outside it.

    A model update does not silently discard or relabel any sequence.
    Affected sequences can be retired or explicitly reset. Other lanes
    keep their complete chronological state.
    """

    __slots__ = ("_head", "_lock")

    def __init__(self, plan, model, *, state=None):
        if type(plan) is not Plan:
            raise InvalidIR("expected a decoder plan")
        plan.check_model(model)
        if state is None:
            state = plan.empty()
        if type(state) is not Snapshot or state.plan.digest != plan.digest:
            raise InvalidIR("initial decoder snapshot belongs to another program")
        self._lock = Lock()
        self._head = Publication(0, model, state)

    def __copy__(self):
        raise TypeError("construct a separate store from a snapshot")

    def __deepcopy__(self, memo):
        raise TypeError("construct a separate store from a snapshot")

    def read(self):
        with self._lock:
            return self._head

    def _check(self, previous):
        if self.read() is not previous:
            raise Stale("decoder publication changed")

    def _advance(self, previous, model, state):
        with self._lock:
            if self._head is not previous:
                raise Stale("decoder state or adapter tables changed before commit")
            self._head = Publication(previous.epoch+1, model, state)
            return self._head

    def prepare(self, previous, requests, *, retire=()):
        self._check(previous)
        turn = Turn(previous.model, requests, retire)
        return Pending(previous, Step(previous.state, turn))

    def prepare_prompt(self, previous, requests, **options):
        self._check(previous)
        prompt = Prompt(previous.state, previous.model, requests, **options)
        return Pending(previous, prompt)

    def prepare_switch(self, previous, updates, requests, **options):
        """Stage replacement factors and reconcile every affected sequence in one transaction.

        Callers must explicitly reset or retire stale histories. Continuing
        sequences with unchanged factors can still share this physical call.
        Losing the race to another writer discards both proposed changes.
        """
        self._check(previous)
        model = previous.model.replace(updates)
        prompt = Prompt(previous.state, model, requests, **options)
        return Switch(previous, prompt)

    def commit(self, pending, result):
        """Publish exactly the successor computed for the pinned inputs, or leave state untouched."""
        if type(pending) not in (Pending, Switch) or type(result) not in (Checked, Completion):
            raise InvalidIR("expected a pending decoder request and checked response")
        job = result.prompt if type(result) is Completion else result.step
        if job is not pending.step:
            raise InvalidIR("commit requires the verified response for this pending decoder step")
        previous = pending.publication
        model = pending.step.model if type(pending) is Switch else previous.model
        return self._advance(previous, model, result.after)

    def replace(self, previous, updates):
        """Pack candidate factors outside the lock. An intervening commit invalidates the request."""
        self._check(previous)
        model = previous.model.replace(updates)
        return self._advance(previous, model, previous.state)

    def retain(self, previous, keys):
        self._check(previous)
        state = previous.state.retain(keys)
        return self._advance(previous, previous.model, state)

    def rewind(self, previous, counts):
        self._check(previous)
        state = previous.state.rewind(counts)
        return self._advance(previous, previous.model, state)
