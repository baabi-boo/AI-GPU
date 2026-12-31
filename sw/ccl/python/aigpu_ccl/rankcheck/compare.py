# SPDX-License-Identifier: Apache-2.0
"""Per-phase equality checks and repeatability before pooling timing observations."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..checkpoint import Rules
from ..managed import Budget
from ..rankbench.input import encode
from .owners import Comparison
from .protocol import SIDES
from .statistics import Sample, summarize


@dataclass(frozen=True, slots=True)
class Agreement:
    phase: int
    updates: int
    state: bool
    answers: bool
    quality: bool
    steps: bool

    @property
    def equal(self):
        return self.state and self.answers and self.quality and self.steps


def _phase(index, left, right):
    states = answers = quality = True
    if ("after" in left) != ("after" in right):
        raise ValueError("different phase update schedules")
    for key in ("before", "after") if "after" in left else ("before",):
        first, second = left[key], right[key]
        if first["updates"] != second["updates"]:
            raise ValueError("different phase update cursors")
        states &= first["boundary"]["state"] == second["boundary"]["state"]
        answers &= first["boundary"]["answers"] == second["boundary"]["answers"]
        quality &= encode(first["quality"]) == encode(second["quality"])
    steps = encode(left["training"]) == encode(right["training"])
    cursor = left.get("after", left["before"])["updates"]
    return Agreement(index, cursor, states, answers, quality, steps)


def _headers(entry):
    return {"number": entry.number, "generation": entry.generation, "label": entry.label}


def _checkpoint(plan, left, right):
    if _headers(left.entry) != _headers(right.entry):
        raise ValueError("different paired checkpoint histories")
    placement = plan.placement(right.inspect().schema.storage)
    return left.compare(right, placement=placement, rules=Rules(samples=plan.protocol.samples),
                        budget=Budget(arrays=plan.protocol.arrays))


class Collector:
    def __init__(self, plan, ledger):
        self.plan = plan
        self.ledger = ledger
        self.first_seen = {}
        self.repeated = True
        self.samples = []
        self.pairs = []
        self.identities = set()
        self.owners = Comparison()
        self.stored = 0

    def _observe(self, trial):
        name = trial.slot.side
        prior = self.first_seen.setdefault(name, trial.trajectory)
        reproducible = trial.trajectory == prior
        self.repeated &= reproducible
        if trial.vault.identity in self.identities:
            raise ValueError("multiple measurements share a checkpoint vault")
        self.identities.add(trial.vault.identity)
        description = trial.describe()
        self.stored += description["checkpoint_bytes"]
        return {**description, "reproduced_first_trial": reproducible}

    def add(self, first, second):
        index = len(self.pairs)
        expected = self.plan.envelope.slots[index * 2:index * 2 + 2]
        if (first.slot, second.slot) != expected:
            raise ValueError("experiments arrived out of the planned order")
        left, right = (second, first) if first.slot.optimized else (first, second)
        self.owners.add(left, right)
        decisions = [_phase(i, a, b) for i, (a, b) in enumerate(
            zip(left.phases, right.phases, strict=True))]
        diagnostics = []
        for a, b in zip(left.points, right.points, strict=True):
            detail = _checkpoint(self.plan, a, b)
            diagnostics.append(detail.as_dict())
        receipts = {
            "owners": {
                trial.slot.side: [item.as_dict() for item in trial.measurements]
                for trial in (left, right)
            },
            "checkpoints": diagnostics,
        }
        self.ledger.store(f"{index:03d}-comparison.json", encode(receipts))
        checkpoints = all(item["equal"] for item in diagnostics)
        agreement = all(check.equal for check in decisions)
        if agreement != (left.trajectory == right.trajectory):
            raise ValueError("inconsistent paired observation identities")
        warmup = first.slot.warmup
        if not warmup:
            self.samples.append(Sample(first.slot.side, left.observation, right.observation))
        self.pairs.append({
            "index": index, "warmup": warmup, "first": first.slot.side,
            "baseline": self._observe(left), "proposed": self._observe(right),
            "phases": [asdict(item) for item in decisions],
            "checkpoints_equal": checkpoints, "trajectory_equal": agreement,
            "changed_elements": sum(item["changed"] for item in diagnostics),
            "changed_bytes": sum(item["changed_bytes"] for item in diagnostics),
            "comparison_reads": sum(item["io"] for item in diagnostics),
            "comparison_arrays": max(item["arrays"] for item in diagnostics),
        })

    def finish(self):
        if len(self.samples) != self.plan.protocol.pairs or len(self.first_seen) != len(SIDES):
            raise ValueError("incomplete experiment sample")
        matches = all(pair["checkpoints_equal"] and pair["trajectory_equal"] for pair in self.pairs)
        result = {
            "pairs": self.pairs, "statistics": summarize(self.samples),
            "trainer_id": self.plan.advice.original.trainer_id,
            "corpus_id": self.plan.advice.original.corpus_id,
            "checkpoint_bytes": self.stored, "matches": matches,
            "reproducible": self.repeated, "passed": matches and self.repeated,
        }
        owner_stats = self.owners.finish()
        if owner_stats:
            result["scoring"] = owner_stats
        return self.ledger.finish(result)
