# SPDX-License-Identifier: Apache-2.0
"""Evidence recorded directly from checked SimX runs, including excluded warmups."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass

from aigpu_cc import rv64
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.rv64.build import sha256
from aigpu_cc.rv64.plan import CORES

from ..contracts import require
from .oracle import DeviceCheck, Preflight
from .race import CaseStats, Round, Standing, Trial, trials


@dataclass(frozen=True, slots=True)
class Observation:
    trial: Trial
    run_sha256: str
    runner_sha256: str
    image_module_sha256: str
    threads: int
    active: int
    items: int
    cycles_per_core: tuple[int, ...]
    instructions_per_core: tuple[int, ...]
    host_elapsed_ns: int
    checks: DeviceCheck

    @classmethod
    def collect(cls, trial: Trial, result: rv64.Result, checks: DeviceCheck) -> Observation:
        require(type(trial) is Trial and type(result) is rv64.Result and type(checks) is DeviceCheck,
                "expected an invocation slot and a verified native run")
        progress = result.progress
        require(not progress.failures and progress.items and progress.active,
                "cannot rank empty or failed device work")
        counters = result.metrics.batches[-1].cumulative
        elapsed = sum(b.event.end_ns - b.event.start_ns for b in result.metrics.batches)
        cycles = tuple(item.mcycle for item in counters)
        instructions = tuple(item.minstret for item in counters)
        require(len(cycles) == CORES and any(cycles) and any(instructions),
                "missing simulated core counters")
        body = result.describe()["content"]
        return cls(trial, result.digest(), body["runner_sha256"], body["module_sha256"],
                   progress.threads, progress.active, progress.items, cycles, instructions,
                   elapsed, checks)

    @property
    def cycles(self):
        return max(self.cycles_per_core)

    @property
    def instructions(self):
        return sum(self.instructions_per_core)

    @property
    def active_cores(self):
        return sum(1 for n in self.instructions_per_core if n)

    def describe(self) -> dict:
        return {
            **asdict(self),
            "simx_max_core_mcycle": self.cycles,
            "simx_sum_minstret": self.instructions,
            "active_cores": self.active_cores,
        }


@dataclass(frozen=True, slots=True)
class Scoreboard:
    weights: tuple[int, ...]
    observations: tuple[Observation, ...]
    rounds: tuple[Round, ...]

    @property
    def order(self) -> tuple[int, ...]:
        return tuple(item.index for item in self.rounds[-1].standings)

    @property
    def best(self) -> Standing:
        return self.rounds[-1].standings[0]

    @property
    def runner_sha256(self) -> str:
        return self.observations[0].runner_sha256

    def last(self, index: int) -> Standing:
        for record in reversed(self.rounds):
            for item in record.standings:
                if item.index == index:
                    return item
        raise KeyError(index)

    def measured(self, index: int) -> tuple[Observation, ...]:
        return tuple(item for item in self.observations if item.trial.index == index and not item.trial.warmup)

    def describe(self) -> dict:
        return {
            "weights": self.weights,
            "observations": [item.describe() for item in self.observations],
            "rounds": [r.describe() for r in self.rounds],
            "completed": [self.last(item.index).describe() for item in self.rounds[0].standings],
            "finalists": self.order,
            "winner": self.best.index,
            "runner_sha256": self.runner_sha256,
        }

    def digest(self) -> str:
        return sha256(encode_json(self.describe()))


class Recorder:
    """A deterministic sequence of trial requests shared by live and offline verification."""

    def __init__(self, preflight: Preflight):
        self._policy = preflight.corpus.design.policy
        self._weights = tuple(case.weight for case in preflight.corpus.cases)
        self._active = preflight.selection.selected
        self._observations = []
        self._rounds = []
        self._outputs = {}
        self._modules = {}
        self._runner = None
        self._cases = defaultdict(list)
        self._pending = ()
        self._warmups = 0
        self._next_round()

    @property
    def next_trial(self) -> Trial | None:
        return self._pending[0] if self._pending else None

    def _next_round(self):
        budget = self._policy.budget
        if self._warmups < budget.warmups:
            warmup = True
            number = self._warmups + 1
        elif len(self._rounds) < budget.repetitions:
            warmup = False
            number = len(self._rounds) + 1
        else:
            return
        self._pending = trials(self._active, len(self._weights), number,
                               start=len(self._observations), warmup=warmup)

    def _standing(self, index: int) -> Standing:
        stats = []
        for position, weight in enumerate(self._weights):
            samples = self._cases[index, position]
            stats.append(CaseStats.measure(position, weight, [s.cycles for s in samples],
                                            [s.instructions for s in samples]))
        return Standing(index, tuple(stats), self._policy.race.objective)

    def add(self, sample: Observation):
        require(type(sample) is Observation and self.next_trial == sample.trial,
                "out-of-order or extra device sample")
        trial = sample.trial
        key = trial.index, trial.case
        if self._runner is None:
            self._runner = sample.runner_sha256
        require(sample.runner_sha256 == self._runner, "SimX host executable changed mid-study")
        module = self._modules.setdefault(trial.index, sample.image_module_sha256)
        require(module == sample.image_module_sha256, "native module changed mid-study")
        output = self._outputs.setdefault(key, sample.checks.outputs_sha256)
        require(output == sample.checks.outputs_sha256,
                f"configuration {trial.index} has nondeterministic readback on case {trial.case}")
        self._observations.append(sample)
        self._pending = self._pending[1:]
        if not trial.warmup:
            self._cases[key].append(sample)
        if self._pending:
            return
        if trial.warmup:
            self._warmups += 1
        else:
            standings = tuple(self._standing(index) for index in self._active)
            completed = Round.finish(standings, self._policy.race)
            self._rounds.append(completed)
            self._active = completed.survivors
        self._next_round()

    def finish(self) -> Scoreboard:
        require(not self._pending and len(self._rounds) == self._policy.budget.repetitions,
                "incomplete experiment")
        return Scoreboard(self._weights, tuple(self._observations), tuple(self._rounds))
