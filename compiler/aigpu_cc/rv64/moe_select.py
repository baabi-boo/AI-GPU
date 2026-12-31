# SPDX-License-Identifier: Apache-2.0
"""Calibrate, compact and independently confirm checked routed weight banks."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
import hashlib
from typing import Mapping

from .. import moe
from ..ir import Graph, InvalidIR, Tensor
from ..ir.codec import encode_json
from ..ir.types import integer
from ..passes import CapacityError
from ..reference import Limits
from ..tile.trace import Range
from .flash_verify import replay_scheduled
from .norm_select import _inputs, _operands
from .plan import Plan, Stage, lower


@dataclass(frozen=True, slots=True)
class ExpertPolicy:
    constant_bytes: int
    input_bytes: int = 256 << 20
    max_routes: int = 1 << 20
    cases: int = 16
    reference: Limits = Limits()
    placement: moe.PlacementPolicy | None = None

    def __post_init__(self):
        integer(self.constant_bytes, "expert constant bytes", 1, (1 << 48)-1)
        integer(self.input_bytes, "expert calibration bytes", 1, 1 << 42)
        integer(self.max_routes, "expert calibration routes", 1, 1 << 30)
        integer(self.cases, "expert calibration cases", 1, 128)
        if type(self.reference) is not Limits:
            raise InvalidIR("expected a reference budget for expert confirmation")
        if self.placement is not None and type(self.placement) is not moe.PlacementPolicy:
            raise InvalidIR("expected a physical expert placement policy")

    def preflight(self, plan, stage, count):
        if type(plan) is not Plan or type(stage) is not Stage or stage not in plan.stages or not stage.moe:
            raise InvalidIR("expected a live expert stage from this plan")
        integer(count, "expert calibration sample count", 1, self.cases)
        if count*sum(t.type.nbytes for t in plan.source.inputs) > self.input_bytes:
            raise CapacityError("expert calibration input budget exceeded")
        p = stage.moe.problem
        if count*p.tokens*p.k > self.max_routes:
            raise CapacityError("expert calibration route limit exceeded")
        bank = moe.Bank.inspect(plan.graph, p.operation.name)
        if not bank.capacity(self.constant_bytes):
            raise CapacityError("expert budget cannot hold a map and one expert")
        return bank


@dataclass(frozen=True, slots=True)
class Confirmation:
    input_sha256: str
    route_sha256: str
    result_sha256: str
    outputs: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class ExpertSelection:
    policy: ExpertPolicy
    source_plan_sha256: str
    reduction: moe.Compaction
    visits: tuple[int, ...]
    selected: Plan
    confirmations: tuple[Confirmation, ...]
    placement: moe.Placement | None = None

    @property
    def graph(self) -> Graph:
        return self.reduction.graph

    def describe(self):
        return {
            "target": "host-scheduled-expert-confirmation",
            "guard": "reject-unmapped-expert",
            "source_plan_sha256": self.source_plan_sha256,
            "policy": asdict(self.policy), "bank": self.reduction.describe(),
            "visits_by_slot": self.visits,
            "selected_plan_sha256": self.selected.digest(),
            "selected_options": self.selected.options.describe(),
            "confirmations": [asdict(c) for c in self.confirmations],
            **({"placement": self.placement.describe()} if self.placement else {}),
        }

    def digest(self):
        return hashlib.sha256(encode_json(self.describe())).hexdigest()


def _confirm(original, reduced, name, supplied, digest, limits):
    baseline = replay_scheduled(original, supplied, limits=limits)
    candidate = replay_scheduled(reduced, supplied, limits=limits)

    def record(replay):
        found = next((e for e in replay.experts if e.name == name), None)
        if found is None:
            raise InvalidIR("compaction lost the selected expert stage")
        return found

    first, second = record(baseline), record(candidate)
    if first.receipt.route_sha256 != second.receipt.route_sha256:
        raise InvalidIR("logical expert routing changed after bank compaction")
    if first.result_sha256 != second.result_sha256 or baseline.outputs != candidate.outputs:
        raise InvalidIR("bank compaction changed scheduled output bytes")
    return Confirmation(digest, first.receipt.route_sha256, first.result_sha256,
                        tuple((key, value.digest()) for key, value in baseline.outputs.items()))


def _layout(plan, name):
    stage = next((s for s in plan.stages if s.operation.name == name), None)
    if not stage or not stage.moe or not stage.moe.problem.mapped:
        raise InvalidIR("expert remapping was not retained by lowering")
    addresses = {key: slot.offset for key, slot in plan.scheduled.plan.storage.items()}
    return stage, moe.Addresses.bind(stage.moe, addresses)


def _place(plan, policy, feeds, compacted, candidate):
    name = compacted.bank.operation
    stage, bases = _layout(candidate, name)
    policy.placement.check(stage.moe, len(feeds))
    cases = tuple(_operands(candidate, stage, feed, policy) for feed in feeds)
    placement = moe.place(stage.moe, cases, bases=bases, policy=policy.placement)
    del cases
    order = placement.reorder(compacted.residents)
    if order != compacted.residents:
        compacted = moe.compact(plan.graph, name, order, budget=policy.constant_bytes)
        candidate = lower(compacted.graph, plan.options)
    # The relocation estimator moves references without relowering.
    # Confirm each winner against a newly generated logical warp trace.
    selected, result_bases = _layout(candidate, name)
    if result_bases != bases or selected.moe != stage.moe:
        raise InvalidIR("expert placement changed the compiled schedule or arena")
    scope = Range(limit=policy.placement.requests)
    for feed, trial in zip(feeds, placement.best.cases, strict=True):
        args = _operands(candidate, selected, feed, policy)
        report = moe.analyze(selected.moe, args, bases=bases, scope=scope, model=policy.placement.model)
        if moe.Locality.from_report(report) != trial:
            raise InvalidIR("relocated cache prediction differs from the confirmed logical trace")
    return compacted, candidate, placement


def select_experts(plan: Plan, stage: Stage, samples: tuple[Mapping[str, Tensor], ...],
                   *, policy: ExpertPolicy) -> ExpertSelection:
    """Retain the union of selected IDs, ordered by frequency with logical-ID tie breaks.

    A zero route weight does not excuse its index. Each selection must
    be valid even when the contribution to the output would be zero.
    """
    if type(policy) is not ExpertPolicy or type(samples) is not tuple:
        raise InvalidIR("expected an expert calibration budget and sample tuple")
    bank = policy.preflight(plan, stage, len(samples))
    feeds, digests = _inputs(plan, samples)
    tally = Counter()
    for feed in feeds:
        values = _operands(plan, stage, feed, policy)
        routes = moe.Routes(stage.moe.problem, values)
        for row in routes.rows():
            tally.update(choice.expert for choice in row.choices)
    residents = tuple(sorted(tally, key=lambda i: (-tally[i], i)))
    reduction = moe.compact(plan.graph, bank.operation, residents, budget=policy.constant_bytes)
    candidate = lower(reduction.graph, plan.options)
    placement = None
    if policy.placement:
        reduction, candidate, placement = _place(plan, policy, feeds, reduction, candidate)
    else:
        _layout(candidate, bank.operation)
    checks = tuple(_confirm(plan, candidate, bank.operation, case, digest, policy.reference)
                   for case, digest in zip(feeds, digests, strict=True))
    visits = tuple(tally[i] for i in reduction.residents)
    return ExpertSelection(policy, plan.digest(), reduction, visits, candidate, checks, placement)


def verify_experts(plan: Plan, stage: Stage, samples: tuple[Mapping[str, Tensor], ...], *,
                   policy: ExpertPolicy, expected_sha256: str):
    if (type(expected_sha256) is not str or len(expected_sha256) != 64
            or any(c not in "0123456789abcdef" for c in expected_sha256)):
        raise InvalidIR("expected a lowercase SHA-256 expert selection digest")
    result = select_experts(plan, stage, samples, policy=policy)
    if result.digest() != expected_sha256:
        raise InvalidIR("expert selection does not match its expected digest")
    return result
