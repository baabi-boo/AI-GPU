# SPDX-License-Identifier: Apache-2.0
"""Collect serial PMU replays from an already built native SimX regression."""

from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import file_digest
import os
from pathlib import Path
import re
import selectors
import shlex
import subprocess
import time

from sw.common.dxa_process import has_children, supervised

from .pmu import Source, capture
from .pmu_decode import CLASSES, Configuration
from .profile import Capture
from .records import (ProfileError, check, digest, json_bytes, publish, read_bytes, regular,
                      same, string, uint)
from .roofline import Work

LOG_LIMIT = 64 << 20
MANIFEST_FORMAT = "aigpu-prof-collection-v1"


def _fingerprint(path: Path) -> str:
    with regular(path, 1 << 30) as stream:
        return file_digest(stream, "sha256").hexdigest()


def _defines(command: str) -> dict[str, str]:
    result = {}
    try:
        tokens = iter(shlex.split(command))
    except ValueError as error:
        raise ProfileError(f"bad compiler option list: {error}") from error
    for token in tokens:
        if not token.startswith(("-D", "-U")):
            continue
        name, _, value = (token[2:] or next(tokens, "")).partition("=")
        if not name.startswith("VX_CFG_") and name not in ("VX_PROFILE", "PERF_ENABLE", "WGMMA_RS"):
            continue
        check(not token.startswith("-U"), f"unsupported undefined feature {name}")
        if name in result:
            same(value, result[name], name)
        result[name] = value
    return result


def matching_stamps(runtime: bytes, application: bytes) -> Configuration:
    cfg = Configuration.parse(runtime)
    lines = application.decode("utf-8").splitlines()
    check(len(lines) == 3, "expected kernel, host and linker lines in regression config.stamp")
    backend = _defines(runtime.decode("utf-8"))
    sides = []
    for label, line in zip(("kernel", "host"), lines[:2], strict=True):
        fields = _defines(line)
        for key, value in backend.items():
            same(fields.get(key), value, f"{label} {key}")
        sides.append(fields)
    same(sides[0], sides[1], "kernel and host feature definitions")
    check("-lvortex" in lines[2].split(), "missing native runtime link flag")
    return cfg


@dataclass(frozen=True)
class Build:
    root: Path
    app: str

    @property
    def runtime(self) -> Path:
        return self.root / "sw" / "runtime"

    @property
    def directory(self) -> Path:
        return self.root / "tests" / "regression" / self.app

    @property
    def roles(self) -> dict[str, Path]:
        return {
            "application": self.directory / self.app,
            "kernel": self.directory / "kernel.vxbin",
            "program_options": self.directory / "config.stamp",
            "runtime_options": self.runtime / "simx_config.stamp",
            "stub": self.runtime / "libvortex.so",
            "driver": self.runtime / "libvortex-simx.so",
            "simulator": self.runtime / "libsimx.so",
        }

    def validate(self) -> dict[str, str]:
        check(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,126}", self.app),
              "app must name a single native regression")
        check(self.root.resolve(strict=True) == self.root, "expected a resolved build root")
        fingerprints = {}
        for name, path in self.roles.items():
            check(path.resolve(strict=True) == path, f"expected an exact build path for {name}")
            fingerprints[name] = _fingerprint(path)
            if name in ("application", "driver", "simulator", "stub"):
                with regular(path, 1 << 30) as stream:
                    check(stream.read(4) == b"\x7fELF", f"{name} is not an ELF")
        check(os.access(self.roles["application"], os.X_OK), "host app must be executable")
        return fingerprints


@dataclass(frozen=True)
class Request:
    build: Build
    directory: Path
    modes: tuple[int, ...]
    arguments: tuple[str, ...]
    timeout: int = 120
    work: Work = Work()
    detail: bool = True
    data: tuple[Path, ...] = ()

    def validate(self) -> None:
        uint(self.timeout, "per-run timeout", positive=True, maximum=3600)
        check(1 <= len(self.modes) <= len(CLASSES), "invalid class count")
        check(all(type(c) is int and c in CLASSES for c in self.modes), "unsupported counter class")
        check(len(set(self.modes)) == len(self.modes), "duplicate counter class")
        check(len(self.arguments) <= 128, "too many program arguments")
        for arg in self.arguments:
            string(arg, "program argument", limit=2048)
        check(len(self.data) <= 64, "too many input files")
        names = {"kernel.vxbin", "ramulator.stats.log"}
        for path in self.data:
            string(path.name, "input name")
            check(path.name not in names, f"duplicate or reserved input name {path.name}")
            names.add(path.name)
        check(len(self.label) <= 2048, "workload label too long")
        check(not self.directory.exists(), "collection directory already exists")
        check(type(self.detail) is bool, "invalid detail policy")
        if self.work.block_bytes is not None:
            check(7 in self.modes, "traffic accounting requires the memory class")

    @property
    def label(self) -> str:
        return shlex.join((self.build.app, *self.arguments))


