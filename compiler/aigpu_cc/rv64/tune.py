# SPDX-License-Identifier: Apache-2.0
"""Measured RV64 SimX schedule selection with replayable per-invocation evidence."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
from typing import Mapping

from ..bundle import publish_new, read_file
from ..ir import InvalidIR, Tensor
from ..ir.codec import encode_json
from ..ir.types import integer
from ..passes import CapacityError
from .artifact import Module
from .build import sha256
from .cache import Cache
from .compare import compare_graph
from .experiment import Design, Selection, select
from .repository import MAX_MANIFEST, create
from .result import Result, read_run
from .runtime import Session


MANIFEST = "measurement.json"
FORMAT = "aigpu.simx-rv64.measurement.v1"


def _path(index: int) -> str:
    return f"variant-{index:02d}"


def _invocation(ordinal: int) -> str:
    return f"run-{ordinal:02d}"


def _contents(directory: Path, expected: set[str]):
    if directory.resolve(strict=True) != directory or not directory.is_dir():
        raise InvalidIR("expected a private measurement directory")
    seen = set()
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.name not in expected or entry.is_symlink():
                raise InvalidIR(f"unexpected measurement member {entry.name!r}")
            seen.add(entry.name)
    if seen != expected:
        raise InvalidIR(f"missing measurement members {sorted(expected - seen)}")


@dataclass(frozen=True, slots=True)
class Sample:
    run_sha256: str
    outputs_sha256: str
    reference_sha256: str
    exact: int
    outputs: int
    max_cycles: int
    instructions: int
    max_absolute_finite: float
    max_relative_nonzero_finite: float

    @classmethod
    def verify(cls, design: Design, supplied: Mapping[str, Tensor], result: Result) -> Sample:
        checks = compare_graph(design.graph, supplied, result.outputs,
                               design.tolerance, limits=design.reference)
        cycles = max(c.mcycle for c in result.metrics.batches[-1].cumulative)
        instructions = sum(batch.instructions for batch in result.metrics.batches)
        if not cycles or not instructions:
            raise InvalidIR("cannot rank an empty counter sample")
        return cls(
            run_sha256=result.digest(),
            outputs_sha256=sha256(encode_json({c.name: c.device_sha256 for c in checks})),
            reference_sha256=sha256(encode_json({c.name: c.reference_sha256 for c in checks})),
            exact=sum(c.exact for c in checks),
            outputs=len(checks),
            max_cycles=cycles,
            instructions=instructions,
            max_absolute_finite=max(c.max_absolute_finite for c in checks),
            max_relative_nonzero_finite=max(c.max_relative_nonzero_finite for c in checks),
        )


def median_twice(values: tuple[int, ...]) -> int:
    """Twice the median, avoiding floating-point ties for large 64-bit counters."""
    if type(values) is not tuple or not values or any(type(n) is not int or n <= 0 for n in values):
        raise InvalidIR("expected positive integral measurements")
    ordered = sorted(values)
    return ordered[(len(values) - 1) // 2] + ordered[len(values) // 2]


@dataclass(frozen=True, slots=True)
class Measurement:
    index: int
    module_sha256: str
    image_sha256: str
    samples: tuple[Sample, ...]

    def __post_init__(self):
        if not self.samples or any(type(s) is not Sample for s in self.samples):
            raise InvalidIR("a measurement needs checked samples")
        if len({s.outputs_sha256 for s in self.samples}) != 1:
            raise InvalidIR(f"variant {self.index} returned nondeterministic output bytes")

    @property
    def cycles(self) -> tuple[int, ...]:
        return tuple(sample.max_cycles for sample in self.samples)

    @property
    def instructions(self) -> tuple[int, ...]:
        return tuple(sample.instructions for sample in self.samples)

    @property
    def ranking(self) -> tuple[int, int, int, int]:
        """Prioritize median maximum core MCYCLE, then upper tail, work and input order."""
        return (
            median_twice(self.cycles),
            max(self.cycles),
            median_twice(self.instructions),
            self.index,
        )

    def describe(self) -> dict:
        return {
            **asdict(self),
            "twice_median_cycles": self.ranking[0],
            "peak_cycles": self.ranking[1],
            "twice_median_instructions": self.ranking[2],
            "cycle_range": max(self.cycles) - min(self.cycles),
        }


@dataclass(frozen=True, slots=True)
class Report:
    """A complete experiment tied to the supplied graph, inputs and build environment."""

    directory: Path
    selection: Selection
    input_sha256: str
    runner_sha256: str
    identity_sha256: str
    records_sha256: str
    measurements: tuple[Measurement, ...]

    def __post_init__(self):
        indices = tuple(m.index for m in self.measurements)
        if not indices or indices != self.selection.measure:
            raise InvalidIR("measurement set differs from selected variants")
        repetitions = self.selection.design.budget.repetitions
        if any(len(m.samples) != repetitions for m in self.measurements):
            raise InvalidIR("measurements differ from repetition count")
        if len({s.reference_sha256 for m in self.measurements for s in m.samples}) != 1:
            raise InvalidIR("measurements disagree about the reference outputs")

    @property
    def ordered(self) -> tuple[Measurement, ...]:
        return tuple(sorted(self.measurements, key=lambda record: record.ranking))

    @property
    def best(self) -> Measurement:
        return self.ordered[0]

    def load(self, *, timeout_s: int = 30) -> Module:
        best = self.best
        root = self.directory / _path(best.index) / "module"
        return Module.read(root, expected_sha256=best.module_sha256, timeout_s=timeout_s)

    def describe(self) -> dict:
        return {
            "format": FORMAT,
            "selection": self.selection.describe(),
            "input_sha256": self.input_sha256,
            "runner_sha256": self.runner_sha256,
            "identity_sha256": self.identity_sha256,
            "records_sha256": self.records_sha256,
            "measurements": [m.describe() for m in self.measurements],
            "ranking": ["median of final max core MCYCLE", "peak of final max core MCYCLE",
                        "median of summed MINSTRET", "variant index"],
            "order": [m.index for m in self.ordered],
            "best": self.best.index,
            "module": f"{_path(self.best.index)}/module",
        }

    def serialize(self) -> bytes:
        contents = encode_json(self.describe())
        if len(contents) > MAX_MANIFEST:
            raise InvalidIR("measurement exceeds evidence limit")
        return contents

    def digest(self) -> str:
        return sha256(self.serialize())

    def summary(self) -> dict:
        return {
            "measurement_sha256": self.digest(),
            "design_sha256": self.selection.design.digest(),
            "invocations": self.selection.invocations,
            "measured": len(self.measurements),
            "rejected": len(self.selection.rejected),
            "best": self.best.index,
            "module": str(self.directory / _path(self.best.index) / "module"),
            "module_sha256": self.best.module_sha256,
            "simx_max_core_mcycles": self.best.cycles,
            "simx_sum_minstret": self.best.instructions,
        }


class _Experiment:
    def __init__(self, design: Design, supplied: Mapping[str, Tensor], timeout_s: int):
        self.timeout = integer(timeout_s, "individual operation timeout", 1, 86400)
        self.inputs = dict(supplied)
        design.graph.bindings(self.inputs)
        self.selection = select(design)
        self.design = design
        if not self.selection.measure:
            reasons = ", ".join(sorted({item.reason for item in self.selection.rejected}))
            raise CapacityError(f"no variant can be measured ({reasons})")
        self.plan_digests = {p.index: p.plan_sha256 for p in self.selection.predictions}
        self.runner = None
        self.identity = None
        self.records = None
        self.results = []

    def _module(self, index: int, module: Module):
        if module.plan.digest() != self.plan_digests[index]:
            raise InvalidIR(f"variant {index} did not compile the selected plan")
        if module.plan.source != self.design.graph or module.plan.options != self.design.variants[index]:
            raise InvalidIR("module does not implement its tuning variant")
        if self.identity is None:
            self.identity = module.identity
            self.records = module.records
        self.identity.compare(module.identity)
        if self.records != module.records:
            raise InvalidIR("compiler records changed during measurement")

    def _sample(self, result: Result) -> Sample:
        runner = result.describe()["content"]["runner_sha256"]
        if self.runner is None:
            self.runner = runner
        if runner != self.runner:
            raise InvalidIR("SimX host executable changed during measurement")
        return Sample.verify(self.design, self.inputs, result)

    def _record(self, index: int, module: Module, samples: list[Sample]):
        self.results.append(Measurement(index, module.digest(), module.image.vxbin_sha256,
                                        tuple(samples)))

    def run(self, root: Path, cache: Cache, session: Session, require_cached: bool):
        for index in self.selection.measure:
            options = self.design.variants[index]
            directory = create(root / _path(index))
            module = cache.compile(self.design.graph, options, timeout_s=self.timeout,
                                   require_cached=require_cached).module
            self._module(index, module)
            module.write(directory / "module")
            samples = []
            for repeat in range(self.design.budget.repetitions):
                path = directory / _invocation(repeat)
                result = session.run(module, self.inputs, path, timeout_s=self.timeout)
                samples.append(self._sample(result))
            self._record(index, module, samples)

    def read(self, root: Path):
        _contents(root, {MANIFEST, *(_path(i) for i in self.selection.measure)})
        repetitions = range(self.design.budget.repetitions)
        members = {"module", *(_invocation(i) for i in repetitions)}
        for index in self.selection.measure:
            directory = root / _path(index)
            _contents(directory, members)
            module = Module.read(directory / "module", timeout_s=self.timeout)
            self._module(index, module)
            samples = []
            for repeat in repetitions:
                path = directory / _invocation(repeat)
                samples.append(self._sample(read_run(module, self.inputs, path)))
            self._record(index, module, samples)

    def report(self, root: Path) -> Report:
        digests = {k: value.digest() for k, value in self.inputs.items()}
        records = {k: sha256(data) for k, data in self.records.files().items()}
        return Report(root, self.selection, sha256(encode_json(digests)), self.runner,
                      self.identity.digest(), sha256(encode_json(records)), tuple(self.results))


def tune(design: Design, inputs: Mapping[str, Tensor], cache: Cache, session: Session,
         destination: str | Path, *, timeout_s: int = 120, require_cached: bool = False) -> Report:
    """Run every selected variant and publish a winner only after full verification."""
    if (type(design) is not Design or type(session) is not Session
            or type(cache) is not Cache or type(require_cached) is not bool):
        raise InvalidIR("expected a design, native cache and open RV64 session")
    test = _Experiment(design, inputs, timeout_s)
    root = create(destination)
    test.run(root, cache, session, require_cached)
    report = test.report(root)
    publish_new(root / MANIFEST, report.serialize())
    return report


def verify_measurement(design: Design, inputs: Mapping[str, Tensor], directory: str | Path, *,
                       expected_sha256: str | None = None, timeout_s: int = 30) -> Report:
    """Rebuild the selection and every comparison using the caller's design and inputs."""
    if type(design) is not Design:
        raise InvalidIR("expected an independent tuning design")
    root = Path(directory).absolute()
    record = read_file(root / MANIFEST, limit=MAX_MANIFEST)
    if expected_sha256 is not None and sha256(record) != expected_sha256:
        raise InvalidIR("measurement digest differs from caller-supplied digest")
    test = _Experiment(design, inputs, timeout_s)
    test.read(root)
    report = test.report(root)
    if report.serialize() != record:
        raise InvalidIR("measurement differs from checked modules or results")
    return report
