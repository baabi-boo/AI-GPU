# SPDX-License-Identifier: Apache-2.0
"""Assemble a portable placement recipe and auditable owner forecasts."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from fractions import Fraction

from .. import rankbench
from .._util import instance
from ..rankbench.input import encode
from .charges import Model, Placement
from .measure import measure
from .partition import Search, capacities, intervals
from .permutations import Permutations
from .policy import Policy
from .sources import Admission, Profile, Source


@dataclass(frozen=True, slots=True)
class Decision:
    """A proposed placement and the supplied alternative on an identical query stream."""

    ordinal: int
    width: int
    row_bytes: int
    evaluations: int
    grain: int
    bins: int
    first_update: int
    next_update: int
    sources: tuple[Source, ...]
    minimum: Fraction
    allowance: Fraction
    before: Placement
    after: Placement

    @property
    def changed(self):
        return any((a.start, a.stop) != (b.start, b.stop)
                   for a, b in zip(self.before.owners, self.after.owners, strict=True))

    def as_dict(self):
        return {
            "ordinal": self.ordinal, "changed": self.changed,
            "first_update": self.first_update, "next_update": self.next_update,
            "evaluations": self.evaluations, "grain": self.grain, "bins": self.bins,
            "width": self.width, "row_bytes": self.row_bytes,
            "sources": [asdict(item) for item in self.sources],
            "minimum": {"numerator": self.minimum.numerator, "denominator": self.minimum.denominator},
            "allowance": {"numerator": self.allowance.numerator, "denominator": self.allowance.denominator},
            "before": self.before.as_dict(), "after": self.after.as_dict(),
        }


@dataclass(frozen=True, slots=True)
class Advice:
    """A complete, independently executable rankbench experiment pair."""

    baseline: rankbench.Study
    proposed: rankbench.Study
    policy: Policy
    original: rankbench.Program
    prediction: rankbench.Program
    phases: tuple[Decision, ...]
    history_events: int
    peak_cells: int

    def measure(self, result, *, optimized=True):
        """Check a live execution against the chosen schedule and return observed owner costs."""
        return measure(self, result, optimized)

    def as_dict(self):
        return {
            "format": "aigpu.rankplan.v1",
            "trainer_id": self.original.trainer_id, "corpus_id": self.original.corpus_id,
            "initial_updates": self.original.first_update,
            "history_events": self.history_events, "peak_cells": self.peak_cells,
            "policy": self.policy.as_dict(),
            "baseline": rankbench.record(self.baseline),
            "proposed": rankbench.record(self.proposed),
            "phases": [phase.as_dict() for phase in self.phases],
        }

    def json(self):
        return encode(self.as_dict())


def _place(study, phase, corpus, policy, assignment, admission):
    trainer = study.trainer(corpus, phase.ordinal)
    workers = capacities(study, trainer, phase, assignment)
    grid, edges = admission.grid(phase, study.model.rows, policy.grain, policy.reorder)
    profile = Profile(study, phase, trainer, admission, edges)
    cost = Model(profile, policy.weights)
    prior = cost.placement(workers, intervals(phase, edges))
    solver = Permutations if policy.reorder else Search
    search = solver(cost, workers, study.phases[phase.ordinal])
    result, specification, minimum, allowance = search.solve(policy.slack_bps)
    if not minimum <= result.peak <= allowance:
        raise RuntimeError("placement falls outside the prescribed cost range")
    if prior.fits and prior.peak <= allowance:
        if (prior.remote, -prior.retained) < (result.remote, -result.retained):
            raise RuntimeError("placement search overlooked a supplied candidate")
    recommendation = Decision(phase.ordinal, profile.width, profile.bytes_per_row,
                              profile.repetitions, grid, search.bins, phase.first_update,
                              phase.next_update, profile.sources, minimum, allowance, prior, result)
    return recommendation, specification


def _verify(original, prediction, decisions):
    if (prediction.trainer_id != original.trainer_id
            or prediction.corpus_id != original.corpus_id
            or prediction.next_update != original.next_update):
        raise RuntimeError("placement changed the learning recipe")
    for phase, decision in zip(prediction.phases, decisions, strict=True):
        if (phase.first_update, phase.next_update) != (decision.first_update, decision.next_update):
            raise RuntimeError("placement changed the update order")
        for owner, size in zip(decision.after.owners, phase.owners, strict=True):
            if ((owner.start, owner.stop) != (size.start, size.stop)
                    or owner.training_products != size.learning_products
                    or owner.validation_products != size.validation_products):
                raise RuntimeError("ownership forecast disagrees with rankbench execution plan")


def plan(study, corpus, *, policy=Policy(), updates=0):
    """Choose per-phase cuts without reading weights, opening devices or launching a group.

    Phase size and training order are fixed. Reordering is opt-in.
    A worker may receive an empty interval. Statically necessary
    rankbench admissions apply both before and after the search.
    """
    instance(study, rankbench.Study, "experiment")
    groups = instance(policy, Policy, "placement policy").assignments(study)
    original = rankbench.plan(study, corpus, updates=updates)
    admission = Admission(original, policy.limits)
    decisions, phases = [], []
    for spec, phase in zip(groups, original.phases, strict=True):
        decision, proposal = _place(study, phase, corpus, policy, spec, admission)
        decisions.append(decision)
        phases.append(proposal)
    proposed = replace(study, phases=tuple(phases))
    rankbench.serialize(proposed)
    prediction = rankbench.plan(proposed, corpus, updates=updates)
    _verify(original, prediction, decisions)
    return Advice(study, proposed, policy, original, prediction, tuple(decisions),
                  admission.events, admission.cells)
