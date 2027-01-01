# SPDX-License-Identifier: Apache-2.0
"""Measure and validate a library against an exact, weighted set of application inputs."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from .. import reference, rv64
from ..bundle import publish_new, read_file
from ..ir import Tensor
from ..ir.codec import encode_json, type_record
from ..ir.types import check_name, integer
from ..rv64.build import sha256
from ..rv64.compare import compare_outputs
from ..rv64.repository import MAX_MANIFEST, create
from ..rv64.result import result_limits
from ..rv64.tune import _contents
from .dispatch import Candidate, Decision
from .encoding import require


FORMAT = "aigpu.rv64x.assessment.v1"
MANIFEST = "assessment.json"
MAX_REPORT = 4 << 20
MAX_CASES = 64


def _payload(values):
    return sha256(encode_json({key: {"type": type_record(t.type), "sha256": t.digest()}
                               for key, t in values.items()}))


@dataclass(frozen=True, slots=True)
class Case:
    """One immutable input binding. Weight represents relative workload frequency."""

    name: str
    inputs: Mapping[str, Tensor] = field(repr=False)
    weight: int = 1

    def __post_init__(self):
        check_name(self.name, "case")
        integer(self.weight, "case weight", 1, 1 << 30)
        require(isinstance(self.inputs, Mapping), "expected named inputs")
        values = {}
        for name, tensor in self.inputs.items():
            check_name(name, "input")
            require(type(tensor) is Tensor, f"{name}: expected immutable tensor data")
            values[name] = tensor
        object.__setattr__(self, "inputs", MappingProxyType(values))

    @property
    def nbytes(self):
        return sum(t.type.nbytes for t in self.inputs.values())

    def digest(self):
        return _payload(self.inputs)

    def describe(self):
        return {"name": self.name, "weight": self.weight, "input_bytes": self.nbytes,
                "input_sha256": self.digest()}


@dataclass(frozen=True, slots=True)
class Budget:
    """Aggregate work, payload, and capture storage limits for the entire matrix."""

    invocations: int = 64
    work: int = 2_000_000_000
    input_bytes: int = 256 << 20
    evidence_bytes: int = 2 << 30

    def __post_init__(self):
        integer(self.invocations, "native run cap", 1, 1024)
        integer(self.work, "device work budget", 1, (1 << 63)-1)
        integer(self.input_bytes, "aggregate input bytes", 1, 1 << 40)
        integer(self.evidence_bytes, "capture byte budget", 1, 1 << 44)


@dataclass(frozen=True, slots=True)
class Workload:
    """Every admitted schedule must run every case and satisfy the same tolerance."""

    decision: Decision
    cases: tuple[Case, ...]
    tolerance: rv64.Tolerance = rv64.Tolerance()
    budget: Budget = Budget()
    limits: reference.Limits = reference.Limits()

    def __post_init__(self):
        require(type(self.decision) is Decision and type(self.tolerance) is rv64.Tolerance,
                "expected a checked decision and comparison policy")
        require(type(self.budget) is Budget and type(self.limits) is reference.Limits,
                "expected device and host budgets")
        require(type(self.cases) in (list, tuple) and 1 <= len(self.cases) <= MAX_CASES,
                f"expected one to {MAX_CASES} cases")
        object.__setattr__(self, "cases", tuple(self.cases))
        signature = self.decision.selected.program.signature
        names = set()
        total = 0
        for case in self.cases:
            require(type(case) is Case and case.name not in names, "expected unique case names")
            names.add(case.name)
            signature.check(case.inputs)
            total += case.nbytes
        require(total <= self.budget.input_bytes, "aggregate case bytes exceed input budget")
        require(self.calls <= self.budget.invocations, "native run count exceeds budget")
        require(self.work <= self.budget.work, "aggregate device work exceeds budget")
        require(self.evidence_bytes <= self.budget.evidence_bytes, "evidence bytes exceed budget")
        self.limits.check(self.graph.slice(self.graph.outputs, keep_inputs=True))

    @property
    def graph(self):
        return self.decision.selected.program.module.plan.source

    @property
    def calls(self):
        return len(self.cases)*len(self.decision.order)

    @property
    def work(self):
        return len(self.cases)*sum(choice.program.footprint.work for choice in self.decision.order)

    @property
    def evidence_bytes(self):
        """Upper bound on retained file contents including bounded logs and manifests."""
        size = 0
        for choice in self.decision.order:
            size += MAX_MANIFEST + sum(result_limits(choice.program.module.plan).values())
        return MAX_REPORT + len(self.cases)*size

    def describe(self):
        return {
            "decision": self.decision.describe(),
            "cases": [item.describe() for item in self.cases],
            "tolerance": asdict(self.tolerance), "reference_limits": asdict(self.limits),
            "budget": asdict(self.budget), "calls": self.calls, "aggregate_work": self.work,
            "maximum_evidence_bytes": self.evidence_bytes,
        }


@dataclass(frozen=True, slots=True)
class Observation:
    """One fully checked transaction. The timing statistic is SimX's maximum final core cycle."""

    run_sha256: str
    reference_sha256: str
    outputs_sha256: str
    exact_outputs: int
    output_count: int
    cycles: int
    instructions: int

    @classmethod
    def of(cls, workload, result, expected):
        checks = compare_outputs(workload.graph, expected, result.outputs, workload.tolerance)
        batches = result.metrics.batches
        cycles = max(core.mcycle for core in batches[-1].cumulative)
        instructions = sum(batch.instructions for batch in batches)
        require(cycles > 0 and instructions > 0, "empty native execution sample")
        return cls(result.digest(), _payload(expected), _payload(result.outputs),
                   sum(check.exact for check in checks), len(checks), cycles, instructions)


