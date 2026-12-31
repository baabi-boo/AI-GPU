# SPDX-License-Identifier: Apache-2.0
"""Public, tensor-free summaries of a verified native tuning session."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from aigpu_cc import rv64
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.rv64.build import sha256
from aigpu_cc.rv64.repository import MAX_MANIFEST

from ..contracts import require
from .scoreboard import Scoreboard
from .select import Selection


FORMAT = "aigpu.jit.study.v1"
MANIFEST = "study.json"
PREFLIGHT = "preflight.json"
DECLARATION = "request.json"
BASELINE = "baseline.jit"


def variant_name(index: int) -> str:
    return f"variant-{index:02d}"


@dataclass(frozen=True, slots=True)
class Image:
    index: int
    archive_sha256: str
    module_sha256: str
    plan_sha256: str
    executable_sha256: str
    image_bytes: int
    module_bytes: int
    inventory: tuple[tuple[str, int], ...]

    @classmethod
    def record(cls, index: int, digest: str, module: rv64.Module) -> Image:
        sites = {
            "dxa": sum(len(item.dxa_sites) for item in module.inventories),
            "wmma": sum(dict(item.mix).get("wmma", 0) for item in module.inventories),
        }
        groups = sum(dict(item.mix).get("wgmma", 0) for item in module.inventories)
        if groups:
            sites["wgmma"] = groups
        shuffles = sum(len(item.butterfly_sites) for item in module.inventories)
        if shuffles:
            sites["butterfly"] = shuffles
        loads = sum(len(item.scale_sites) for item in module.inventories)
        if loads:
            sites["scale_load"] = loads
        selectors = sum(len(item.selector_sites) for item in module.inventories)
        if selectors:
            sites["selector_load"] = selectors
        return cls(index, digest, module.digest(), module.plan.digest(), module.image.vxbin_sha256,
                   len(module.vxbin), sum(len(raw) for raw in module.files.values()),
                   tuple(sorted(sites.items())))


@dataclass(frozen=True, slots=True)
class Study:
    """A measured race. Source design and observations are separate from the filesystem path."""

    directory: Path
    selection: Selection
    dispatch_key: str
    corpus_sha256: str
    preflight_sha256: str
    identity_sha256: str
    records_sha256: str
    modules: tuple[Image, ...]
    board: Scoreboard

    def __post_init__(self):
        self.selection.check()
        indices = tuple(m.index for m in self.modules)
        require(indices == self.selection.selected, "incomplete native module inventory")
        require(len(self.board.weights) == self.selection.case_count, "inconsistent case count")
        require(len(self.board.rounds) == self.selection.design.policy.budget.repetitions,
                "incomplete measurements")
        require({item.index for item in self.board.rounds[0].standings} == set(indices),
                "unmeasured native modules")
        require(len(self.board.observations) <= self.selection.reservation.invocations,
                "more runs than reserved")
        require(sum(m.module_bytes for m in self.modules) <= self.selection.design.policy.budget.image_bytes,
                "too many retained native artifact bytes")
        for item in self.modules:
            forecast = self.selection.forecast(item.index)
            require(forecast.plan_sha256 == item.plan_sha256 and forecast.archive_sha256 == item.archive_sha256,
                    "module differs from its planned specialization")

    @property
    def winner(self) -> int:
        return self.board.best.index

    @property
    def config(self):
        return self.selection.design.space.configs[self.winner]

    @property
    def module(self) -> Image:
        return self.image(self.winner)

    def image(self, index: int) -> Image:
        for entry in self.modules:
            if entry.index == index:
                return entry
        raise KeyError(index)

    def describe(self) -> dict:
        return {
            "format": FORMAT,
            "target": "simx-rv64",
            "selection_sha256": self.selection.digest(),
            "key_sha256": self.dispatch_key,
            "corpus_sha256": self.corpus_sha256,
            "preflight_sha256": self.preflight_sha256,
            "build_identity_sha256": self.identity_sha256,
            "build_records_sha256": self.records_sha256,
            "images": [asdict(module) for module in self.modules],
            "scores": self.board.describe(),
            "winning_config": self.config.describe(),
            "winning_module_sha256": self.module.module_sha256,
        }

    def encode(self) -> bytes:
        data = encode_json(self.describe())
        require(len(data) <= MAX_MANIFEST, "study manifest exceeds native evidence limit")
        return data

    def digest(self) -> str:
        return sha256(self.encode())

    def summary(self) -> dict:
        observations = self.board.measured(self.winner)
        return {
            "study_sha256": self.digest(),
            "design_sha256": self.selection.design.digest(),
            "key_sha256": self.dispatch_key,
            "corpus_sha256": self.corpus_sha256,
            "directory": str(self.directory),
            "cases": self.selection.case_count,
            "selected": self.selection.selected,
            "rejected": len(self.selection.rejected),
            "finalists": self.board.order,
            "runs": len(self.board.observations),
            "reserved_runs": self.selection.reservation.invocations,
            "warmups": sum(o.trial.warmup for o in self.board.observations),
            "winner": self.winner,
            "config": self.config.describe(),
            "module_sha256": self.module.module_sha256,
            "sites": dict(self.module.inventory),
            "rank": self.board.best.rank,
            "objective": self.board.best.objective,
            "simx_max_core_mcycle": [s.cycles for s in observations],
            "simx_sum_minstret": [s.instructions for s in observations],
        }

    def profile(self, ordinal: int, case, *, timeout_s: int = 30) -> rv64.Profile:
        """Read and recheck one trial with the exact input values."""
        from aigpu_cc.ir.types import integer
        from .samples import Case

        require(type(case) is Case, "a trial profile requires an input case")
        item = self.board.observations[integer(ordinal, "trial", 0, len(self.board.observations)-1)]
        trial = item.trial
        path = self.directory / variant_name(trial.index)
        module = rv64.Module.read(path / "module", expected_sha256=item.image_module_sha256,
                                  timeout_s=timeout_s)
        design = self.selection.design
        case.check(design)
        result = rv64.verify_run(module, case.inputs, path / trial.location, expected_sha256=item.run_sha256,
                                 tolerance=design.policy.tolerance, limits=design.policy.limits)
        return rv64.Profile(module, result.result)