def _run(argv: tuple[str, ...], env: dict, cwd: Path, log: Path, timeout: int) -> int:
    """Bound both total elapsed time and bytes even for a noisy stalled workload."""
    start = time.monotonic_ns()
    end = start + timeout * 10**9
    size = 0
    with log.open("xb") as stream, selectors.DefaultSelector() as ready:
        with supervised(argv, cwd=cwd, env=env, stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT) as (child, signals):
            ready.register(child.stdout, selectors.EVENT_READ)
            while ready.get_map() or child.poll() is None:
                left = (end - time.monotonic_ns()) / 10**9
                check(left > 0, f"application timed out after {timeout} seconds")
                check(not signals, "collection interrupted")
                period = min(left, 0.1)
                if not ready.get_map():
                    try:
                        child.wait(timeout=period)
                    except subprocess.TimeoutExpired:
                        pass
                    continue
                for key, _ in ready.select(period):
                    data = os.read(key.fd, 65536)
                    if data:
                        size += len(data)
                        check(size <= LOG_LIMIT, "application log limit exceeded")
                        stream.write(data)
                    else:
                        ready.unregister(key.fileobj)
            check(child.returncode == 0, f"application exited with {child.returncode}")
            check(not has_children(), "application left helper processes")
        check(not signals, "collection interrupted")
    elapsed = time.monotonic_ns() - start
    check(elapsed <= timeout * 10**9, "application exceeded elapsed budget")
    return elapsed


def _environment(build: Build, mode: int, timeout: int) -> dict:
    # Start with the caller's non-Vortex environment, then pin the driver
    # and library search path to the selected build for every repetition.
    result = {k: v for k, v in os.environ.items()
              if not k.startswith("VORTEX_") and k not in ("LD_LIBRARY_PATH", "LD_PRELOAD")}
    result.update(VORTEX_DRIVER="simx", VORTEX_PROFILING=str(mode),
                  LD_LIBRARY_PATH=str(build.runtime),
                  VORTEX_CP_POLL_TIMEOUT_S=str(max(1, timeout // 2)))
    return result


def _inputs(request: Request) -> dict[str, bytes]:
    staged = {"kernel.vxbin": read_bytes(request.build.roles["kernel"], 128 << 20)}
    remaining = 256 << 20
    for path in request.data:
        data = read_bytes(path, min(128 << 20, remaining))
        staged[path.name] = data
        remaining -= len(data)
    return staged


def _run_class(request: Request, mode: int, staged: dict[str, bytes], runtime: Path) -> tuple[Source, dict]:
    folder = request.directory / f"class-{mode}"
    folder.mkdir(mode=0o700)
    local = folder / "work"
    local.mkdir(mode=0o700)
    for name, contents in staged.items():
        publish(local / name, contents)
    log = folder / "runtime.log"
    argv = (str(request.build.roles["application"]), *request.arguments)
    env = _environment(request.build, mode, request.timeout)
    elapsed = _run(argv, env, local, log, request.timeout)
    for name, contents in staged.items():
        same(_fingerprint(local / name), digest(contents), f"staged file {name}")
    source = Source(mode, log, runtime)
    report, log_hash = source.read()
    result = dict(counter_class=mode, elapsed_ns=elapsed, log_sha256=log_hash,
                  transcript_sha256=report.sample.sha256, outcome="returned", totals=report.totals)
    return source, result


def attach(profile: Capture, build: dict, inputs: dict) -> Capture:
    attributes = dict(profile.attributes)
    data = {key: value for key, value in inputs.items() if key != "kernel.vxbin"}
    attributes.update(application_sha256=build["application"], kernel_sha256=build["kernel"],
                      build_sha256=digest(json_bytes(build)), data_sha256=digest(json_bytes(data)))
    return replace(profile, attributes=attributes,
                   notes=profile.notes + ("Application, kernel and runtime hashes were checked across collection. "
                                          "Only explicitly staged data files are covered by the input inventory.",))


def collect(request: Request) -> Capture:
    request.validate()
    built = request.build.validate()
    root = request.directory
    roles = request.build.roles
    runtime = read_bytes(roles["runtime_options"], 1 << 20)
    app = read_bytes(roles["program_options"], 1 << 20)
    config = matching_stamps(runtime, app)
    check(config.perf_enabled or request.modes == (0,), "extended counters require PERF_ENABLE")
    staged = _inputs(request)
    check(digest(staged["kernel.vxbin"]) == built["kernel"]
          and digest(runtime) == built["runtime_options"] and digest(app) == built["program_options"],
          "build changed before collection")
    inputs = {key: digest(value) for key, value in staged.items()}
    root.mkdir(mode=0o700)
    sources = []
    session = dict(format=MANIFEST_FORMAT, driver="simx", application=request.build.app,
                   arguments=list(request.arguments), build=built, inputs=inputs, runs=[],
                   detail=request.detail, work=request.work.assumptions(), timeout=request.timeout)
    try:
        stamp = root / "runtime.stamp"
        publish(stamp, runtime)
        publish(root / "program.stamp", app)
        for mode in request.modes:
            source, result = _run_class(request, mode, staged, stamp)
            sources.append(source)
            session["runs"].append(result)
            same(request.build.validate(), built, "build artifacts after execution")
        result = capture(sources, workload=request.label, driver="simx", work=request.work, detail=request.detail)
        result = attach(result, built, inputs)
        raw = json_bytes(result.as_record())
        publish(root / "profile.json", raw)
        session.update(profile_sha256=digest(raw))
        publish(root / "collection.json", json_bytes(session, pretty=True))
        return result
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        session.update(failure=str(error)[:2048])
        publish(root / "failure.json", json_bytes(session, pretty=True))
        raise ProfileError(f"collection failed in {root}: {error}") from error
