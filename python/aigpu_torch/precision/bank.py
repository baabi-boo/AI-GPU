# SPDX-License-Identifier: Apache-2.0
"""Transactional calibration streams shared by training and packed projections."""

from __future__ import annotations

from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import threading

from torch import nn

from ..kernels.execution import check, integer, require, select
from ..nn.base import Bound
from .native import encode, estimate
from .recipe import MAX_STEPS, History, Recipe, exact


PHASES = ("train", "calibrate", "frozen", "off")


@dataclass(frozen=True, slots=True)
class Ticket:
    session: object
    revision: int
    phase: str


class _Transaction:
    """Collect one gradient or all operands of one forward invocation."""

    def __init__(self, bank):
        self._owner = threading.get_ident()
        self._open = True
        self.ticket = bank._ticket()
        self.states = dict(bank._states)
        self.reports = dict(bank._reports)

    @property
    def active(self):
        return self.ticket.phase in ("train", "frozen")

    def cast(self, name, tensor, *, peers=(), columns=False, restore=True, restore_columns=False):
        require(self._open and self._owner == threading.get_ident(), "inactive calibration transaction")
        check(name in self.states, f"unknown precision stream {name}")
        check(self.ticket.phase != "off", "precision streams disabled")
        history = self.states[name]
        frozen = self.ticket.phase == "frozen"
        if frozen:
            history = history.frozen()
        result = encode(self.ticket.session, tensor, history, peers=peers,
                        columns=columns, restore=restore, restore_columns=restore_columns)
        if not frozen:
            self.states[name] = result.history
        self.reports[name] = result.report
        return result


class ScaleBank(Bound, nn.Module):
    """A set of named scale histories updated as a unit per operation.

    Each session is explicit and kept out of model state. The saved
    configuration includes the precision phase and every recipe.
    Changing the phase or restoring a checkpoint invalidates unfinished
    pullbacks to prevent stale gradients from changing new histories.
    """

    def __init__(self, session, recipes, *, phase="train"):
        super().__init__()
        self._bind(session)
        check(type(recipes) is dict and recipes, "a scale bank needs at least one recipe")
        check(all(type(key) is str and key.isidentifier() and isinstance(recipe, Recipe)
                  for key, recipe in recipes.items()), "invalid precision stream configuration")
        self._lock = threading.RLock()
        self._states = {key: recipe.start() for key, recipe in recipes.items()}
        self._reports = {}
        self._busy = False
        self._revision = 0
        self._phase = "off"
        self.set_phase(phase)

    @property
    def phase(self):
        with self._lock:
            return self._phase

    @property
    def streams(self):
        with self._lock:
            return tuple(self._states)

    def histories(self):
        with self._lock:
            return dict(self._states)

    def reports(self):
        with self._lock:
            return dict(self._reports)

    def extra_repr(self):
        streams = ", ".join(f"{k}={s.recipe.format}" for k, s in self.histories().items())
        return f"phase={self.phase}, {streams}"

    def _ticket(self):
        return Ticket(self.session, self._revision, self._phase)

    def _idle(self):
        self.session._check_process()
        require(not self._busy, "recursive precision stream update")

    def _check_phase(self, phase, states):
        select(phase, PHASES, "precision phase")
        if phase == "frozen":
            for name, state in states.items():
                check(state.scale > 0., f"calibrate {name} before freezing")

    def _set(self, phase):
        if self._phase != phase:
            self._phase = phase
            self._reports = {}
            self._revision += 1

    def set_phase(self, phase):
        with self._lock:
            self._idle()
            self._check_phase(phase, self._states)
            self._set(phase)
        return self

    def reset(self, *names):
        """Clear all or selected streams. Frozen banks must first be unfrozen."""
        with self._lock:
            self._idle()
            check(self._phase != "frozen", "cannot reset frozen precision streams")
            check(set(names) <= self._states.keys(), "unknown precision stream")
            for name in names or self._states:
                self._states[name] = self._states[name].recipe.start()
                self._reports.pop(name, None)
            self._revision += 1
        return self

    @contextmanager
    def _transaction(self, ticket=None):
        self.session._check_process()
        with self._lock:
            self._idle()
            pending = _Transaction(self)
            require(ticket is None or ticket == pending.ticket,
                    "quantization configuration changed between forward and backward")
            self._busy = True
            try:
                yield pending
                require(pending.ticket == self._ticket(), "session changed during quantization")
                self._states = pending.states
                self._reports = pending.reports
            finally:
                pending._open = False
                self._busy = False

    def pack(self, name, tensor, **options):
        """Explicitly encode and advance one stream, returning bytes and diagnostics."""
        with self._transaction() as tx:
            return tx.cast(name, tensor, **options)

    def get_extra_state(self):
        with self._lock:
            self._idle()
            return dict(version=1, phase=self._phase,
                        histories={k: h.as_record() for k, h in self._states.items()})

    def set_extra_state(self, state):
        exact(state, ("version", "phase", "histories"), "scale bank")
        integer(state["version"], "precision state version", 1, 1)
        with self._lock:
            self._idle()
            exact(state["histories"], self._states, "scale bank channels")
            candidate = {k: History.from_record(state["histories"][k]) for k in self._states}
            self._check_phase(state["phase"], candidate)
            for name, value in candidate.items():
                check(value.recipe == self._states[name].recipe, f"precision recipe mismatch for {name}")
                # Ask the native format implementation to verify scale bounds
                # before installing even one channel from the checkpoint.
                if value.steps == MAX_STEPS:
                    raise ValueError("exhausted precision stream")
                estimate(self.session, (1,), value, restore=False)
            self._states = candidate
            self._reports = {}
            self._phase = state["phase"]
            self._revision += 1


def banks(module):
    check(isinstance(module, nn.Module), "expected a torch module")
    return {key: child for key, child in module.named_modules() if isinstance(child, ScaleBank)}


def set_phase(module, phase):
    """Change every precision layer together, or leave them all unchanged.

    Call between independent graphs. The global lock order allows shared
    submodules to be reachable from multiple models.
    """
    select(phase, PHASES, "precision phase")
    members = sorted(banks(module).values(), key=id)
    with ExitStack() as stack:
        for bank in members:
            stack.enter_context(bank._lock)
            bank._idle()
            bank._check_phase(phase, bank._states)
        for bank in members:
            bank._set(phase)
    return module


def report(module):
    """JSON-compatible observations for monitoring scale drift and saturation."""
    result = {}
    for key, bank in banks(module).items():
        with bank._lock:
            result[key] = {
                "phase": bank.phase,
                "streams": {
                    name: {
                        "steps": history.steps,
                        "format": history.recipe.format,
                        "scale": history.scale,
                        "recent": list(history.recent),
                        "last": bank._reports[name].as_record() if name in bank._reports else None,
                    } for name, history in bank._states.items()
                },
            }
    return result
