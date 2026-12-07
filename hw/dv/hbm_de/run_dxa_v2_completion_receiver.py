#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run the opt-in DXA completion receiver leaf and modeled engine scoreboards.

The real DXA v2 engine drives a second receiver instance against modeled byte
memory handshakes. No stock barrier/ISA, PHY/device, formal, or synthesis claim.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shlex
import shutil
import signal
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[3]
DV = Path("hw/dv/hbm_de")
DXA = Path("hw/rtl/dxa/v2")
TOP = "tb_dxa_v2_completion_receiver"
TARGET = "dxa_v2_completion_receiver"
RTL = (
    *(DXA / f"VX_dxa_v2_{name}.sv" for name in ("tensor_map", "de_feed", "engine", "completion_receiver")),
    DV / f"{TOP}.sv",
)
BENCH = DV / f"{TOP}.cpp"
INPUTS = (*RTL, BENCH, DV / Path(__file__).name)
FLOOR = 10 << 30
START = FLOOR + (256 << 20)
ABORT = FLOOR + (128 << 20)
CAP = 128 << 20
POLL_SECONDS = 0.2
STEP_SECONDS = 150
SIM_SECONDS = 60
MAX_CYCLES = 12000

# Exact workload counts from the directed scoreboards; holds follow actual
# handshake cycles, not inferred ready/valid offers. Checks/cycles may vary.
COUNTS = {
    "engine_jobs": 4,
    "engine_arms": 3,
    "gmem_reads": 6,
    "lmem_requests": 10,
    "lmem_commits": 9,
    "engine_done": 4,
    "engine_retires": 4,
    "engine_done_held": 32,
    "engine_retire_held": 32,
    "injected_jobs": 16,
    "injected_success": 2,
    "injected_preflight": 1,
    "injected_transfer": 2,
    "injected_protocol": 11,
    "stale_drains": 6,
    "injected_retire_held": 128,
}
FIELDS = ("checks", "cycles", *COUNTS)
WITNESS = f"PASS {TARGET}"
RESULT = re.compile(re.escape(WITNESS) + "".join(f" {name}=(0|[1-9][0-9]*)" for name in FIELDS) + r"\n")
DIAGNOSTIC = re.compile(r"%(?:warning|error|fatal)\b|\b(?:warning|error|fatal(?: error)?)\s*:", re.IGNORECASE)


def counts(transcript):
    match = RESULT.fullmatch(transcript)
    if not match:
        raise RuntimeError("expected exactly one complete uncontradicted completion receiver record")
    row = dict(zip(FIELDS, map(int, match.groups())))
    if any(row[key] != expected for key, expected in COUNTS.items()):
        raise RuntimeError("completion receiver missed an exact terminal, commit, error, or hold witness")
    if not (0 < row["cycles"] <= MAX_CYCLES and row["checks"] >= 1):
        raise RuntimeError("completion receiver counters are outside the verification bounds")
    return row


def parser_controls():
    good = WITNESS + "".join(f" {key}={value}" for key, value in (("checks", 5000), ("cycles", 2000), *COUNTS.items())) + "\n"
    counts(good)
    bad = (
        "",
        good + good,
        good + "FAIL another target\n",
        good + "CHECKS_FAILED=1\n",
        good + "SVA_FAILURES=1\n",
        good + "Assertion failed\n",
        good.replace(TARGET, TARGET + "_other"),
        good.replace("engine_retires=4", "engine_retires=3"),
        good.replace("engine_retire_held=32", "engine_retire_held=31"),
        good.replace("lmem_commits=9", "lmem_commits=10"),
        good.replace("injected_protocol=11", "injected_protocol=10"),
        good.replace("stale_drains=6", "stale_drains=0"),
        good.replace("cycles=2000", f"cycles={MAX_CYCLES + 1}"),
        good.replace("checks=5000", "checks=0"),
        good.rstrip("\n"),
    )
    for invalid in bad:
        try:
            counts(invalid)
        except RuntimeError:
            continue
        raise RuntimeError("completion receiver parser accepted a negative control")
    return len(bad)


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def fingerprint(paths):
    return {str(path): digest(path) for path in sorted(paths)}


