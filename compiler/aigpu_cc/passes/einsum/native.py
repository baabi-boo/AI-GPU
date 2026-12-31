# SPDX-License-Identifier: Apache-2.0
"""Measure and replay distinct TensorIR contractions of the same mathematical expression."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
import os

from ... import rv64
from ...bundle import publish_new, read_file
from ...ir import InvalidIR
from ...ir.codec import encode_json
from ...ir.types import integer
from ...rv64.build import sha256
from ...rv64.repository import MAX_MANIFEST, create
from ...rv64.tune import median_twice

from .plan import Plan
from .program import Case, Program, Verification


_MANIFEST = "contractions.json"
_FORMAT = "aigpu.einsum.run.v1"


@dataclass(frozen=True, slots=True)
class Quota:
    """Maximum chosen paths, repeated SimX work and aggregate raw arena traffic."""

    paths: int = 8
    invocations: int = 32
    estimated_work: int = 1 << 32
    arena_bytes: int = 512 << 20

    def __post_init__(self):
        for name, maximum in (
                ("paths", 32), ("invocations", 128), ("estimated_work", 1 << 52), ("arena_bytes", 1 << 37)):
            integer(getattr(self, name), name, 1, maximum)


@dataclass(frozen=True, slots=True)
class Variant:
    program: Program
    native: rv64.Plan

    @property
    def choice(self):
        return self.program.choice

    @property
    def folder(self):
        return f"path-{self.choice}"

    @property
    def arena(self):
        return self.native.scheduled.plan.nbytes

    def describe(self):
        stages = self.native.stages
        return {
            "choice": self.choice,
            "program": self.program.describe(),
            "lowered_sha256": self.native.digest(),
            "estimated_work": self.native.work,
            "arena": self.arena,
            "launches": len(stages),
            "wmma_launches": sum(stage.wmma is not None for stage in stages),
            "wgmma_launches": sum(stage.wgmma is not None for stage in stages),
            "completions": self.native.completions,
        }


@dataclass(frozen=True, slots=True, init=False)
class Benchmark:
    """Prepare all requested paths under one common lowering and comparison policy."""

    plan: Plan
    variants: tuple[Variant, ...] = field(repr=False)
    options: rv64.Options
    tolerance: rv64.Tolerance
    quota: Quota
    repetitions: int
    estimated_work: int
    arena_bytes: int

    def __init__(self, plan: Plan, *, choices=None, gradients=False, differentiation=None,
                 options=rv64.Options(), tolerance=rv64.Tolerance(), quota=Quota(), repetitions=1):
        if type(plan) is not Plan or type(quota) is not Quota:
            raise InvalidIR("expected a contraction plan and a benchmark quota")
        if type(options) is not rv64.Options or type(tolerance) is not rv64.Tolerance:
            raise InvalidIR("expected RV64 options and an explicit tolerance")
        integer(repetitions, "repetitions", 1, quota.invocations)
        if choices is None:
            if len(plan.frontier) > quota.paths:
                raise InvalidIR("frontier exceeds path quota, explicitly select a subset")
            choices = tuple(range(len(plan.frontier)))
        if type(choices) not in (tuple, list) or not 1 <= len(choices) <= quota.paths:
            raise InvalidIR("choose one or more paths within the requested quota")
        choices = tuple(integer(i, "choice", 0, len(plan.frontier)-1) for i in choices)
        if len(set(choices)) != len(choices):
            raise InvalidIR("a path cannot be scheduled twice, use repetitions")
        integer(len(choices)*repetitions, "SimX invocations", 1, quota.invocations)
        prepared = []
        work = arena = 0
        for index in choices:
            program = Program(plan, index, gradients=gradients, differentiation=differentiation)
            item = Variant(program, rv64.lower(program.graph, options))
            if not item.native.stages:
                raise InvalidIR("no device operation to measure")
            work += repetitions*item.native.work
            arena += 2*repetitions*item.arena
            if work > quota.estimated_work or arena > quota.arena_bytes:
                raise InvalidIR("aggregate SimX work or arena transfer quota exceeded")
            prepared.append(item)
        for key, value in (
                ("plan", plan), ("variants", tuple(prepared)), ("options", options),
                ("repetitions", repetitions), ("tolerance", tolerance), ("quota", quota),
                ("estimated_work", work), ("arena_bytes", arena)):
            object.__setattr__(self, key, value)

    def describe(self):
        return {
            "equation": self.plan.equation.describe(),
            "variants": [item.describe() for item in self.variants],
            "options": self.options.describe(),
            "quota": asdict(self.quota),
            "tolerance": asdict(self.tolerance),
            "repetitions": self.repetitions,
            "invocations": self.repetitions*len(self.variants),
            "estimated_work": self.estimated_work,
            "arena_bytes": self.arena_bytes,
        }

    def _check(self, case):
        if type(case) is not Case:
            raise InvalidIR("expected a tested contraction case")
        self.variants[0].program.feed(case)

    def measure(self, case: Case, directory, cache: rv64.Cache, session: rv64.Session, *,
                require_cached=False, timeout_s=120):
        """Collect a complete sample for every selected variant, including failed comparisons."""
        self._check(case)
        if type(cache) is not rv64.Cache or type(session) is not rv64.Session:
            raise InvalidIR("expected a native cache and open SimX session")
        if type(require_cached) is not bool:
            raise InvalidIR("require_cached must be boolean")
        root = create(directory)

        def build(item, folder):
            folder.mkdir(mode=0o700)
            result = cache.compile(item.program.graph, self.options, timeout_s=timeout_s,
                                   require_cached=require_cached)
            result.module.write(folder/"module")
            return result.module

        def run(module, inputs, destination):
            return session.run(module, inputs, destination, timeout_s=timeout_s)

        report = _collect(self, root, case, build, run)
        publish_new(root/_MANIFEST, report.serialize())
        return report

    def replay(self, case: Case, directory, *, expected_sha256=None, timeout_s=30):
        """Reconstruct every native image and output check without executing the device."""
        self._check(case)
        root = Path(directory).absolute()
        _only(root, {_MANIFEST, *(item.folder for item in self.variants)})
        raw = read_file(root/_MANIFEST, limit=MAX_MANIFEST)
        if expected_sha256 is not None and sha256(raw) != expected_sha256:
            raise InvalidIR("contraction report differs from supplied digest")

        def load(item, folder):
            _only(folder, {"module", *(f"run-{i}" for i in range(self.repetitions))})
            return rv64.Module.read(folder/"module", timeout_s=timeout_s)

        report = _collect(self, root, case, load, rv64.read_run)
        if report.serialize() != raw:
            raise InvalidIR("contraction report does not match replay")
        return report


def _only(directory, expected):
    if directory.resolve(strict=True) != directory or not directory.is_dir():
        raise InvalidIR("expected a private measurement directory")
    found = set()
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.name not in expected or entry.is_symlink():
                raise InvalidIR(f"unexpected measurement member {entry.name!r}")
            found.add(entry.name)
    if found != expected:
        raise InvalidIR("incomplete contraction measurement")


@dataclass(frozen=True, slots=True)
class Sample:
    sha256: str
    instructions: int
    cycles: int
    verification: Verification

    def describe(self):
        return {
            "run_sha256": self.sha256,
            "instructions": self.instructions,
            "cycles": self.cycles,
            "verification": self.verification.describe(),
        }


@dataclass(frozen=True, slots=True)
class Measurement:
    variant: Variant
    module_sha256: str
    samples: tuple[Sample, ...]

    def __post_init__(self):
        if not self.samples or len({s.verification.digest for s in self.samples}) != 1:
            raise InvalidIR("missing or inconsistent contraction output bytes across repetitions")

    @property
    def passed(self):
        return all(s.verification.passed for s in self.samples)

    @property
    def order(self):
        cycles = tuple(s.cycles for s in self.samples)
        instructions = tuple(s.instructions for s in self.samples)
        return median_twice(cycles), max(cycles), median_twice(instructions), self.variant.choice

    def describe(self):
        return {
            "choice": self.variant.choice,
            "passed": self.passed,
            "module_sha256": self.module_sha256,
            "samples": [item.describe() for item in self.samples],
            "twice_median_cycles": self.order[0],
            "peak_cycles": self.order[1],
            "twice_median_instructions": self.order[2],
        }


@dataclass(frozen=True, slots=True)
class Report:
    directory: Path
    benchmark: Benchmark
    case: Case
    measurements: tuple[Measurement, ...]
    runner_sha256: str
    identity_sha256: str

    @property
    def accepted(self):
        return tuple(sorted((m for m in self.measurements if m.passed), key=lambda m: m.order))

    @property
    def best(self):
        items = self.accepted
        if not items:
            raise ArithmeticError("no measured path met the exact-oracle tolerance")
        return items[0]

    def load(self, *, timeout_s=30):
        selected = self.best
        return rv64.Module.read(self.directory/selected.variant.folder/"module",
                                expected_sha256=selected.module_sha256, timeout_s=timeout_s)

    def describe(self):
        order = [item.variant.choice for item in self.accepted]
        return {
            "format": _FORMAT,
            "benchmark": self.benchmark.describe(),
            "case": self.case.describe(),
            "measurements": [item.describe() for item in self.measurements],
            "runner_sha256": self.runner_sha256,
            "identity_sha256": self.identity_sha256,
            "accepted": order,
            "best": order[0] if order else None,
        }

    def serialize(self):
        raw = encode_json(self.describe())
        if len(raw) > MAX_MANIFEST:
            raise InvalidIR("contraction report exceeds the archive limit")
        return raw

    def digest(self):
        return sha256(self.serialize())


def _collect(benchmark, root, case, prepare, invoke):
    identities = set()
    runners = set()
    records = []
    for item in benchmark.variants:
        folder = root/item.folder
        module = prepare(item, folder)
        if module.plan.digest() != item.native.digest():
            raise InvalidIR("compiled graph differs from planned contraction")
        identities.add(module.identity.digest())
        supplied = item.program.feed(case)
        measurements = []
        for ordinal in range(benchmark.repetitions):
            result = invoke(module, supplied, folder/f"run-{ordinal}")
            runners.add(result.describe()["content"]["runner_sha256"])
            if len(identities) != 1 or len(runners) != 1:
                raise InvalidIR("inconsistent build or runner identity across paths")
            checked = item.program.check(case, result.outputs, benchmark.tolerance)
            cycles = max(core.mcycle for core in result.metrics.batches[-1].cumulative)
            instructions = sum(batch.instructions for batch in result.metrics.batches)
            if not cycles or not instructions:
                raise InvalidIR("empty hardware counter measurement")
            measurements.append(Sample(result.digest(), instructions, cycles, checked))
            del result
        records.append(Measurement(item, module.digest(), tuple(measurements)))
        del module
    return Report(root, benchmark, case, tuple(records), runners.pop(), identities.pop())
