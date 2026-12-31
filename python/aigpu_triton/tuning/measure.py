# SPDX-License-Identifier: Apache-2.0
"""Measure a JIT search on SimX or reconstruct all decisions from saved readbacks."""

from __future__ import annotations

import os
from pathlib import Path

from aigpu_cc import rv64
from aigpu_cc.bundle import publish_new, read_file
from aigpu_cc.ir.codec import encode_json
from aigpu_cc.ir.types import integer
from aigpu_cc.passes import CapacityError
from aigpu_cc.rv64.build import sha256
from aigpu_cc.rv64.repository import MAX_MANIFEST, create, file_records

from ..archive import Archive
from ..contracts import Limits, flag, require
from ..kernel import from_source
from ..runtime import Executable, SimX
from .design import Design, Request
from .oracle import Preflight, prepare
from .samples import Corpus
from .scoreboard import Observation, Recorder
from .study import BASELINE, DECLARATION, MANIFEST, PREFLIGHT, Image, Study, variant_name


KERNEL = "kernel.jit"


def _members(directory: Path, names: set[str]):
    require(directory.resolve(strict=True) == directory and directory.is_dir(),
            "expected an unambiguous study directory")
    seen = set()
    with os.scandir(directory) as entries:
        for item in entries:
            require(item.name in names and not item.is_symlink(), f"unexpected study member {item.name!r}")
            seen.add(item.name)
    require(seen == names, f"study members missing under {directory}")


def _tree(study: Study, *, complete: bool):
    root = study.directory
    names = {DECLARATION, BASELINE, PREFLIGHT, *(variant_name(m.index) for m in study.modules)}
    if complete:
        names.add(MANIFEST)
    _members(root, names)
    for image in study.modules:
        runs = {s.trial.location for s in study.board.observations if s.trial.index == image.index}
        _members(root / variant_name(image.index), {KERNEL, "module", *runs})


def _preflight(prepared: Preflight) -> bytes:
    data = encode_json(prepared.describe())
    require(len(data) <= MAX_MANIFEST, "preflight record exceeds byte limit")
    return data


def _same(path: Path, expected: bytes):
    actual = read_file(path, limit=len(expected), exact=True)
    require(actual == expected, f"{path.name} differs from the checked search")


def reopen(directory: str | Path, *, limits: Limits = Limits()) -> Design:
    """Reconstruct the search from its own source, under caller-selected compile limits.

    This step reads two data files only. It does not check any measurement
    or approve a device launch. Provide the original inputs to verify().
    """
    root = Path(directory).absolute()
    require(root.resolve(strict=True) == root and root.is_dir(), "expected a study directory")
    baseline = Archive.read(root / BASELINE, limits=limits)
    source = baseline.variant.source
    kernel = from_source(source.code, aliases=source.aliases, first_line=source.first_line,
                         filename=source.filename, limits=limits)
    design = Design(kernel, Request.read(root / DECLARATION))
    require(Archive(design.baseline).digest() == baseline.digest(), "baseline changed during import")
    return design