@dataclass(frozen=True, slots=True)
class Evaluation:
    candidate: Candidate
    results: tuple[Observation, ...]
    weighted_cycles: int
    weighted_instructions: int
    peak_cycles: int

    @property
    def ranking(self):
        return self.weighted_cycles, self.peak_cycles, self.weighted_instructions, self.candidate.ranking

    @classmethod
    def combine(cls, candidate, cases, observations):
        cycles = instructions = peak = 0
        for case, result in zip(cases, observations, strict=True):
            cycles += case.weight*result.cycles
            instructions += case.weight*result.instructions
            peak = max(peak, result.cycles)
        return cls(candidate, tuple(observations), cycles, instructions, peak)

    def describe(self):
        return {
            "alias": self.candidate.alias,
            "run_order": [asdict(r) for r in self.results],
            "weighted_cycles": self.weighted_cycles, "weighted_instructions": self.weighted_instructions,
            "peak_cycles": self.peak_cycles,
        }


def _slot(case_number, choice_number):
    return f"case-{case_number:02d}-variant-{choice_number:02d}"


@dataclass(frozen=True, slots=True)
class Assessment:
    workload: Workload
    directory: Path
    runner_sha256: str
    evaluations: tuple[Evaluation, ...]

    def __post_init__(self):
        require(type(self.workload) is Workload, "expected a checked assessment workload")
        require(type(self.evaluations) is tuple and all(type(v) is Evaluation for v in self.evaluations),
                "invalid assessment results")
        require(tuple(row.candidate for row in self.evaluations) == self.workload.decision.order,
                "incomplete assessment")
        for row in self.evaluations:
            require(type(row.results) is tuple and len(row.results) == len(self.workload.cases)
                    and all(type(r) is Observation for r in row.results), "incomplete evaluation row")
            require(row == Evaluation.combine(row.candidate, self.workload.cases, row.results),
                    "incorrect aggregate estimates")
        for i in range(len(self.workload.cases)):
            require(len({row.results[i].reference_sha256 for row in self.evaluations}) == 1,
                    "inconsistent independent output across candidate results")

    @property
    def ranking(self):
        return tuple(sorted(self.evaluations, key=lambda item: item.ranking))

    @property
    def best(self):
        return self.ranking[0].candidate

    def describe(self):
        return {
            "format": FORMAT, "workload": self.workload.describe(),
            "runner_sha256": self.runner_sha256,
            "evaluations": [row.describe() for row in self.evaluations],
            "order": tuple(r.candidate.alias for r in self.ranking),
            "selected": self.best.alias,
        }

    def encode(self):
        raw = encode_json(self.describe())
        require(len(raw) <= MAX_REPORT, "assessment report exceeds size limit")
        return raw

    def digest(self):
        return sha256(self.encode())

    def _locate(self, case_name, alias):
        cases = [c.name for c in self.workload.cases]
        aliases = [v.candidate.alias for v in self.evaluations]
        require(type(case_name) is str and case_name in cases, "unknown assessed input case")
        require(type(alias) is str and alias in aliases, "unmeasured kernel alias")
        return cases.index(case_name), aliases.index(alias)

    def profile(self, case_name, alias=None):
        """Reopen one pinned native result for per-submission traces and counters."""
        i, j = self._locate(case_name, self.best.alias if alias is None else alias)
        entry = self.evaluations[j]
        module = entry.candidate.program.module
        case = self.workload.cases[i]
        result = rv64.read_run(module, case.inputs, self.directory/_slot(i, j),
                               expected_sha256=entry.results[i].run_sha256)
        return rv64.Profile(module, result)

    def rerun(self, session, case_name: str, destination=None, *, timeout_s=120):
        """Repeat the winning launch on the exact measured case and compare the returned bits."""
        i, j = self._locate(case_name, self.best.alias)
        case = self.workload.cases[i]
        observed = self.evaluations[j].results[i]
        result = self.best.program.run(session, case.inputs, destination,
                                       constraints=self.workload.decision.request.constraints,
                                       timeout_s=timeout_s)
        require(_payload(result.outputs) == observed.outputs_sha256, "winner returned different output bytes")
        return result


