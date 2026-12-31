# SPDX-License-Identifier: Apache-2.0
"""Supervised SimX launches. Build the host code locally, reuse only in an open session."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import threading
from typing import Mapping

from ..bundle import publish_new, read_file
from ..ir import InvalidIR, Tensor
from ..ir.codec import encode_json
from .artifact import Module
from .build import Environment, Identity, Records, sha256, supporting_sources
from .metrics import Progress, decode_progress
from .process import Deadline, InvocationError
from .repository import create, publish
from .result import MAX_LOG, RUN_MANIFEST, Result, finalize, result_limits


MAX_RUNNER = 16 << 20


class DeviceError(ArithmeticError):
    """The kernel reported an arithmetic or indexing fault in its completion array."""

    def __init__(self, progress: Progress):
        self.progress = progress
        fault = progress.first_fault
        if fault is None:
            raise InvalidIR("no device error in completion records")
        super().__init__(f"stage {fault.stage} ({fault.name}), logical item {fault.item}: "
                         f"{fault.code.name} ({progress.failures} faulting threads)")


@dataclass(frozen=True, slots=True)
class _Runner:
    path: Path
    digest: str
    identity: Identity
    records: Records
    transcript: bytes

    @classmethod
    def build(cls, environment: Environment, directory: Path, deadline: Deadline) -> _Runner:
        identity = environment.identify()
        transcript = environment.make(directory, deadline, kernel=False, runner=True)
        path = directory / "runner"
        digest = sha256(read_file(path, limit=MAX_RUNNER))
        records = environment.records(directory)
        records.verify(deadline)
        identity.compare(environment.identify())
        return cls(path, digest, identity, records, transcript)

    def check(self, module: Module, environment: Environment):
        module.identity.compare(self.identity)
        if module.records != self.records:
            raise InvalidIR("compiled kernel and runner used different compiler records")
        for name, raw in supporting_sources().items():
            if module.files[name] != raw:
                raise InvalidIR(f"native build input {name} changed after compiling the module")
        if sha256(read_file(self.path, limit=MAX_RUNNER)) != self.digest:
            raise InvalidIR("runner changed since session creation")
        self.identity.compare(environment.identify())


def _diagnose(job: Path, destination: Path | None, module: Module, runner: _Runner,
              failure: InvocationError):
    """Preserve partial protocol diagnostics without accepting any returned output."""
    files = {"simx.log": failure.transcript}
    limits = result_limits(module.plan)
    for name in ("done.bin", "metrics.bin", "ramulator.stats.log"):
        path = job / name
        if path.exists():
            files[name] = read_file(path, limit=limits[name])
    progress = None
    if len(files.get("done.bin", b"")) == limits["done.bin"]:
        try:
            progress = decode_progress(module.plan, files["done.bin"])
        except InvalidIR:
            pass
    if destination is not None:
        details = {
            "format": "aigpu.simx-rv64.failure.v1",
            "module_sha256": module.digest(),
            "runner_sha256": runner.digest,
            "reason": failure.reason,
            "progress": progress.describe() if progress else None,
        }
        if progress and progress.first_fault:
            item = progress.first_fault.cooperative_item(module.plan)
            if item is not None:
                details["first_fault_item"] = item.describe()
        for name, payload in files.items():
            publish_new(destination / name, payload)
        publish_new(destination / "failure.json", encode_json(details))
    if progress is not None and progress.failures:
        raise DeviceError(progress) from failure


def _execute(module: Module, supplied: Mapping[str, Tensor], destination: Path | None,
             runner: _Runner, environment: Environment, deadline: Deadline, job: Path) -> Result:
    limits = result_limits(module.plan)
    initial = bytes(module.plan.scheduled.plan.pack(supplied))
    launch = module.plan.descriptor()
    files = {
        "initial.bin": initial,
        "launch.bin": launch,
        "runner-build.log": runner.transcript,
    }
    loader = module.image.loader_bytes(module.vxbin)
    (job / "device.vxbin").write_bytes(loader)
    (job / "initial.bin").write_bytes(initial)
    (job / "launch.bin").write_bytes(launch)
    runner.check(module, environment)
    root = create(destination) if destination is not None else None
    try:
        files["simx.log"] = environment.launch(job, runner.path, deadline)
    except InvocationError as exc:
        _diagnose(job, root, module, runner, exc)
        raise
    for name in ("done.bin", "metrics.bin", "returned.bin"):
        files[name] = read_file(job / name, limit=limits[name], exact=True)
    stats = job / "ramulator.stats.log"
    files[stats.name] = read_file(stats, limit=MAX_LOG) if stats.exists() else b""
    for name, data in (("device.vxbin", loader), ("initial.bin", initial),
                       ("launch.bin", launch)):
        if read_file(job / name, limit=len(data), exact=True) != data:
            raise InvalidIR(f"{name}: changed during simulation")
    runner.check(module, environment)
    result = finalize(module, supplied, files, runner.digest)
    if root is not None:
        publish(root, files, RUN_MANIFEST, result.manifest)
    return result


class Session:
    """Reusable host build. Each run owns a new driver process, queue, module and device arena."""

    def __init__(self, environment: Environment, *, build_timeout_s: int = 120):
        if type(environment) is not Environment:
            raise InvalidIR("select a configured RV64 build environment")
        self._environment = environment
        self._timeout = build_timeout_s
        self._lock = threading.RLock()
        self._directory = None
        self._runner = None

    def __enter__(self) -> Session:
        with self._lock:
            if self._runner is not None:
                raise RuntimeError("SimX session is already open")
            deadline = Deadline.after(self._timeout)
            directory = self._environment.new_job("aigpu-runner-")
            try:
                runner = _Runner.build(self._environment, Path(directory.name), deadline)
            except BaseException:
                directory.cleanup()
                raise
            self._directory = directory
            self._runner = runner
            return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        with self._lock:
            directory = self._directory
            self._directory = None
            self._runner = None
            if directory is not None:
                directory.cleanup()

    def run(self, module: Module, inputs: Mapping[str, Tensor], destination: str | Path | None = None,
            *, timeout_s: int = 120) -> Result:
        if type(module) is not Module:
            raise InvalidIR("expected a checked RV64 module")
        supplied = dict(inputs)
        deadline = Deadline.after(timeout_s)
        target = None if destination is None else Path(destination)
        with self._lock:
            if self._runner is None:
                raise RuntimeError("use Session in a with block")
            with self._environment.new_job("aigpu-simx-") as directory:
                return _execute(module, supplied, target, self._runner, self._environment,
                                deadline, Path(directory))
