#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run local typed DXA completion dispatch with direct and real-engine inputs.

One focused model uses the unchanged opt-in DXA engine and completion receiver
against modeled memory acknowledgments. The second path injects typed records.
No stock barrier, default integration, device, synthesis, or formal claim.
"""
import argparse
import json
import os
from pathlib import Path
import re
import resource
import shlex
import subprocess
import sys
import time

sys.dont_write_bytecode = True
from run_dxa_v2_completion_receiver import (
    ABORT, CAP, FLOOR, POLL_SECONDS, ROOT, START,
    digest, disk_sample, executable, group_signal, stop_group,
)


DXA = Path("hw/rtl/dxa/v2")
DV = Path("hw/dv/hbm_de")
TARGET = "dxa_v2_cta_completion_dispatch"
TOP = f"tb_{TARGET}"
RTL = (
    *(DXA / f"VX_dxa_v2_{name}.sv" for name in (
        "tensor_map", "de_feed", "engine", "completion_receiver", "cta_completion_dispatch",
    )),
    DV / f"{TOP}.sv",
)
BENCH = DV / f"{TOP}.cpp"
INPUTS = (*RTL, BENCH, DV / Path(__file__).name, DV / "run_dxa_v2_completion_receiver.py")
MAX_SECONDS, SIM_SECONDS, MAX_CYCLES = 150, 60, 12000
COUNTS = {
    "engine_jobs": 4,
    "engine_arms": 3,
    "gmem_reads": 6,
    "lmem_requests": 10,
    "lmem_commits": 9,
    "receiver_retires": 4,
    "receiver_holds": 32,
    "cta0_events": 3,
    "cta1_events": 0,
    "cta2_events": 3,
    "cta2_first": 2,
    "cta0_first": 1,
    "cta_holds": 24,
    "engine_aggregates": 4,
    "engine_agg_holds": 32,
    "injected_jobs": 9,
    "injected_success": 2,
    "injected_preflight": 1,
    "injected_transfer": 1,
    "injected_protocol": 5,
    "injected_cta0": 5,
    "injected_cta1": 1,
    "injected_cta2": 5,
    "injected_agg_holds": 72,
    "stale_inputs": 5,
    "busy_launches": 1,
}
FIELDS = ("checks", "cycles", *COUNTS)
WITNESS = f"PASS {TARGET}"
RESULT = re.compile(re.escape(WITNESS) + "".join(f" {field}=(0|[1-9][0-9]*)" for field in FIELDS) + r"\n")
DIAGNOSTIC = re.compile(r"%(?:warning|error|fatal)\b|\b(?:warning|error|fatal(?: error)?)\s*:", re.IGNORECASE)


class GateError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def counters(transcript):
    match = RESULT.fullmatch(transcript)
    if match is None:
        raise GateError("invalid_result_record", "expected one complete, uncontradicted dispatcher scoreboard record")
    values = dict(zip(FIELDS, map(int, match.groups())))
    if any(values[field] != expected for field, expected in COUNTS.items()):
        raise GateError("missing_exact_witness", "typed fanout, aggregate, commit, diagnostic, or hold accounting changed")
    held = max(values[field] for field in ("receiver_holds", "cta_holds", "engine_agg_holds", "injected_agg_holds"))
    if not (values["checks"] > 0 and held <= values["cycles"] <= MAX_CYCLES):
        raise GateError("result_out_of_bounds", "scoreboard recorded no checks or an invalid cycle count")
    return values


def parser_controls():
    positive = WITNESS + "".join(f" {key}={value}" for key, value in (
        ("checks", 5000), ("cycles", 2000), *COUNTS.items(),
    )) + "\n"
    counters(positive)
    negatives = (
        "", positive + positive, positive + "FAIL other\n", positive + "CHECKS_FAILED=1\n",
        positive + "SVA_FAILURES=1\n", positive + "Assertion failed\n", positive.rstrip("\n"),
        positive.replace(TARGET, TARGET + "_other"),
        positive.replace(" cycles=2000", f" cycles={MAX_CYCLES + 1}"),
        positive.replace(" cycles=2000", f" cycles={COUNTS['injected_agg_holds'] - 1}"),
        positive.replace(" checks=5000", " checks=0"),
        *(positive.replace(f" {key}={value}", f" {key}={value + 1}", 1)
          for key, value in COUNTS.items()),
    )
    for record in negatives:
        try:
            counters(record)
        except GateError:
            continue
        raise GateError("parser_control_failed", "scoreboard parser accepted a negative control")
    return len(negatives)

def fingerprint(paths):
    return {label: digest(path) for label, path in paths.items()}


def verify(args, out, receipt, state):
    storage = receipt["storage"]

    def sample(starting=False):
        free, used = disk_sample(out)
        if starting:
            storage["initial_available_bytes"] = free
        storage["minimum_sampled_available_bytes"] = min(storage.get("minimum_sampled_available_bytes", free), free)
        storage["peak_sampled_artifact_bytes"] = max(storage.get("peak_sampled_artifact_bytes", used), used)
        storage["last_sampled_available_bytes"] = free
        if free < (START if starting else ABORT) or used > CAP:
            raise GateError("storage_envelope_exceeded", f"{free} bytes available, {used} allocated")

    sample(starting=True)
    temp = out / "tmp"
    temp.mkdir()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", LC_ALL="C", TMPDIR=str(temp), CCACHE_DISABLE="1")
    for key in ("VERILATOR_BIN", "VERILATOR_ROOT", "MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES",
                "OBJCACHE", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH"):
        env.pop(key, None)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    def step(label, argv, *, cwd=out, limit=MAX_SECONDS):
        state["phase"] = label
        sample()
        log = out / f"{label}.log"
        started = time.monotonic()
        child = None
        try:
            with log.open("wb") as stream:
                child = subprocess.Popen([str(arg) for arg in argv], cwd=cwd, env=env, stdout=stream,
                                         stderr=subprocess.STDOUT, start_new_session=True)
                try:
                    while child.poll() is None:
                        sample()
                        remaining = limit - (time.monotonic() - started)
                        if remaining <= 0:
                            raise GateError("tool_timeout", f"exceeded the {limit}s deadline")
                        try:
                            child.wait(timeout=min(remaining, POLL_SECONDS))
                        except subprocess.TimeoutExpired:
                            pass
                    if group_signal(child.pid, 0):
                        raise GateError("live_process_group", "tool children outlived their leader")
                finally:
                    if child.poll() is None or group_signal(child.pid, 0):
                        stop_group(child)
            sample()
            if time.monotonic() - started > limit:
                raise GateError("tool_timeout", f"exceeded the {limit}s deadline")
            if child.returncode:
                raise GateError("unexpected_exit", f"exit status {child.returncode}; see {log.name}")
        finally:
            if log.is_file():
                receipt["steps"][label] = {
                    "exit_code": child.returncode if child is not None else None, "log_sha256": digest(log),
                    "seconds": round(time.monotonic() - started, 3), "limit_seconds": limit,
                }
        transcript = log.read_bytes().decode("utf-8", errors="strict")
        if DIAGNOSTIC.search(transcript):
            raise GateError("tool_diagnostic", "unexpected tool diagnostic")
        return transcript

    state["phase"] = "inputs"
    source_paths = {path.as_posix(): ROOT / path for path in INPUTS}
    if any(path.resolve(strict=True) != path for path in source_paths.values()):
        raise GateError("unsealed_source_path", "verification inputs must be direct checkout paths")
    verilator, make, cxx = map(executable, (args.verilator, args.make, "c++"))
    tool_paths = {"verilator_launcher": verilator, "make": make, "cxx": cxx}
    sources, tools = fingerprint(source_paths), fingerprint(tool_paths)
    receipt.update(source_sha256=sources, tool_launcher_sha256=tools, rejected_parser_controls=parser_controls())

    version = step("verilator.version", [verilator, "--version"], limit=10)
    if re.match(r"^Verilator 5\.050(?=\s|$)", version) is None:
        raise GateError("wrong_tool_version", "requires the project-pinned Verilator 5.050")
    receipt["verilator_version"] = "5.050"
    common = [verilator, "--top-module", TOP, "-Wall", "--assert", "-DASSERTIONS"]
    rtl = [ROOT / path for path in RTL]
    step("lint", [*common, "--lint-only", "--Mdir", out / "lint.obj", *rtl])
    obj = out / "dispatch.obj"
    step("translate", [*common, "--cc", "--exe", "--output-split", "0", "--Mdir", obj,
                       "-CFLAGS", "-std=c++20", *rtl, ROOT / BENCH])
    state["phase"] = "elaboration_inputs"
    classes = obj / f"V{TOP}_classes.mk"
    if re.search(r"^VM_PARALLEL_BUILDS = 0$", classes.read_text(encoding="utf-8"), re.MULTILINE) is None:
        raise GateError("unexpected_parallel_build", "generated build did not disable split/PCH compilation")
    manifest = obj / f"V{TOP}__verFiles.dat"
    loaded = {(out / shlex.split(row)[-1]).resolve(strict=True)
              for row in manifest.read_text(encoding="utf-8").splitlines() if row.startswith("S ")}
    checked = {path for path in loaded if path.is_relative_to(ROOT)}
    expected = set(rtl)
    if not expected.issubset(checked) or checked - set(source_paths.values()) - {path.resolve() for path in tool_paths.values()}:
        raise GateError("unexpected_elaboration_inputs", "required RTL omitted or unsealed checkout input loaded")
    loaded_seals = {path: digest(path) for path in loaded}
    manifest_sha, class_sha = digest(manifest), digest(classes)
    receipt.update(
        verilator_checkout_inputs=sorted(path.relative_to(ROOT).as_posix() for path in checked
                                         if path in source_paths.values()),
        verilator_external_inputs=[{"label": label, "sha256": sha}
                                    for label, sha in sorted((path.name, loaded_seals[path]) for path in loaded - checked)],
        verilator_manifest_sha256=manifest_sha, classes_sha256=class_sha,
    )

    command = shlex.quote(str(cxx))
    step("compile", [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                     f"CXX={command}", f"LINK={command}"], cwd=obj)
    if any(path.suffix in (".gch", ".pch") for path in out.rglob("*")):
        raise GateError("unexpected_pch", "compiled PCH artifact is not permitted")
    binary = obj / f"V{TOP}"
    binary_sha = digest(binary)
    verified = counters(step("simulate", [binary], limit=SIM_SECONDS))
    state["phase"] = "postflight"
    sample()
    if (fingerprint(source_paths) != sources or fingerprint(tool_paths) != tools
            or {path: digest(path) for path in loaded} != loaded_seals
            or manifest_sha != digest(manifest) or class_sha != digest(classes) or binary_sha != digest(binary)):
        raise GateError("verification_inputs_changed", "sealed source, model, manifest or tool changed during verification")
    receipt.update(counts=verified, binary_sha256=binary_sha, assertions_enabled=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="Fresh or empty evidence directory outside the checkout")
    parser.add_argument("--verilator", required=True, help="Project-pinned Verilator 5.050")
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
        "scope": "opt-in local typed CTA dispatch; injected records and real DXA engine / receiver "
                 "against modeled memory commits; no default, stock barrier, device or formal claim",
        "assertion_flags": ["--assert", "-DASSERTIONS"],
        "storage": {
            "free_floor_bytes": FLOOR, "required_initial_free_bytes": START, "sampled_abort_bytes": ABORT,
            "artifact_cap_bytes": CAP, "sample_interval_seconds": POLL_SECONDS,
        },
        "steps": {},
    }
    state = {"phase": "preflight"}
    try:
        verify(args, out, receipt, state)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure={
            "phase": state["phase"], "code": error.code if isinstance(error, GateError) else "io_or_tool_setup_failure",
        })
        print(f"{state['phase']}: {error}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"DXA CTA completion dispatch {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