def _measure(workload, root, session, timeout):
    choices = workload.decision.order
    records = [[] for _ in choices]
    runner = None
    for i, case in enumerate(workload.cases):
        expected = reference.evaluate(workload.graph, case.inputs, limits=workload.limits)
        for j, choice in enumerate(choices):
            program = choice.program
            slot = root/_slot(i, j)
            if session is None:
                result = rv64.read_run(program.module, case.inputs, slot)
            else:
                result = program.run(session, case.inputs, slot, timeout_s=timeout,
                                     constraints=workload.decision.request.constraints)
            captured = result.describe()["content"]["runner_sha256"]
            require(runner is None or captured == runner, "runner changed between measured launches")
            runner = captured
            records[j].append(Observation.of(workload, result, expected))
            del result
        del expected
    rows = tuple(Evaluation.combine(choice, workload.cases, samples)
                 for choice, samples in zip(choices, records, strict=True))
    return Assessment(workload, root, runner, rows)


def assess(workload: Workload, session: rv64.Session, directory, *, timeout_s=120) -> Assessment:
    """Run the full preflighted matrix. Publish completion only if every case passes."""
    require(type(workload) is Workload and type(session) is rv64.Session,
            "assessment requires a workload and an open SimX session")
    integer(timeout_s, "invocation timeout", 1, 86400)
    root = create(directory)
    result = _measure(workload, root, session, timeout_s)
    publish_new(root/MANIFEST, result.encode())
    return result


def verify(workload: Workload, directory, *, expected_sha256=None) -> Assessment:
    """Recheck every launch and weighted choice without starting SimX or compiling kernels."""
    require(type(workload) is Workload, "expected a checked assessment workload")
    root = Path(directory).absolute()
    slots = {_slot(i, j) for i in range(len(workload.cases)) for j in range(len(workload.decision.order))}
    _contents(root, {MANIFEST, *slots})
    payload = read_file(root/MANIFEST, limit=MAX_REPORT)
    if expected_sha256 is not None:
        require(sha256(payload) == expected_sha256, "assessment differs from expected digest")
    result = _measure(workload, root, None, None)
    require(result.encode() == payload, "assessment differs from independent revalidation")
    return result
