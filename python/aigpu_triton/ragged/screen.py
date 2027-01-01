# SPDX-License-Identifier: Apache-2.0
"""Numerical admission of common cooperative schedules using all live rows."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from aigpu_cc import InvalidIR
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.ir.types import integer
from aigpu_cc.rv64.build import sha256

from .. import tuning
from ..contracts import ResourceError, require
from .check import Check, _compare, oracle
from .execution import simulate
from .program import Call
from .search import Calibration, Search


@dataclass(frozen=True, slots=True)
class Cost:
    """One physics-independent forecast of executing every tile once."""

    index: int
    score: int
    work: int
    launch_stages: int
    peak_local: int
    peak_arena: int
    plan_sha256: tuple[str, ...]

    @classmethod
    def inspect(cls, plan: Calibration, index):
        integer(index, "schedule", 0, len(plan.search.space.configs)-1)
        records = tuple((len(group.ordinals), group.selection.forecast(index)) for group in plan.groups)

        def total(name):
            return sum(count*getattr(forecast, name) for count, forecast in records)

        return cls(index, total("score"), total("device_work"), total("stages"),
                   max(v.max_local for _, v in records), max(v.arena_bytes for _, v in records),
                   tuple(v.plan_sha256 for _, v in records))


@dataclass(frozen=True, slots=True)
class Trial:
    cost: Cost
    check: Check | None
    issue: str | None = None

    @property
    def passed(self):
        return self.check is not None and self.check.passed

    def describe(self):
        return {
            "cost": asdict(self.cost),
            "check": None if self.check is None else self.check.describe(),
            "issue": self.issue, "passed": self.passed,
        }


@dataclass(frozen=True, slots=True)
class Screen:
    """All-tile accuracy report, independent of the calibration sampling fraction.

    The recommended search space keeps only schedules that were
    selected by the original static policy for every shape and that
    passed the host oracle for the entire supplied ragged input.
    """

    call_sha256: str
    calibration: Calibration
    work: int
    compared_bytes: int
    trials: tuple[Trial, ...]

    @property
    def passed(self):
        return tuple(item.cost.index for item in self.trials if item.passed)

    @property
    def best(self):
        """Estimate a common schedule without assigning simulated timings."""
        if not self.passed:
            return None
        return min((item.cost for item in self.trials if item.passed),
                   key=lambda r: (r.score, r.peak_arena, r.peak_local, r.index)).index

    def narrow(self):
        """Preserve the original baseline where possible, otherwise prefer the lowest price."""
        search = self.calibration.search
        space = search.space
        indices = self.passed
        require(indices, "no common schedule passed the complete numerical check")
        base = space.baseline if space.baseline in indices else self.best
        configs = tuple(space.configs[i] for i in indices)
        subset = tuning.Space(configs, key=space.key, baseline=indices.index(base), policy=space.policy)
        return Search(subset, search.representatives, search.quota)

    def describe(self):
        return {
            "format": "aigpu.ragged.screen.v1",
            "call_sha256": self.call_sha256,
            "calibration_sha256": self.calibration.digest(),
            "work": self.work,
            "compared_result_bytes": self.compared_bytes,
            "trials": [t.describe() for t in self.trials],
            "passed": self.passed,
            "lowest_estimated_cost": self.best,
        }

    def digest(self):
        return sha256(encode_json(self.describe()))


def _run(call, search, expected, cost):
    config = search.space.configs[cost.index]
    policy = search.space.policy
    try:
        result = simulate(call, config=config, limits=policy.limits)
    except (ArithmeticError, InvalidIR) as issue:
        # A host arithmetic fault or replay bound excludes this
        # candidate. An exception outside the compiler contract
        # should reach the caller, even when other schedules passed.
        return Trial(cost, None, f"{type(issue).__name__}: {str(issue)[:2048]}")
    return Trial(cost, _compare(call, result, policy.tolerance, expected))


def screen(call: Call, search: Search, *, work=500_000_000, compared_bytes=512 << 20):
    """Replay common schedules and select a numerically acceptable search space.

    Accept cooperative controls only. Work counts forecast device
    operations for the replay, not host instructions. Reference limits
    apply per tile. No search trial reaches SimX during this preflight.
    """
    require(type(call) is Call and type(search) is Search, "expected a call and a ragged search")
    integer(work, "replay work", 1, (1 << 63)-1)
    integer(compared_bytes, "compared bytes", 1, (1 << 63)-1)
    configs = search.space.configs
    require(all(c.backend in ("scan", "fold", "rows") for c in configs),
            "screen requires cooperative schedules")
    plan = search.plan(call.program)
    common = set(range(len(configs)))
    for group in plan.groups:
        common.intersection_update(group.selection.selected)
    require(common, "no common selected schedule for all tile geometries")
    costs = tuple(Cost.inspect(plan, i) for i in sorted(common))
    total = sum(c.work for c in costs)
    volume = len(costs)*call.program.output_bytes
    if total > work:
        raise ResourceError(f"aggregate replay work {total} exceeds {work}")
    if volume > compared_bytes:
        raise ResourceError(f"aggregate compared bytes {volume} exceed {compared_bytes}")
    expected = oracle(call)
    trials = tuple(_run(call, search, expected, cost) for cost in costs)
    return Screen(call.digest(), plan, total, volume, trials)
