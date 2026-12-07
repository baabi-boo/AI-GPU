#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the opt-in MXFP4 serial four-update recurrence and flags.

Uses the existing grouping, compact prefetch and FEDP paths with modeled
transactions. This is not a fused K32, stock kernel, scheduler, device,
or default datapath claim.
"""
import argparse
from collections import Counter
import hashlib
import importlib.util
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
ROOT = Path(__file__).resolve().parents[4]
HELPER = Path("hw/dv/hbm_de/run_dxa_v2_completion_receiver.py")
spec = importlib.util.spec_from_file_location("_aigpu_bounded_verilator", ROOT / HELPER)
if spec is None or spec.loader is None:
    raise RuntimeError("cannot load the checkout's bounded verification helpers")
bounded = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bounded)


RTL_DIR = Path("hw/rtl")
TCU = RTL_DIR / "tcu/v2"
DV = Path("hw/dv/tcu_v2/sim")
TARGET = "mxfp4_serial_accum"
TOP = "tb_mxfp4_serial_accum"
RTL = (
    TCU / "VX_tcu_v2_pkg.sv",
    *(TCU / "arith" / f"VX_tcu_v2_{name}.sv" for name in (
        "fp4_unpack", "fp6_e2m3_unpack", "fp6_e3m2_unpack", "mx_scale_decode", "mx_block_align",
        "fp4_mul_lane", "fp6_mul_lane", "mx_lane_select", "mx_fedp_align", "mx_csa_tree",
        "mx_lza_norm", "mx_fp32_round", "fp4_fp6_fedp_unit",
    )),
    TCU / "ctrl/VX_tcu_v2_tile_prefetch_ctrl.sv",
    TCU / "VX_tcu_v2_mxfp4_operand_groups.sv",
    TCU / "VX_tcu_v2_mxfp4_serial_accum.sv",
    DV / f"{TOP}.sv",
)
RTL_HEADERS = (RTL_DIR / "VX_platform.vh", RTL_DIR / "VX_scope.vh")
CPP = (DV / f"{TOP}.cpp", DV / "tcu_v2_golden_ref.cpp")
INPUTS = (*RTL, *RTL_HEADERS, *CPP, DV / "tcu_v2_golden_ref.h", DV / Path(__file__).name, HELPER)
MAX_SECONDS, SIM_SECONDS, MAX_CYCLES = 150, 60, 512
COUNTS = {
    "prefetch_pushes": 4,
    "prefetch_pops": 4,
    "tiles": 4,
    "group_issues": 16,
    "group_results": 16,
    "raw_lanes": 256,
    "c_dependencies": 16,
    "literal_vectors": 16,
    "golden_vectors": 16,
    "finite_tiles": 1,
    "tie_tiles": 1,
    "snan_tiles": 1,
    "ff_tiles": 1,
    "result_holds": 32,
    "queued_holds": 24,
    "input_holds": 8,
    "g3_no_refill": 3,
    "retire_no_refill": 3,
    "prefetch_highwater": 2,
}
FIELDS = ("checks", "cycles", *COUNTS)
WITNESS = f"PASS {TARGET}"
RESULT = re.compile(re.escape(WITNESS) + "".join(f" {field}=(0|[1-9][0-9]*)" for field in FIELDS) + r"\n")
DIAGNOSTIC = re.compile(r"%(?:warning|error|fatal)\b|\b(?:warning|error|fatal(?: error)?)\s*:", re.IGNORECASE)


# Only the exact old FEDP warnings in lint and translation are admissible.
# A source change invalidates the baseline even if the diagnostics look alike.
WARNING_SHA256 = "297f6388d7c1ac7d83f536b0367ffea5e29ed930b772ae06358ed44e96fc723e"
WARNING_PINS = {
    "VX_tcu_v2_fp4_fp6_fedp_unit.sv": (
        330, "fd46386aae004348ae64d325f0bc7e231753b06623971ed665803840106d7b64",
    ),
    "VX_tcu_v2_fp4_unpack.sv": (
        1, "23164634118493d60ad22af4646de361e316f2f6691a6b163fa2455287e939fc",
    ),
    "VX_tcu_v2_fp6_e2m3_unpack.sv": (
        1, "af1323ab19cd068482b59ce57289c9a379c9bb00c161584112e238b8e2af3f87",
    ),
    "VX_tcu_v2_fp6_e3m2_unpack.sv": (
        1, "8d4c13427c5c3b0ea78cc95b546777b7995f0410245b39d1ffe8212ab2eb8d4d",
    ),
    "VX_tcu_v2_fp4_mul_lane.sv": (
        3, "47e958e614524163ff247eb8a297be40c9d99757979d994bc4e9c00babd14176",
    ),
    "VX_tcu_v2_fp6_mul_lane.sv": (
        3, "101a58f188d78c6b799db952bbaaee686aa2052367ca97f8ac9ca1c860ebbc89",
    ),
    "VX_tcu_v2_mx_csa_tree.sv": (
        3, "223c93088a3e6a75f1ac2e1cb66deabeb8253048781f47b867a59aac938b1acd",
    ),
}
WARNING_COUNTS = {(TCU / "arith" / file).as_posix(): pair[0] for file, pair in WARNING_PINS.items()}
WARNING_SOURCES = {(TCU / "arith" / file).as_posix(): pair[1] for file, pair in WARNING_PINS.items()}
WARNING_LINE = re.compile(r"^%Warning-([A-Z0-9]+): (hw/rtl/tcu/v2/arith/[^:\n]+):([0-9]+):([0-9]+): ([^\n]+)$")
WARNING_CLASSES = frozenset(("UNUSEDSIGNAL", "UNUSEDPARAM"))


class GateError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def counters(transcript):
    match = RESULT.fullmatch(transcript)
    if match is None:
        raise GateError("invalid_result_record", "expected one complete, uncontradicted serial accumulation record")
    values = dict(zip(FIELDS, map(int, match.groups())))
    if any(values[field] != expected for field, expected in COUNTS.items()):
        raise GateError("missing_exact_witness", "serial updates, rounded words, sticky flags, ownership, or hold accounting changed")
    held = max(values[field] for field in ("result_holds", "queued_holds", "input_holds"))
    if not (values["checks"] > 0 and held <= values["cycles"] <= MAX_CYCLES):
        raise GateError("result_out_of_bounds", "scoreboard recorded no checks or an invalid cycle count")
    return values


def parser_controls():
    positive = WITNESS + "".join(f" {key}={value}" for key, value in (
        ("checks", 5000), ("cycles", MAX_CYCLES), *COUNTS.items(),
    )) + "\n"
    counters(positive)
    negatives = (
        "", positive + positive, positive + "FAIL another target\n", positive + "CHECKS_FAILED=1\n",
        positive + "SVA_FAILURES=1\n", positive + "Assertion failed\n", positive.rstrip("\n"),
        positive.replace(TARGET, TARGET + "_other"),
        positive.replace(f" cycles={MAX_CYCLES}", f" cycles={MAX_CYCLES + 1}"),
        positive.replace(f" cycles={MAX_CYCLES}", " cycles=0"),
        positive.replace(f" cycles={MAX_CYCLES}", f" cycles={COUNTS['result_holds'] - 1}"),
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

def inherited_warnings(transcript, expected_counts=WARNING_COUNTS, expected_sha=WARNING_SHA256):
    rows = []
    # Use the exact checkout prefix, not a basename or a pattern that can
    # rewrite a diagnostic from a different source into an approved path.
    normalized = transcript.replace(ROOT.as_posix() + "/", "")
    for line in normalized.split("\n"):
        if line.startswith("%Warning-"):
            match = WARNING_LINE.fullmatch(line)
            if match is None or match[1] not in WARNING_CLASSES or match[2] not in expected_counts:
                raise GateError("unexpected_warning_header", "warning is not a permitted inherited FEDP record")
            rows.append(match.groups())
        elif DIAGNOSTIC.search(line):
            raise GateError("tool_diagnostic", "non-baseline warning, error or fatal diagnostic")
    counts = dict(Counter(row[1] for row in rows))
    if counts != expected_counts:
        raise GateError("warning_counts_changed", "inherited warning multiplicities differ")
    canonical = "".join("\t".join(row) + "\n" for row in sorted(rows))
    actual_sha = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    if actual_sha != expected_sha:
        raise GateError("warning_text_changed", "inherited warning class, location or text differs")
    return {"count": len(rows), "normalized_sha256": actual_sha, "counts_by_source": dict(sorted(counts.items()))}


def warning_controls():
    first_path = (TCU / "arith/VX_tcu_v2_fp4_unpack.sv").as_posix()
    second_path = (TCU / "arith/VX_tcu_v2_fp6_mul_lane.sv").as_posix()
    first = f"%Warning-UNUSEDSIGNAL: {ROOT.as_posix()}/{first_path}:17:8: Fixture warning for a signal\n"
    second = f"%Warning-UNUSEDPARAM: {second_path}:9:2: Fixture warning for a parameter\n"
    expected_counts = {first_path: 1, second_path: 1}
    expected_sha = "a6f977b413d0b6a6dc84ae07f96a332287bd1f1aab4fcde1bdce913d2b0774cc"
    positive = first + second
    inherited_warnings(positive, expected_counts, expected_sha)
    inherited_warnings(second + first, expected_counts, expected_sha)
    bad = {
        "added_record": (positive + first, "warning_counts_changed"),
        "removed_record": (second, "warning_counts_changed"),
        "changed_record": (positive.replace("for a signal", "for another signal"), "warning_text_changed"),
        "changed_location": (positive.replace(":17:8:", ":18:8:"), "warning_text_changed"),
        "wrong_class": (positive.replace("UNUSEDSIGNAL", "WIDTH"), "unexpected_warning_header"),
        "wrong_source": (positive.replace("VX_tcu_v2_fp4_unpack.sv", "VX_unapproved.sv"), "unexpected_warning_header"),
        "malformed_warning": (positive.replace(":17:8:", ":17:"), "unexpected_warning_header"),
        "ordinary_warning": (positive + "warning: not a Verilator warning record\n", "tool_diagnostic"),
        "error": (positive + "%Error: fixture error\n", "tool_diagnostic"),
        "fatal": (positive + "%Fatal: fixture fatal\n", "tool_diagnostic"),
    }
    for name, (transcript, code) in bad.items():
        try:
            inherited_warnings(transcript, expected_counts, expected_sha)
        except GateError as error:
            if error.code == code:
                continue
        raise GateError("warning_control_failed", f"warning policy accepted or misclassified {name}")
    return list(bad)


def fingerprint(paths):
    return {label: bounded.digest(path) for label, path in paths.items()}


def verify(args, out, receipt, state):
    storage = receipt["storage"]

    def sample(starting=False):
        free, used = bounded.disk_sample(out)
        if starting:
            storage["initial_available_bytes"] = free
        storage["minimum_sampled_available_bytes"] = min(storage.get("minimum_sampled_available_bytes", free), free)
        storage["peak_sampled_artifact_bytes"] = max(storage.get("peak_sampled_artifact_bytes", used), used)
        storage["last_sampled_available_bytes"] = free
        if free < (bounded.START if starting else bounded.ABORT) or used > bounded.CAP:
            raise GateError("storage_envelope_exceeded", f"{free} bytes available, {used} allocated")

    sample(starting=True)
    temp = out / "tmp"
    temp.mkdir()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", LC_ALL="C", TMPDIR=str(temp), CCACHE_DISABLE="1")
    for key in ("VERILATOR_BIN", "VERILATOR_ROOT", "MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES",
                "OBJCACHE", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH"):
        env.pop(key, None)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    def step(label, argv, *, cwd=out, limit=MAX_SECONDS, allow_inherited=False):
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
                            child.wait(timeout=min(remaining, bounded.POLL_SECONDS))
                        except subprocess.TimeoutExpired:
                            pass
                    if bounded.group_signal(child.pid, 0):
                        raise GateError("live_process_group", "tool children outlived their leader")
                finally:
                    if child.poll() is None or bounded.group_signal(child.pid, 0):
                        bounded.stop_group(child)
            sample()
            if time.monotonic() - started > limit:
                raise GateError("tool_timeout", f"exceeded the {limit}s deadline")
            if child.returncode:
                raise GateError("unexpected_exit", f"exit status {child.returncode}; see {log.name}")
        finally:
            if log.is_file():
                receipt["steps"][label] = {
                    "exit_code": child.returncode if child is not None else None, "log_sha256": bounded.digest(log),
                    "seconds": round(time.monotonic() - started, 3), "limit_seconds": limit,
                }
        transcript = log.read_bytes().decode("utf-8", errors="strict")
        if allow_inherited:
            receipt["steps"][label]["inherited_warnings"] = inherited_warnings(transcript)
        elif DIAGNOSTIC.search(transcript):
            raise GateError("tool_diagnostic", "unexpected tool diagnostic")
        return transcript

    state["phase"] = "inputs"
    source_paths = {path.as_posix(): ROOT / path for path in INPUTS}
    if any(path.resolve(strict=True) != path for path in source_paths.values()):
        raise GateError("unsealed_source_path", "verification inputs must be direct checkout paths")
    verilator, make, cxx = map(bounded.executable, (args.verilator, args.make, "c++"))
    tool_paths = {"verilator_launcher": verilator, "make": make, "cxx": cxx}
    sources, tools = fingerprint(source_paths), fingerprint(tool_paths)
    if any(sources.get(path) != sha for path, sha in WARNING_SOURCES.items()):
        raise GateError("warning_source_changed", "an inherited-warning source no longer matches its reviewed bytes")
    receipt.update(
        source_sha256=sources, tool_launcher_sha256=tools, rejected_parser_controls=parser_controls(),
        rejected_warning_controls=warning_controls(),
        inherited_warning_baseline={
            "normalized_sha256": WARNING_SHA256, "counts_by_source": WARNING_COUNTS,
            "source_sha256": WARNING_SOURCES, "steps": ["lint", "translate"],
        },
    )

    version = step("verilator.version", [verilator, "--version"], limit=10)
    if re.match(r"^Verilator 5\.050(?=\s|$)", version) is None:
        raise GateError("wrong_tool_version", "requires the project-pinned Verilator 5.050")
    receipt["verilator_version"] = "5.050"
    common = [verilator, "--top-module", TOP, "-Wall", "--assert", "-DASSERTIONS", f"-I{ROOT / RTL_DIR}"]
    rtl = [ROOT / path for path in RTL]
    # Transport nonfatal inherited records to the serial hierarchy's exact
    # checker only. Compile and simulation still reject any diagnostic.
    step("lint", [*common, "-Wno-fatal", "--lint-only", "--Mdir", out / "lint.obj", *rtl],
         allow_inherited=True)
    obj = out / "serial_accum.obj"
    step("translate", [*common, "-Wno-fatal", "--cc", "--exe", "--output-split", "0", "--Mdir", obj,
                       "-CFLAGS", "-std=c++20", *rtl, *(ROOT / path for path in CPP)], allow_inherited=True)
    state["phase"] = "elaboration_inputs"
    classes = obj / f"V{TOP}_classes.mk"
    if re.search(r"^VM_PARALLEL_BUILDS = 0$", classes.read_text(encoding="utf-8"), re.MULTILINE) is None:
        raise GateError("unexpected_parallel_build", "generated build did not disable split/PCH compilation")
    manifest = obj / f"V{TOP}__verFiles.dat"
    loaded = {(out / shlex.split(row)[-1]).resolve(strict=True)
              for row in manifest.read_text(encoding="utf-8").splitlines() if row.startswith("S ")}
    checked = {path for path in loaded if path.is_relative_to(ROOT)}
    expected = set(rtl) | {ROOT / path for path in RTL_HEADERS}
    if not expected.issubset(checked) or checked - set(source_paths.values()) - {path.resolve() for path in tool_paths.values()}:
        raise GateError("unexpected_elaboration_inputs", "required RTL/include omitted or unsealed checkout input loaded")
    loaded_seals = {path: bounded.digest(path) for path in loaded}
    manifest_sha, class_sha = bounded.digest(manifest), bounded.digest(classes)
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
    binary_sha = bounded.digest(binary)
    verified = counters(step("simulate", [binary], limit=SIM_SECONDS))
    state["phase"] = "postflight"
    sample()
    if (fingerprint(source_paths) != sources or fingerprint(tool_paths) != tools
            or {path: bounded.digest(path) for path in loaded} != loaded_seals
            or manifest_sha != bounded.digest(manifest) or class_sha != bounded.digest(classes) or binary_sha != bounded.digest(binary)):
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
        "scope": "opt-in MXFP4 four serial FP32-rounded group updates and sticky flags; existing compact "
                 "prefetch/group/FEDP RTL, no fused K32, stock kernel, default datapath or hardware",
        "assertion_flags": ["--assert", "-DASSERTIONS"],
        "storage": {
            "free_floor_bytes": bounded.FLOOR, "required_initial_free_bytes": bounded.START, "sampled_abort_bytes": bounded.ABORT,
            "artifact_cap_bytes": bounded.CAP, "sample_interval_seconds": bounded.POLL_SECONDS,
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
    print(f"MXFP4 serial accumulator {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