def executable(name):
    path = shutil.which(name)
    if not path:
        raise RuntimeError(f"tool not found or not executable: {name}")
    return Path(path).absolute()


def disk_sample(out):
    info = os.statvfs(out)
    used = 0
    for path in out.rglob("*"):
        try:
            used += path.lstat().st_blocks * 512
        except FileNotFoundError:
            pass  # The compiler can unlink its transient entries.
    return info.f_bavail * info.f_frsize, used


def group_signal(pid, sig):
    try:
        os.killpg(pid, sig)
    except ProcessLookupError:
        return False
    return True


def stop_group(process):
    if group_signal(process.pid, signal.SIGTERM):
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            process.poll()
            if not group_signal(process.pid, 0):
                break
            time.sleep(0.02)
        else:
            group_signal(process.pid, signal.SIGKILL)
    process.wait(timeout=2)


def verify(args, out, receipt):
    resources = receipt["storage"]

    def sample(label, needed=ABORT):
        free, used = disk_sample(out)
        if label == "preflight":
            resources["initial_available_bytes"] = free
        resources["minimum_sampled_available_bytes"] = min(resources.get("minimum_sampled_available_bytes", free), free)
        resources["peak_sampled_artifact_bytes"] = max(resources.get("peak_sampled_artifact_bytes", used), used)
        resources["last_sampled_available_bytes"] = free
        if free < needed or used > CAP:
            raise RuntimeError(f"{label}: sampled storage envelope exceeded ({free} free, {used} allocated)")

    sample("preflight", START)
    temp = out / "tmp"
    temp.mkdir()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", LC_ALL="C", TMPDIR=str(temp), CCACHE_DISABLE="1")
    for key in ("VERILATOR_BIN", "VERILATOR_ROOT", "MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES",
                "OBJCACHE", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH"):
        env.pop(key, None)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    def run(label, argv, *, cwd=out, deadline=STEP_SECONDS):
        argv = [str(arg) for arg in argv]
        sample(label)
        log = out / f"{label}.log"
        began = time.monotonic()
        process = None
        try:
            with log.open("wb") as output:
                process = subprocess.Popen(argv, cwd=cwd, env=env, stdout=output, stderr=subprocess.STDOUT,
                                           start_new_session=True)
                try:
                    while process.poll() is None:
                        sample(label)
                        remaining = deadline - (time.monotonic() - began)
                        if remaining <= 0:
                            raise RuntimeError(f"{label}: deadline of {deadline}s exceeded")
                        try:
                            process.wait(timeout=min(POLL_SECONDS, remaining))
                        except subprocess.TimeoutExpired:
                            pass
                    if group_signal(process.pid, 0):
                        raise RuntimeError(f"{label}: subprocess group outlived its leader")
                finally:
                    if process.poll() is None or group_signal(process.pid, 0):
                        stop_group(process)
            sample(label)
            if time.monotonic() - began > deadline:
                raise RuntimeError(f"{label}: deadline of {deadline}s exceeded")
            if process.returncode:
                raise RuntimeError(f"{label}: exit status {process.returncode}; see {log.name}")
        finally:
            if log.is_file():
                receipt["steps"][label] = {
                    "argv": argv, "cwd": str(cwd), "log_sha256": digest(log),
                    "exit_code": process.returncode if process else None,
                    "seconds": round(time.monotonic() - began, 3),
                }
        transcript = log.read_bytes().decode("utf-8", errors="strict")
        if DIAGNOSTIC.search(transcript):
            raise RuntimeError(f"{label}: unexpected tool diagnostic")
        return transcript

    verilator, make, cxx = map(executable, (args.verilator, args.make, "c++"))
    tools = {verilator, make, cxx}
    tool_seals = fingerprint(tools)
    sources = {ROOT / path for path in INPUTS}
    if any(path.resolve(strict=True) != path for path in sources):
        raise RuntimeError("verification source must be a direct in-tree path")
    seals = fingerprint(sources)
    receipt.update(
        source_sha256={str(Path(path).relative_to(ROOT)): sha for path, sha in seals.items()},
        tool_launcher_sha256=tool_seals,
        rejected_parser_controls=parser_controls(),
    )
    version = run("version", [verilator, "--version"], deadline=10).strip()
    receipt["verilator_version"] = version
    if re.match(r"Verilator 5\.050(?=\s|$)", version) is None:
        raise RuntimeError("requires the project-pinned Verilator 5.050")

    common = [verilator, "--top-module", TOP, "-Wall", "--assert", "-DASSERTIONS"]
    rtl = [ROOT / path for path in RTL]
    run("lint", [*common, "--lint-only", "--Mdir", out / "lint.obj", *rtl])
    obj = out / "receiver.obj"
    run("translate", [*common, "--cc", "--exe", "--output-split", "0", "--Mdir", obj,
                      "-CFLAGS", "-std=c++20", *rtl, ROOT / BENCH])
    classes = obj / f"V{TOP}_classes.mk"
    if re.search(r"^VM_PARALLEL_BUILDS = 0$", classes.read_text(encoding="utf-8"), re.MULTILINE) is None:
        raise RuntimeError("generated build did not disable split/PCH compilation")
    manifest = obj / f"V{TOP}__verFiles.dat"
    loaded = {(out / shlex.split(line)[-1]).resolve(strict=True)
              for line in manifest.read_text(encoding="utf-8").splitlines() if line.startswith("S ")}
    if not set(rtl).issubset(loaded) or any(path.is_relative_to(ROOT) and path not in sources | tools for path in loaded):
        raise RuntimeError("Verilator omitted an explicit RTL input or loaded an unsealed checkout source")
    manifest_seal, class_seal, loaded_seals = digest(manifest), digest(classes), fingerprint(loaded)
    receipt.update(verilator_input_sha256=loaded_seals, manifest_sha256=manifest_seal, classes_sha256=class_seal)

    command = shlex.quote(str(cxx))
    run("compile", [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                    f"CXX={command}", f"LINK={command}"], cwd=obj)
    if any(path.suffix == ".gch" for path in out.rglob("*")):
        raise RuntimeError("unexpected PCH artifact")
    binary = obj / f"V{TOP}"
    binary_seal = digest(binary)
    row = counts(run("simulate", [binary], deadline=SIM_SECONDS))
    if (seals != fingerprint(sources) or tool_seals != fingerprint(tools) or loaded_seals != fingerprint(loaded)
            or manifest_seal != digest(manifest) or class_seal != digest(classes) or binary_seal != digest(binary)):
        raise RuntimeError("a source, tool or model changed during verification")
    sample("postflight")
    receipt.update(counts=row, binary_sha256=binary_seal, assertions_enabled=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="New or empty evidence directory outside the checkout")
    parser.add_argument("--verilator", required=True, help="Project-pinned Verilator 5.050 executable")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        parser.error("--out-dir must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    receipt = {
        "schema_version": 1,
        "scope": "direct opt-in DXA completion receiver leaf and real engine / modeled byte memory",
        "assertion_flags": ["--assert", "-DASSERTIONS"],
        "steps": {},
        "storage": {
            "free_floor_bytes": FLOOR, "required_initial_free_bytes": START, "sampled_abort_bytes": ABORT,
            "artifact_cap_bytes": CAP, "sample_interval_seconds": POLL_SECONDS,
        },
    }
    try:
        verify(args, out, receipt)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure=str(error))
        print(error, file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    path = out / "summary.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"DXA completion receiver {receipt['outcome'].upper()}: {path}")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
