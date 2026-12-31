# SPDX-License-Identifier: Apache-2.0
"""Persist and recheck a dispatch with its exact module, inputs and output checkpoint."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from aigpu_cc import Builder, Tensor, rv64
from aigpu_cc.bundle import publish_new, read_file
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.ir.types import integer
from aigpu_cc.rv64.build import sha256
from aigpu_cc.rv64.repository import MAX_MANIFEST, create

from ..archive import Archive
from ..contracts import require
from ..runtime import SimX
from .analysis import rational
from .binding import Binding
from .design import Design
from .measure import _members
from .oracle import CrossCheck, DeviceCheck, Golden
from .samples import Case, Corpus, content_digest
from .study import Study
from .table import DispatchTable


FORMAT = "aigpu.jit.application.v1"
MANIFEST = "application.json"


@dataclass(frozen=True, slots=True)
class Drift:
    """An actual invocation against prior runs of the same input and executable."""

    case: str
    ordinal: int
    rounds: int
    cycles: int
    instructions: int
    cycles_min: int
    cycles_max: int
    instructions_min: int
    instructions_max: int
    cycle_ratio: Fraction
    instruction_ratio: Fraction

    def describe(self):
        return {
            **asdict(self),
            "cycle_ratio": rational(self.cycle_ratio),
            "instruction_ratio": rational(self.instruction_ratio),
            "cycles_in_range": self.cycles_min <= self.cycles <= self.cycles_max,
            "instructions_in_range": self.instructions_min <= self.instructions <= self.instructions_max,
        }


@dataclass(frozen=True, slots=True)
class Application:
    """Checked native readback associated with exactly one pinned table decision."""

    table_sha256: str
    entry: Binding
    inputs_sha256: str
    expected_sha256: str | None
    outputs: Mapping[str, Tensor]
    profile: rv64.Profile
    precheck: CrossCheck
    checked: DeviceCheck

    def __post_init__(self):
        object.__setattr__(self, "outputs", MappingProxyType(dict(self.outputs)))
        require(self.profile.module.digest() == self.entry.module_sha256,
                "application was produced by a different native module")
        content = self.profile.result.describe()["content"]
        require(content["runner_sha256"] == self.entry.runner_sha256, "different native launcher")
        require(self.checked.outputs_sha256 == content_digest(self.outputs), "different readback tensors")

    @property
    def counters(self):
        return self.profile.result.metrics.batches[-1].cumulative

    @property
    def cycles(self):
        return max(c.mcycle for c in self.counters)

    @property
    def instructions(self):
        return sum(c.minstret for c in self.counters)

    def describe(self) -> dict:
        return {
            "format": FORMAT,
            "dispatch_sha256": self.table_sha256,
            "binding": asdict(self.entry),
            "run_sha256": self.profile.result.digest(),
            "inputs_sha256": self.inputs_sha256,
            "expected_sha256": self.expected_sha256,
            "host": asdict(self.precheck),
            "device": asdict(self.checked),
            "simx_max_mcycle": self.cycles,
            "simx_sum_minstret": self.instructions,
        }

    def encode(self) -> bytes:
        data = encode_json(self.describe())
        require(len(data) <= MAX_MANIFEST, "application metadata exceeds byte limit")
        return data

    def digest(self) -> str:
        return sha256(self.encode())

    def drift(self, study: Study, corpus: Corpus, case_index: int) -> Drift:
        """Compare new counters with repeated measurements on the original calibration payload."""
        require(type(study) is Study and type(corpus) is Corpus, "expected a study and measured corpus")
        require(study.digest() == self.entry.study_sha256 and corpus.digest() == study.corpus_sha256,
                "different study or calibration data")
        index = integer(case_index, "case index", 0, len(corpus.cases)-1)
        calibration = corpus.cases[index]
        require(content_digest(calibration.inputs) == self.inputs_sha256, "calibration inputs differ")
        samples = study.board.measured(self.entry.index)
        prior = [s for s in samples if s.trial.case == index]
        stats = study.board.last(self.entry.index).cases[index]
        require(len(prior) == stats.cycles.n, "incomplete measurements")
        require(all(s.checks.outputs_sha256 == self.checked.outputs_sha256 for s in prior),
                "repeated calibration produced different outputs")
        return Drift(
            case=calibration.name, ordinal=index, rounds=len(prior),
            cycles=self.cycles, instructions=self.instructions,
            cycles_min=stats.cycles.minimum, cycles_max=stats.cycles.maximum,
            instructions_min=stats.instructions.minimum, instructions_max=stats.instructions.maximum,
            cycle_ratio=Fraction(2 * self.cycles, stats.cycles.twice_median),
            instruction_ratio=Fraction(2 * self.instructions, stats.instructions.twice_median),
        )


def _expected(case: Case):
    return None if case.expected is None else content_digest(case.expected)


def _metadata(application: Application):
    return {
        "application_sha256": application.digest(),
        "dispatch_sha256": application.table_sha256,
        "module_sha256": application.entry.module_sha256,
    }


def run_application(device: SimX, table: DispatchTable, design: Design, case: Case,
                    destination: str | Path, *, timeout_s: int = 120) -> Application:
    """Apply one decision without modifying host inputs and export a portable verification record."""
    from aigpu_cc.frontend import write_checkpoint

    require(type(table) is DispatchTable, "expected a pinned deployment table")
    entry = table.lookup(design, case)
    root = create(destination)
    result = entry.run(device, design, case, destination=root / "native", timeout_s=timeout_s)
    report = result.report
    application = Application(table.digest(), entry, content_digest(case.inputs), _expected(case),
                              report.outputs, report.profile, result.precheck, result.checked)
    report.executable.module.write(root / "module")
    write_checkpoint(root / "outputs", report.outputs, metadata=_metadata(application)).verify()
    _members(root, {"outputs", "module", "native"})
    publish_new(root / MANIFEST, application.encode())
    return application


def _readback(root: Path, application: Application, design: Design):
    from aigpu_cc.frontend import load_bindings
    from aigpu_sdk.weights import open_weights

    builder = Builder("deployment")
    names = [builder.input(name, value.type) for name, value in application.outputs.items()]
    graph = builder.finish(*names)
    with open_weights(root / "outputs") as checkpoint:
        require(dict(checkpoint.metadata) == _metadata(application),
                "saved outputs refer to another application")
        tensors = load_bindings(graph, checkpoint, exact=True, max_bytes=design.bytes_per_case)
        require(tensors == application.outputs, "exported tensors differ from native readback")


def verify_application(table: DispatchTable, design: Design, case: Case, directory: str | Path,
                       *, expected_sha256: str | None = None, timeout_s: int = 120) -> Application:
    """Check deterministic evidence and safetensors contents without running any stored binary."""
    require(type(table) is DispatchTable, "expected a pinned deployment table")
    entry = table.lookup(design, case)
    root = Path(directory).absolute()
    _members(root, {MANIFEST, "outputs", "module", "native"})
    receipt = read_file(root / MANIFEST, limit=MAX_MANIFEST)
    require(expected_sha256 is None or sha256(receipt) == expected_sha256,
            "application differs from supplied digest")
    module = rv64.Module.read(root / "module", expected_sha256=entry.module_sha256, timeout_s=timeout_s)
    variant = design.compile(entry.index)
    require(Archive(variant).digest() == entry.archive_sha256, "specialization archive changed")
    config = design.space.configs[entry.index]
    require(config.digest() == entry.config_sha256 and config.options(variant) == module.plan.options,
            "different compilation settings")
    require(module.plan.source == variant.graph and module.plan.digest() == entry.plan_sha256,
            "different native launch plan")
    require(module.image.vxbin_sha256 == entry.image_sha256 and len(module.vxbin) == entry.image_bytes
            and module.identity.digest() == entry.identity_sha256, "deployment image or target changed")
    golden = Golden.compute(design, case)
    precheck = golden.host(variant, entry.index)
    result = rv64.read_run(module, case.inputs, root / "native")
    checks = golden.device(variant, entry.index, result)
    application = Application(table.digest(), entry, content_digest(case.inputs), _expected(case),
                              variant.outputs(result.outputs), rv64.Profile(module, result), precheck, checks)
    require(application.encode() == receipt, "application differs from verified readback")
    _readback(root, application, design)
    return application
