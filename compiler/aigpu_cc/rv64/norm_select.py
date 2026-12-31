# SPDX-License-Identifier: Apache-2.0
"""Select one normalization mode with local precision and complete graph checks.

The selection is offline. It can be replayed from the original plan and
ordered input samples. Export emits typed operations that the ordinary
RV64 backend can compile, without relying on an advisory side table.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import hashlib
from typing import Mapping

from .. import norm
from ..ir import ArithmeticFault, Graph, InvalidIR, Tensor, fingerprint
from ..ir.codec import encode_json
from ..ir.types import integer
from ..passes import CapacityError
from ..reference import Limits
from .compare import Comparison, Mismatch, Tolerance, compare_graph
from .flash_verify import replay_scheduled
from .plan import Plan, Stage, lower


@dataclass(frozen=True, slots=True)
class SelectionPolicy:
    """Budget local profiling separately from full-graph confirmation."""

    thresholds: norm.Thresholds = norm.Thresholds()
    screening: norm.ScreeningLimits = norm.ScreeningLimits()
    tolerance: Tolerance = Tolerance()
    reference: Limits = Limits()
    candidates: int = 12
    input_bytes: int = 256 << 20
    confirmations: int = 64

    def __post_init__(self):
        if type(self.thresholds) is not norm.Thresholds or type(self.screening) is not norm.ScreeningLimits:
            raise InvalidIR("expected checked row precision thresholds and screening limits")
        if type(self.tolerance) is not Tolerance or type(self.reference) is not Limits:
            raise InvalidIR("expected graph tolerances and CPU reference limits")
        integer(self.candidates, "candidate plans", 1, 12)
        integer(self.input_bytes, "aggregate calibration input bytes", 1, 1 << 42)
        integer(self.confirmations, "complete graph confirmations", 1, 1024)

    def preflight(self, plan: Plan, stage: Stage, samples: int):
        if type(plan) is not Plan or type(stage) is not Stage or stage not in plan.stages or not stage.norm:
            raise InvalidIR("expected a normalization stage from the supplied plan")
        policy = plan.options.norm
        if policy and (policy.cache is not None or policy.min_resident != 1 or policy.shared_limit != 16384):
            raise InvalidIR("normalization mode selection requires automatic cache and occupancy choices")
        integer(samples, "calibration case count", 1, self.screening.cases)
        if sum(t.type.nbytes for t in plan.source.inputs)*samples > self.input_bytes:
            raise CapacityError("calibration input budget exceeded")
        if samples > self.confirmations:
            raise CapacityError("insufficient budget for one complete confirmation")
        choices = norm.Mode.available(stage.block)
        self.screening.check(stage.norm.problem, samples, len(choices))
        self.reference.check(plan.source.slice(plan.source.outputs, keep_inputs=True))


def _comparison(c: Comparison):
    # This compares two host evaluations. Keep device terminology out
    # of the evidence, including on failure.
    d = c.describe()
    d["candidate_sha256"] = d.pop("device_sha256")
    return d


@dataclass(frozen=True, slots=True)
class Confirmation:
    case: int
    outputs: int
    changed: int
    unacceptable: int
    digest: str
    largest: Comparison
    first_failure: Comparison | None

    @classmethod
    def collect(cls, case: int, checks: tuple[Comparison, ...]):
        fingerprint = hashlib.sha256()
        for c in checks:
            fingerprint.update(encode_json(_comparison(c)))
        return cls(case, len(checks), sum(c.different_bits for c in checks),
                   sum(c.unacceptable for c in checks), fingerprint.hexdigest(),
                   max(checks, key=lambda c: c.max_absolute_finite),
                   next((c for c in checks if not c.passed), None))

    def describe(self):
        return {
            "case": self.case,
            "outputs": self.outputs,
            "different_bits": self.changed,
            "unacceptable": self.unacceptable,
            "comparisons_sha256": self.digest,
            "largest_finite_absolute": _comparison(self.largest),
            "first_failure": _comparison(self.first_failure) if self.first_failure else None,
        }


@dataclass(frozen=True, slots=True)
class Attempt:
    mode: norm.Mode
    graph_sha256: str
    plan_sha256: str | None
    tests: tuple[Confirmation, ...]
    failure: str | None

    def describe(self):
        return {
            "mode": self.mode.describe(),
            "graph_sha256": self.graph_sha256,
            "plan_sha256": self.plan_sha256,
            "tests": [test.describe() for test in self.tests],
            "failure": self.failure,
        }


@dataclass(frozen=True, slots=True)
class Selection:
    source_sha256: str
    inputs: tuple[str, ...]
    policy: SelectionPolicy
    screen: norm.Screening
    attempts: tuple[Attempt, ...]
    reason: str
    selected: Plan | None

    @property
    def graph(self) -> Graph:
        """Selected graph, including the exact mode used for each row kernel."""
        if not self.selected:
            raise InvalidIR(f"no qualified normalization graph ({self.reason})")
        return self.selected.source

    def describe(self):
        return {
            "format": "aigpu.rv64.norm_selection.v1",
            "execution": "host_schedule_replay",
            "baseline": "source_tensorir",
            "plan_sha256": self.source_sha256,
            "input_sha256": list(self.inputs),
            "policy": asdict(self.policy),
            "screen": self.screen.describe(),
            "attempts": [attempt.describe() for attempt in self.attempts],
            "reason": self.reason,
            "selected_graph_sha256": fingerprint(self.graph) if self.selected else None,
            "selected_plan_sha256": self.selected.digest() if self.selected else None,
            "selected_options": self.selected.options.describe() if self.selected else None,
        }

    def digest(self):
        return hashlib.sha256(encode_json(self.describe())).hexdigest()


def _inputs(plan, samples):
    feeds = []
    digests = []
    for sample in samples:
        if not isinstance(sample, Mapping):
            raise InvalidIR("expected calibration input mappings")
        supplied = dict(sample)
        plan.source.bindings(supplied)
        feeds.append(supplied)
        description = {k: v.digest() for k, v in supplied.items()}
        digests.append(hashlib.sha256(encode_json(description)).hexdigest())
    return tuple(feeds), tuple(digests)


def _operands(plan, stage, feed, policy):
    prior = replay_scheduled(plan, feed, operands=stage, limits=policy.reference)
    return tuple(prior.outputs[name] for name in stage.operation.inputs)


def _check_candidate(plan, graph, options, ranking, feeds, operands, policy):
    expected = ranking.program
    name = expected.problem.operation.name
    uid = fingerprint(graph)
    try:
        selected = lower(graph, options)
    except CapacityError as exc:
        return Attempt(ranking.mode, uid, None, (), f"capacity: {exc}"), None
    digest = selected.digest()
    checks = []

    def rejected(error):
        return Attempt(ranking.mode, uid, digest, tuple(checks), error), None

    stage = next((s for s in selected.stages if s.operation.name == name), None)
    if not stage or stage.norm != expected:
        return rejected("recompilation changed the selected schedule")
    for index, sample in enumerate(feeds):
        try:
            actual = _operands(selected, stage, sample, policy)
            if actual != operands[index]:
                return rejected(f"case {index}: recompilation changed the calibration operands")
            result = replay_scheduled(selected, sample, limits=policy.reference)
            comparisons = compare_graph(plan.source, sample, result.outputs, policy.tolerance,
                                        limits=policy.reference)
        except ArithmeticFault as exc:
            return rejected(f"case {index}: arithmetic fault: {exc}")
        except Mismatch as exc:
            checks.append(Confirmation.collect(index, exc.comparisons))
            return rejected(f"case {index}: graph output mismatch")
        checks.append(Confirmation.collect(index, comparisons))
    return Attempt(ranking.mode, uid, digest, tuple(checks), None), selected


def select_norm(plan: Plan, stage: Stage, samples: tuple[Mapping[str, Tensor], ...], *,
                policy: SelectionPolicy = SelectionPolicy()) -> Selection:
    """Propose reductions in static cost order, confirming complete graph behavior.

    A proposal must first satisfy all local bounds. Its compiled producer
    slice must then reproduce exactly the calibrated input bytes and every
    graph output must satisfy the requested source-graph tolerance on
    every case. No timing observations are made by this search.
    """
    if type(policy) is not SelectionPolicy or type(samples) is not tuple:
        raise InvalidIR("expected a selection policy and tuple of input mappings")
    policy.preflight(plan, stage, len(samples))
    feeds, digests = _inputs(plan, samples)
    operands = tuple(_operands(plan, stage, feed, policy) for feed in feeds)
    budget = plan.options.max_work-plan.work+stage.work
    screened = norm.screen(stage.norm.problem, operands, block=stage.block,
                           max_blocks=plan.options.max_blocks, max_work=budget,
                           limits=policy.screening, thresholds=policy.thresholds)
    attempts = []
    selected = None
    reason = "no_admissible_modes" if not screened.admitted else "no_confirmed_modes"
    # The authored graph carries all reduction contracts, including
    # other stages that may intentionally use different team sizes.
    options = replace(plan.options, norm=None)
    for proposal in screened.admitted:
        # Reserve all cases before running a candidate. A failure on
        # its first case cannot extend the search budget.
        if (len(attempts) >= policy.candidates
                or (len(attempts)+1)*len(feeds) > policy.confirmations):
            reason = "confirmation_budget"
            break
        source = screened.install(plan.graph, mode=proposal.mode)
        attempt, selected = _check_candidate(plan, source, options, proposal, feeds, operands, policy)
        attempts.append(attempt)
        if selected:
            reason = "confirmed"
            break
    return Selection(plan.digest(), digests, policy, screened, tuple(attempts), reason, selected)


def verify_selection(plan: Plan, stage: Stage, samples: tuple[Mapping[str, Tensor], ...], *,
                     policy: SelectionPolicy, expected_sha256: str) -> Selection:
    """Recompute all mode scores and graph confirmations before accepting a selection."""
    if (type(expected_sha256) is not str or len(expected_sha256) != 64
            or any(c not in "0123456789abcdef" for c in expected_sha256)):
        raise InvalidIR("expected a lowercase SHA-256 selection digest")
    result = select_norm(plan, stage, samples, policy=policy)
    if result.digest() != expected_sha256:
        raise InvalidIR("normalization selection does not match its expected digest")
    return result