class _Experiment:
    def __init__(self, prepared: Preflight, timeout_s: int):
        self.prepared = prepared
        self.design = prepared.corpus.design
        self.selection = prepared.selection
        self.timeout = integer(timeout_s, "timeout per invocation", 1, 86400)
        self.images = []
        self.executables = {}
        self.identity = None
        self.records = None
        self.retained = 0

    def _bind(self, index: int, executable: Executable):
        module = executable.module
        variant = executable.compilation
        forecast = self.selection.forecast(index)
        expected = self.design.space.configs[index].options(variant)
        require(expected == module.plan.options, "native compilation used other settings")
        require(module.plan.digest() == forecast.plan_sha256, "lowering changed during measurement")
        digest = Archive(variant).digest()
        require(digest == forecast.archive_sha256, "kernel changed during measurement")
        if self.identity is None:
            self.identity = module.identity
            self.records = module.records
        self.identity.compare(module.identity)
        require(module.records == self.records, "compiler records differ across variants")
        image = Image.record(index, digest, module)
        self.retained += image.module_bytes
        if self.retained > self.design.policy.budget.image_bytes:
            raise CapacityError("retained native artifacts exceed the tuning budget")
        self.executables[index] = executable
        self.images.append(image)

    def build(self, root: Path, device: SimX, require_cached: bool):
        for index in self.selection.selected:
            directory = create(root / variant_name(index))
            variant = self.design.compile(index)
            options = self.design.space.configs[index].options(variant)
            executable = device.compile(variant, options, require_cached=require_cached)
            self._bind(index, executable)
            Archive(variant).write(directory / KERNEL)
            executable.module.write(directory / "module")

    def read(self, root: Path):
        for index in self.selection.selected:
            directory = root / variant_name(index)
            require(directory.resolve(strict=True) == directory, "invalid variant directory")
            variant = self.design.compile(index)
            # Compare exact source archive bytes to the fresh specialization.
            _same(directory / KERNEL, Archive(variant).encode())
            module = rv64.Module.read(directory / "module", timeout_s=self.timeout)
            self._bind(index, Executable(variant, module, None, False))

    def _records_digest(self):
        return sha256(encode_json({
            "root": self.records.runtime_root,
            "stamps": file_records(self.records.files()),
        }))

    def record(self, root: Path, device: SimX | None) -> Study:
        log = Recorder(self.prepared)
        while (trial := log.next_trial) is not None:
            item = self.prepared.golden[trial.case]
            executable = self.executables[trial.index]
            path = root / variant_name(trial.index) / trial.location
            if device is None:
                result = rv64.read_run(executable.module, item.case.inputs, path)
            else:
                report = device.run(executable, item.case.inputs, destination=path, timeout_s=self.timeout)
                result = report.result
            checks = item.device(executable.compilation, trial.index, result)
            sample = Observation.collect(trial, result, checks)
            require(sample.image_module_sha256 == executable.module.digest(),
                    "run uses the wrong native module")
            log.add(sample)
        corpus = self.prepared.corpus
        return Study(
            directory=root,
            selection=self.selection,
            dispatch_key=corpus.key,
            corpus_sha256=corpus.digest(),
            preflight_sha256=self.prepared.digest(),
            identity_sha256=self.identity.digest(),
            records_sha256=self._records_digest(),
            modules=tuple(self.images),
            board=log.finish(),
        )


def measure(device: SimX, corpus: Corpus, destination: str | Path, *, require_cached: bool = False,
            timeout_s: int = 120) -> Study:
    """Measure with frozen input tensors and publish a completion record last.

    Failed device builds or runs leave partial evidence without a study
    manifest. No attempt is repeated and no failed candidate can win.
    """
    require(type(device) is SimX, "measuring a search requires a SimX device")
    flag(require_cached, "require_cached")
    require(not require_cached or device.cache is not None, "no native cache selected")
    return _measure(device, prepare(corpus), destination, require_cached, timeout_s)


def _measure(device: SimX, prepared: Preflight, destination: str | Path,
             require_cached: bool, timeout_s: int) -> Study:
    corpus = prepared.corpus
    experiment = _Experiment(prepared, timeout_s)
    preflight = _preflight(prepared)
    root = create(destination)
    corpus.design.request.write(root / DECLARATION)
    Archive(corpus.design.baseline).write(root / BASELINE)
    publish_new(root / PREFLIGHT, preflight)
    experiment.build(root, device, require_cached)
    study = experiment.record(root, device)
    _tree(study, complete=False)
    publish_new(root / MANIFEST, study.encode())
    return study


def verify(corpus: Corpus, directory: str | Path, *, expected_sha256: str | None = None,
           timeout_s: int = 120) -> Study:
    """Replay every run, cut point and decision. No saved native code is executed."""
    require(type(corpus) is Corpus, "expected a checked tuning corpus")
    root = Path(directory).absolute()
    require(root.resolve(strict=True) == root and root.is_dir(), "invalid study path")
    receipt = read_file(root / MANIFEST, limit=MAX_MANIFEST)
    if expected_sha256 is not None:
        require(sha256(receipt) == expected_sha256, "study differs from supplied digest")
    return _verify(prepare(corpus), root, receipt, timeout_s)


def _verify(prepared: Preflight, root: Path, receipt: bytes, timeout_s: int) -> Study:
    corpus = prepared.corpus
    require(root.resolve(strict=True) == root and root.is_dir(), "invalid study path")
    _same(root / DECLARATION, encode_json(corpus.design.request.describe()))
    _same(root / BASELINE, Archive(corpus.design.baseline).encode())
    _same(root / PREFLIGHT, _preflight(prepared))
    experiment = _Experiment(prepared, timeout_s)
    experiment.read(root)
    study = experiment.record(root, None)
    _tree(study, complete=True)
    require(study.encode() == receipt, "study differs from verified runs or measured ranking")
    return study
