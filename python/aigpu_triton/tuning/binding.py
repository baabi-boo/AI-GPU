# SPDX-License-Identifier: Apache-2.0
"""A tensor-free decision and its checked path back to the trusted native cache."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from pathlib import Path

from aigpu_cc.ir.codec import encode_json
from aigpu_cc.ir.types import MAX_ADDRESS, integer
from aigpu_cc.rv64.build import sha256
from aigpu_cc.rv64.experiment import MAX_VARIANTS

from ..archive import Archive
from ..contracts import flag, require
from ..runtime import Executable, Report, SimX
from ..signature import destinations, writeback
from .design import BoundDesign, Design
from .oracle import CrossCheck, DeviceCheck, Golden
from .samples import Case
from .store import KEY
from .study import Study


@dataclass(frozen=True, slots=True)
class Applied:
    """A final, independently executed invocation, excluded from all rankings."""

    report: Report
    study_sha256: str
    precheck: CrossCheck
    checked: DeviceCheck

    def describe(self) -> dict:
        return {
            "study_sha256": self.study_sha256,
            "host_precheck": asdict(self.precheck),
            "device_check": asdict(self.checked),
            "launch": self.report.describe(),
        }


def snapshot(bound: BoundDesign, copy: bool, expected) -> Case:
    require(type(bound) is BoundDesign, "expected a bound kernel search")
    design = bound.design
    if flag(copy, "writeback"):
        signature = design.baseline.signature
        types = {name: signature.named(name).spec for name in design.baseline.output_names}
        destinations(types, bound.arguments)
    return Case.snapshot(design, bound.arguments, expected=expected)


def finish(bound: BoundDesign, result: Applied, copy: bool) -> Applied:
    if not copy:
        return result
    writeback(result.report.outputs, bound.arguments)
    return replace(result, report=replace(result.report, copied=True))


def _digest(value):
    require(type(value) is str and KEY.fullmatch(value), "invalid decision digest")


@dataclass(frozen=True, slots=True)
class Binding:
    """One measured, fully checked key-to-module mapping. Contains no file paths."""

    key: str
    design_sha256: str
    study_sha256: str
    index: int
    config_sha256: str
    archive_sha256: str
    module_sha256: str
    plan_sha256: str
    image_sha256: str
    image_bytes: int
    identity_sha256: str
    runner_sha256: str

    def __post_init__(self):
        for digest in (
            self.key, self.design_sha256, self.study_sha256, self.config_sha256,
            self.archive_sha256, self.module_sha256, self.plan_sha256, self.image_sha256,
            self.identity_sha256, self.runner_sha256,
        ):
            _digest(digest)
        integer(self.index, "configuration index", 0, MAX_VARIANTS - 1)
        integer(self.image_bytes, "VXBIN bytes", 1, MAX_ADDRESS)

    @classmethod
    def measured(cls, study: Study, index: int) -> Binding:
        require(type(study) is Study, "expected a verified study")
        integer(index, "configuration index", 0, MAX_VARIANTS - 1)
        require(index in study.board.order, "deployment requires a completed finalist")
        image = study.image(index)
        design = study.selection.design
        config = design.space.configs[index]
        return cls(
            study.dispatch_key, design.digest(), study.digest(), index, config.digest(),
            image.archive_sha256, image.module_sha256, image.plan_sha256,
            image.executable_sha256, image.image_bytes, study.identity_sha256,
            study.board.runner_sha256,
        )

    def check(self, design: Design, case: Case):
        require(type(design) is Design and type(case) is Case, "expected a design and checked case")
        require(sha256(encode_json(case.key(design))) == self.key,
                "input dispatch key differs from the measurement")

    def load(self, device: SimX, design: Design) -> Executable:
        """Resolve trusted cache bytes. Never execute an image from a measurement directory."""
        require(type(device) is SimX and device.cache is not None, "execution requires a native cache")
        require(type(design) is Design and design.digest() == self.design_sha256,
                "deployment design differs from the measurement")
        variant = design.compile(self.index)
        config = design.space.configs[self.index]
        require(config.digest() == self.config_sha256, "configuration changed")
        require(Archive(variant).digest() == self.archive_sha256, "specialization changed")
        executable = device.compile(variant, config.options(variant), require_cached=True,
                                    expected_module=self.module_sha256)
        module = executable.module
        require(module.plan.digest() == self.plan_sha256, "launch plan differs from the measurement")
        require(module.identity.digest() == self.identity_sha256, "different build target")
        require(module.image.vxbin_sha256 == self.image_sha256 and len(module.vxbin) == self.image_bytes,
                "native image changed")
        return executable

    def run(self, device: SimX, design: Design, case: Case, *, destination: str | Path | None = None,
            timeout_s: int = 120) -> Applied:
        """Always compare the current payload even when no measurement inputs were retained."""
        self.check(design, case)
        integer(timeout_s, "individual operation timeout", 1, 86400)
        oracle = Golden.compute(design, case)
        executable = self.load(device, design)
        variant = executable.compilation
        precheck = oracle.host(variant, self.index)
        report = device.run(executable, case.inputs, expected_module=self.module_sha256,
                            require_cached=True, destination=destination, timeout_s=timeout_s)
        require(report.result.describe()["content"]["runner_sha256"] == self.runner_sha256,
                "SimX launcher differs from the measurement")
        checked = oracle.device(variant, self.index, report.result)
        return Applied(report, self.study_sha256, precheck, checked)
