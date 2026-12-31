# SPDX-License-Identifier: Apache-2.0
"""Preflight and measure multiple independent workloads as one bounded experiment."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path

from aigpu_cc.bundle import publish_new, read_file
from aigpu_cc.ir.codec import decode_json, encode_json
from aigpu_cc.ir.types import MAX_ADDRESS, check_name, integer
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64.build import sha256
from aigpu_cc.rv64.experiment import MAX_COMPILE, MAX_MEASUREMENTS
from aigpu_cc.rv64.repository import MAX_MANIFEST, create

from ..contracts import Limits, flag, require
from ..runtime import SimX
from . import calibration
from .analysis import Envelope
from .config import settings
from .design import read_design
from .measure import _measure, _members, _verify
from .oracle import Preflight, _prepare
from .policy import OBJECTIVES
from .portfolio import MAX_KEYS, Portfolio, Storage, Workload
from .samples import Corpus
from .select import Selection, select
from .study import MANIFEST as STUDY_MANIFEST, Study
from .table import DispatchTable


DECLARATION = "aigpu.jit.campaign.v1"
FORMAT = "aigpu.jit.campaign-result.v1"
MANIFEST = "campaign.json"


def _location(position):
    return f"workload-{position:03d}"


@dataclass(frozen=True, slots=True)
class Quota:
    """Global upper bounds. Every per-study budget still applies."""

    builds: int = 32
    invocations: int = 256
    device_work: int = 2_000_000_000
    oracle_work: int = 4_000_000_000
    arena_traffic: int = 4 << 30
    corpus_bytes: int = 512 << 20
    source_bytes: int = 128 << 20

    def __post_init__(self):
        integer(self.builds, "aggregate builds", 1, MAX_KEYS * MAX_COMPILE)
        integer(self.invocations, "aggregate invocations", 1, MAX_KEYS * MAX_MEASUREMENTS)
        integer(self.device_work, "aggregate device work", 1, (1 << 63) - 1)
        integer(self.oracle_work, "aggregate oracle work", 1, (1 << 63) - 1)
        integer(self.arena_traffic, "aggregate arena traffic", 1, MAX_ADDRESS)
        integer(self.corpus_bytes, "aggregate calibration bytes", 1, MAX_ADDRESS)
        integer(self.source_bytes, "aggregate source bytes", 1, MAX_ADDRESS)

    def check(self, totals: dict):
        for name, limit in asdict(self).items():
            if totals[name] > limit:
                raise CapacityError(f"campaign needs {totals[name]} {name} with limit {limit}")


@dataclass(frozen=True, slots=True)
class Job:
    name: str
    corpus: Corpus
    weight: int = 1
    envelope: Envelope = Envelope()

    def __post_init__(self):
        check_name(self.name, "workload")
        require(type(self.corpus) is Corpus and type(self.envelope) is Envelope,
                "expected a calibration corpus and measurement envelope")
        integer(self.weight, "workload frequency", 1, 1_000_000_000)
        require(self.envelope.min_repetitions <= self.corpus.design.policy.budget.repetitions,
                "deployment requires more measurements than planned")

    def describe(self):
        return {
            "name": self.name,
            "key": self.corpus.key,
            "corpus_sha256": self.corpus.digest(),
            "design_sha256": self.corpus.design.digest(),
            "weight": self.weight,
            "envelope": asdict(self.envelope),
        }


def _offset(directory: Path, name):
    require(type(name) is str and name, "expected a path relative to the campaign document")
    return directory / name


def _job(root: Path, record: dict, remaining: int, limits: Limits):
    required = {"name", "source", "request"}
    allowed = required | {"weight", "envelope", "cases", "calibration", "calibration_sha256", "aliases"}
    require(type(record) is dict and required <= set(record) <= allowed, "invalid workload fields")
    aliases = record.get("aliases", ["tl"])
    require(type(aliases) is list and aliases and all(type(item) is str for item in aliases),
            "expected a nonempty list of language aliases")
    require(("cases" in record) != ("calibration" in record),
            "select case files or a calibration archive")
    check_name(record["name"], "workload")
    weight = integer(record.get("weight", 1), "workload frequency", 1, 1_000_000_000)
    envelope = Envelope(**settings(record.get("envelope", {}), Envelope))
    design = read_design(_offset(root, record["source"]), _offset(root, record["request"]),
                         aliases=tuple(aliases), limits=limits)
    if "calibration" in record:
        corpus = calibration.load(
            design, _offset(root, record["calibration"]), expected_sha256=record.get("calibration_sha256"),
            max_bytes=remaining,
        )
    else:
        require("calibration_sha256" not in record, "calibration digest without archive")
        rows = record["cases"]
        require(type(rows) is list and all(type(row) is dict for row in rows),
                "expected named case files")
        files = []
        for item in rows:
            entry = dict(item)
            for key in ("inputs", "expected"):
                if entry.get(key) is not None:
                    entry[key] = str(_offset(root, entry[key]))
            files.append(entry)
        corpus = Corpus.read(design, files, max_bytes=remaining)
    return Job(record["name"], corpus, weight, envelope)


@dataclass(frozen=True, slots=True)
class Campaign:
    jobs: tuple[Job, ...]
    storage: Storage
    objective: str = "cycles"
    quota: Quota = Quota()

    def __post_init__(self):
        require(type(self.jobs) in (list, tuple) and 1 <= len(self.jobs) <= MAX_KEYS
                and all(type(item) is Job for item in self.jobs), "expected a bounded workload list")
        object.__setattr__(self, "jobs", tuple(self.jobs))
        require(type(self.storage) is Storage and type(self.quota) is Quota,
                "expected storage and campaign budgets")
        require(type(self.objective) is str and self.objective in OBJECTIVES,
                "unknown campaign objective")
        require(len({j.name for j in self.jobs}) == len(self.jobs), "duplicate campaign workload name")
        require(len({j.corpus.key for j in self.jobs}) == len(self.jobs),
                "duplicate dispatch key, combine cases in one workload")
        if sum(job.corpus.nbytes for job in self.jobs) > self.quota.corpus_bytes:
            raise CapacityError("campaign calibration storage exceeded")

    @classmethod
    def read(cls, path: str | Path, *, limits: Limits = Limits()) -> Campaign:
        """Resolve explicit data paths relative to the supplied launch document."""
        source = Path(path).absolute()
        record = decode_json(read_file(source, limit=MAX_MANIFEST), limit=MAX_MANIFEST)
        require(type(record) is dict and record.get("format") == DECLARATION,
                "unknown campaign declaration")
        data = settings({k: v for k, v in record.items() if k != "format"},
                        cls, required=("jobs", "storage"))
        entries = data["jobs"]
        require(type(entries) is list and 1 <= len(entries) <= MAX_KEYS, "invalid workload count")
        quota = Quota(**settings(record.get("quota", {}), Quota))
        storage = Storage(**settings(record["storage"], Storage, required=("max_bytes",)))
        remaining = quota.corpus_bytes
        jobs = []
        for entry in entries:
            job = _job(source.parent, entry, remaining, limits)
            remaining -= job.corpus.nbytes
            jobs.append(job)
        return cls(tuple(jobs), storage, record.get("objective", "cycles"), quota)

    def describe(self):
        return {
            "jobs": [job.describe() for job in self.jobs],
            "quota": asdict(self.quota),
            "storage": asdict(self.storage),
            "objective": self.objective,
        }

    def digest(self):
        return sha256(encode_json(self.describe()))

    def plan(self) -> CampaignPlan:
        totals = {k: 0 for k in asdict(self.quota)}
        inventory = []
        for job in self.jobs:
            selection = select(job.corpus.design, cases=len(job.corpus.cases))
            selection.check()
            needs = asdict(selection.reservation)
            # Account for external expectations as well as reusable baseline results.
            needs["corpus_bytes"] = job.corpus.nbytes
            for name, amount in needs.items():
                totals[name] += amount
            self.quota.check(totals)
            inventory.append(selection)
        return CampaignPlan(self, tuple(inventory), tuple(sorted(totals.items())))

    def measure(self, device: SimX, destination: str | Path, *, require_cached: bool = False,
                timeout_s: int = 120) -> CampaignResult:
        require(type(device) is SimX, "measurement requires a SimX device")
        require(not flag(require_cached, "require_cached") or device.cache is not None,
                "no native cache selected")
        integer(timeout_s, "timeout per operation", 1, 86400)
        # Check the entire calibration set and every static schedule before
        # allocating any native artifact or issuing a measurement launch.
        plan = self.plan()
        validated = plan.prepare()
        root = create(destination)
        studies = tuple(
            _measure(device, prepared, root / _location(i), require_cached, timeout_s)
            for i, prepared in enumerate(validated)
        )
        result = CampaignResult.combine(plan, studies)
        result.table.export(result.portfolio, root / "deployment")
        result.table.audit(root / "deployment")
        result.members(root, complete=False)
        publish_new(root / MANIFEST, result.encode())
        return result

    def verify(self, directory: str | Path, *, expected_sha256: str | None = None,
               timeout_s: int = 120) -> CampaignResult:
        root = Path(directory).absolute()
        require(root.resolve(strict=True) == root and root.is_dir(), "invalid campaign directory")
        data = read_file(root / MANIFEST, limit=MAX_MANIFEST)
        require(expected_sha256 is None or sha256(data) == expected_sha256,
                "campaign result differs from supplied digest")
        plan = self.plan()
        prepared = plan.prepare()
        studies = []
        for position, preflight in enumerate(prepared):
            location = root / _location(position)
            require(location.resolve(strict=True) == location, "invalid workload directory")
            receipt = read_file(location / STUDY_MANIFEST, limit=MAX_MANIFEST)
            studies.append(_verify(preflight, location, receipt, timeout_s))
        result = CampaignResult.combine(plan, tuple(studies))
        result.members(root, complete=True)
        require(result.encode() == data, "campaign differs from verified workloads")
        result.table.audit(root / "deployment")
        return result


@dataclass(frozen=True, slots=True)
class CampaignPlan:
    campaign: Campaign
    selections: tuple[Selection, ...]
    totals: tuple[tuple[str, int], ...]

    def prepare(self) -> tuple[Preflight, ...]:
        pairs = zip(self.campaign.jobs, self.selections, strict=True)
        return tuple(_prepare(job.corpus, selection) for job, selection in pairs)

    def describe(self):
        return {
            "campaign_sha256": self.campaign.digest(),
            "campaign": self.campaign.describe(),
            "reserved": dict(self.totals),
            "admission": [
                {
                    "selection_sha256": selection.digest(), "selected": selection.selected,
                    "reservation": asdict(selection.reservation),
                }
                for selection in self.selections
            ],
        }


@dataclass(frozen=True, slots=True)
class CampaignResult:
    plan: CampaignPlan
    studies: tuple[Study, ...]
    portfolio: Portfolio
    table: DispatchTable

    @classmethod
    def combine(cls, plan: CampaignPlan, studies: tuple[Study, ...]) -> CampaignResult:
        """Deploy existing verified studies using fresh frequencies and hard limits."""
        require(type(plan) is CampaignPlan and type(studies) is tuple
                and len(studies) == len(plan.campaign.jobs) and all(type(s) is Study for s in studies),
                "expected one study per workload")
        workloads = []
        for job, selection, study in zip(plan.campaign.jobs, plan.selections, studies, strict=True):
            require(selection.digest() == study.selection.digest() and job.corpus.digest() == study.corpus_sha256,
                    f"workload {job.name} differs from its measurement")
            workloads.append(Workload(study, job.weight, job.envelope))
        portfolio = Portfolio.solve(workloads, plan.campaign.storage, objective=plan.campaign.objective)
        return cls(plan, studies, portfolio, DispatchTable.build(portfolio))

    def members(self, root: Path, *, complete: bool):
        names = {"deployment", *(_location(i) for i in range(len(self.studies)))}
        if complete:
            names.add(MANIFEST)
        _members(root, names)

    def describe(self) -> dict:
        return {
            "format": FORMAT,
            "plan": self.plan.describe(),
            "study_digests": [study.digest() for study in self.studies],
            "observed_invocations": sum(len(study.board.observations) for study in self.studies),
            "portfolio": self.portfolio.describe(),
            "dispatch_sha256": self.table.digest(),
        }

    def encode(self) -> bytes:
        data = encode_json(self.describe())
        require(len(data) <= MAX_MANIFEST, "campaign manifest exceeds native evidence limit")
        return data

    def digest(self) -> str:
        return sha256(self.encode())
