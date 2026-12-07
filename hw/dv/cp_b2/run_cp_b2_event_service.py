#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the opt-in two-client typed CP event service with modeled AXI.

The directed cases witness WAIT poll bounds, SIGNAL ownership, real read/write
terminals, and peer progress while responses hold. This is not a default CP
connection, production clock timeout, replay, host, or physical device test.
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
DV = Path("hw/dv/cp_b2")
RTL_DIR = Path("hw/rtl")
TARGET = "cp_b2_event_service"
TOP = "tb_cp_b2_event_service_top"
PRODUCT = RTL_DIR / "cp_b2/VX_cp_b2_event_service.sv"
BENCH_RTL = DV / (TOP + ".sv")
CPP = DV / ("tb_" + TARGET + ".cpp")
RUNNER = DV / ("run_" + TARGET + ".py")
PARTS = (
    RTL_DIR / "cp/VX_cp_pkg.sv",
    RTL_DIR / "mem/VX_mem_axi_if.sv",
    RTL_DIR / "libs/VX_rr_arbiter.sv",
    PRODUCT,
    BENCH_RTL,
)
INCLUDES = (RTL_DIR, RTL_DIR / "libs", RTL_DIR / "interfaces")
CONFIGURE_ARGS = ("--xlen=64", "--profile=aigpu-b2-tile", "--osversion=ubuntu/focal")
FROZEN_SHA256 = "c837574b35dee0fe3f3efbbb3b5062a1052a332a9a33e7ec7edb4f627b97030a"
RTL_SHA256 = "b9333a645099fbb8f88503567b3f97668c3f31d2b2f9a889b9ae3aa36579aadc"
ELABORATION_SHA256 = "f3fc1b8503bde27c0f9cb9d7040667f0c38422e3f267d1615a87154bf0eefdee"
FROZEN_PINS = {
    "VERSION": "018ec3baa6903a49e5fee8cd88e3a235e50f36e6b40a54c0540e1f4339c675fe",
    "VX_config.toml": "a1c49de52a0373b5f74706528d46bea1181c54f7769dd03994e033c7ddd710bf",
    "VX_types.toml": "f8eb0b3343f66ebe0a3c9030c8c9150c13638e7c23744b00b2fcf8ce005d5f23",
    "ci/gen_config.py": "b710a1b80c89d327adf079e61aec9f5d4f950d89342b633b6b00871e50abe165",
    "configure": "645cdad95c31a959a36c795c37b2b7e4c0202f19c53093aa9067cda3ef23a0be",
    "hw/rtl/VX_define.vh": "15b07896d0efee1253a969efa4444cd9d2159b107cc4149258ce37a08c39e0bd",
    "hw/rtl/VX_platform.vh": "0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e",
    "hw/rtl/VX_scope.vh": "14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008",
    "hw/rtl/cp/VX_cp_pkg.sv": "21d5be8df5ec62034bce5eaf6975a43aa2c85cbc5f4676fba36cfae8075274b0",
    "hw/rtl/libs/VX_demux.sv": "49a5e32d4b422d5b44dd9138394a850d9e2da05ae5eeb88b827345ba283cf8fc",
    "hw/rtl/libs/VX_onehot_encoder.sv": "0a6126e4509848399439ce33e06c04ed9ca3a971b9a941a522e2056d4a7ecada",
    "hw/rtl/libs/VX_rr_arbiter.sv": "f201d241be65f955bc565d28d6a2af588a2542f504031805ad0703b9ccd24c0f",
    "hw/rtl/mem/VX_mem_axi_if.sv": "9b33dd939afa98fcd454f708cf07cfd7989d42ac59a9b962bccc6ab4d1909f3f",
    "profiles/aigpu-b2-tile.json": "26cd420d56486808e8a62685e7533387103275beda82ba5b30296ac58c45d270",
    "vortex_opae.toml": "4940aa87da6b9636e684462aba1d3393d405fe0b4ac02d1d5797d13ff544cd42",
}
NEW_PINS = {
    "hw/dv/cp_b2/tb_cp_b2_event_service.cpp": "7422ec18f0d5cbcc8037c73eebd5fe1d59af40c3310cc0216e7174ccdfc1cd26",
    "hw/dv/cp_b2/tb_cp_b2_event_service_top.sv": "36d2e294afdd1db2fe1b492dc7158a854fe7387a6aa8e578232d408748c079c9",
    "hw/rtl/cp_b2/VX_cp_b2_event_service.sv": "fdd6db09c2cf9676c27dc7116a2dcf3a02d3cb7a3a0e7ae255ec8dfbfe2bef69",
}
TOOL_MANIFEST_SHA256 = {
    "verilator/bin/verilator_bin": "40a25f2221a514b53ccf4f1ca459f3b9f3060cb0bafd1d8b8f41016664c90586",
    "verilator/share/verilator/include/verilated_std.sv": "1872ad8e8a22c658b652850ef2557669a1b7909684089691d5447cbf4bbacf94",
    "verilator/share/verilator/include/verilated_std_waiver.vlt": "1f277392ff57efb247d3727265e162eed0459d068757bca49d743105916b7ce8",
}
CONFIGURED_HEADER_SHA256 = {
    "VX_config.vh": "d9a123de82f2fce0a7f5df526be6498c899e379cc0e63613c1534711e5566508",
    "VX_types.vh": "1896f4b7c3872b40bd0f953e0f200ffa143da631f49150399ca098cc7f5cb120",
}
DIAGNOSTIC = re.compile(r"(?im)^[ \t]*%|\b(?:warning|error|fatal(?: error)?)\s*:")
VERILATOR_VERSION = "5.050"
FLOOR = 10 << 30
START = FLOOR + (256 << 20)
ABORT = FLOOR + (128 << 20)
CAP = 128 << 20
POLL_SECONDS = 0.2
STEP_SECONDS = 180
SIM_SECONDS = 60
MAX_CYCLES = 4096

# Exact direct simulation on d7c37cad40d9f339d7c8eb06b7eaf5610b9ab3e2.
# Finite model counters do not imply general liveness or a clock timeout.
COUNTS = {
    "checks": 2857,
    "cycles": 197,
    "jobs": 7,
    "results": 7,
    "ok": 2,
    "bad_command": 1,
    "wait_exhausted": 1,
    "read_error": 1,
    "write_error": 1,
    "protocol_error": 1,
    "c0": 4,
    "c1": 3,
    "ar": 6,
    "aw": 2,
    "w": 2,
    "wire_r": 8,
    "wire_b": 2,
    "true_read": 6,
    "true_write": 2,
    "advances": 8,
    "yields": 2,
    "read_okay": 5,
    "read_slverr": 1,
    "write_okay": 1,
    "write_slverr": 1,
    "wrong_id": 1,
    "nonlast": 1,
    "w_first": 2,
    "aw_hold": 16,
    "b_hold": 20,
    "r_hold": 71,
    "held_results": 65,
    "both_held": 8,
    "peer_progress": 1,
    "next_slot_block": 28,
    "lane_bytes": 8,
}
PREFIX = "PASS " + TARGET
RESULT = re.compile(re.escape(PREFIX) + "".join(f" {k}=(0|[1-9][0-9]*)" for k in COUNTS) + r"\n")


class GateError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fingerprints(paths):
    return {label: digest(path) for label, path in paths.items()}


def manifest_sha(values):
    rows = "".join(f"{name}\t{sha}\n" for name, sha in sorted(values.items()))
    return hashlib.sha256(rows.encode("ascii")).hexdigest()


def counters(transcript):
    match = RESULT.fullmatch(transcript)
    if not match:
        raise GateError("invalid_record", "expected one complete, uncontradicted typed event service result")
    values = dict(zip(COUNTS, map(int, match.groups())))
    if not (values["checks"] > 0 and 0 < values["cycles"] < MAX_CYCLES):
        raise GateError("invalid_trajectory", "invalid or out-of-bounds event service trajectory")
    if values != COUNTS:
        raise GateError("invalid_directed_counts", "a measured typed outcome, AXI terminal, or arbitration witness changed")
    return values


def reject_result_controls():
    good = PREFIX + "".join(f" {k}={v}" for k, v in COUNTS.items()) + "\n"
    counters(good)
    invalid = [
        "", good + good, good.rstrip("\n"), good + "FAIL " + TARGET + "\n",
        good + "CHECKS_FAILED=1\n", good + "SVA_FAILURES=1\n", good + "Assertion failed\n",
        good.replace(PREFIX, PREFIX + "_wrong", 1), good.replace(f" cycles={COUNTS['cycles']}", f" cycles={MAX_CYCLES}", 1),
        good.replace(f" checks={COUNTS['checks']}", " checks=0", 1),
        *(good.replace(f" {key}={value}", f" {key}={value + 1}", 1) for key, value in COUNTS.items()),
    ]
    for report in invalid:
        try:
            counters(report)
        except GateError:
            continue
        raise GateError("result_control_failed", "result parser accepted a contradictory or altered transcript")
    return len(invalid)


def executable(name):
    tool = shutil.which(name)
    if not tool:
        raise GateError("tool_missing", f"cannot resolve {name}")
    return Path(tool).absolute()


def group_exists(pid, sig=0):
    try:
        os.killpg(pid, sig)
        return True
    except ProcessLookupError:
        return False


def stop_group(process):
    if group_exists(process.pid, signal.SIGTERM):
        until = time.monotonic() + 1
        while time.monotonic() < until:
            process.poll()
            if not group_exists(process.pid):
                break
            time.sleep(0.02)
        else:
            group_exists(process.pid, signal.SIGKILL)
    process.wait(timeout=2)


def disk_sample(path):
    fs = os.statvfs(path)
    size = 0
    for child in path.rglob("*"):
        try:
            size += child.lstat().st_blocks * 512
        except FileNotFoundError:
            pass  # A tool can discard one of its own transient files.
    return fs.f_bavail * fs.f_frsize, size




def discover(manifest, cwd, configured, checkout_rtl):
    # Filter only actual opened S records (not C command lines, generated T
    # products, anything written by the C++ compiler, or directory entries).
    configured_paths = {configured / "hw" / name: name for name in CONFIGURED_HEADER_SHA256}
    # Bind standard/tool inputs by unique logical basename and pinned bytes,
    # independent of the selected install's bin vs. libexec layout.
    tool_labels = {Path(label).name: label for label in TOOL_MANIFEST_SHA256}
    loaded = {}
    seen_paths = set()
    for row in manifest.read_text(encoding="utf-8", errors="strict").splitlines():
        if not row.startswith("S "):
            continue
        words = shlex.split(row)
        if len(words) < 3 or words[0] != "S":
            raise GateError("invalid_verilator_manifest", "malformed Verilator source record")
        path = (cwd / words[-1]).resolve(strict=True)
        if not path.is_file() or path in seen_paths:
            raise GateError("invalid_verilator_manifest", "duplicate or non-file elaboration dependency")
        seen_paths.add(path)
        if path in configured_paths:
            label = "generated/" + configured_paths[path]
        elif path in checkout_rtl:
            label = "source/" + path.relative_to(ROOT).as_posix()
        elif path.name in tool_labels and not path.is_relative_to(ROOT) and not path.is_relative_to(cwd):
            label = tool_labels[path.name]
        else:
            raise GateError("unlisted_elaboration_input", "untracked configured, checkout, or Verilator input")
        if label in loaded:
            raise GateError("invalid_verilator_manifest", "duplicate logical elaboration dependency")
        loaded[label] = path
    expected = {("source/" + path.relative_to(ROOT).as_posix()): sha for path, sha in checkout_rtl.items()}
    expected.update({"generated/" + key: value for key, value in CONFIGURED_HEADER_SHA256.items()})
    expected.update(TOOL_MANIFEST_SHA256)
    if len(expected) != 15 or manifest_sha(expected) != ELABORATION_SHA256 or fingerprints(loaded) != expected:
        raise GateError("verilator_input_drift", "not exactly the measured 10 repository, 2 generated, and 3 Verilator tool inputs")
    return loaded, expected


def verify(args, out, receipt, phase):
    storage = receipt["storage"]

    def sample(first=False):
        free, size = disk_sample(out)
        if first:
            storage["initial_available_bytes"] = free
        storage["minimum_sampled_available_bytes"] = min(storage.get("minimum_sampled_available_bytes", free), free)
        storage["peak_sampled_artifact_bytes"] = max(storage.get("peak_sampled_artifact_bytes", size), size)
        storage["last_sampled_available_bytes"] = free
        if free < (START if first else ABORT) or size > CAP:
            raise GateError("storage_envelope", f"{free} raw bytes free, {size} allocated bytes")

    sample(first=True)
    temporary, configured = out / "tmp", out / "configured"
    temporary.mkdir()
    configured.mkdir()
    env = dict(os.environ, TMPDIR=str(temporary), PYTHONDONTWRITEBYTECODE="1", LC_ALL="C", CCACHE_DISABLE="1")
    for name in ("VERILATOR_BIN", "VERILATOR_ROOT", "MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES",
                 "OBJCACHE", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH",
                 "C_INCLUDE_PATH", "LIBRARY_PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT"):
        env.pop(name, None)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    def step(label, argv, cwd=out, timeout=STEP_SECONDS):
        phase[0] = label
        sample()
        log = out / f"{label}.log"
        began = time.monotonic()
        child = None
        try:
            with log.open("wb") as stream:
                child = subprocess.Popen([str(word) for word in argv], cwd=cwd, env=env,
                                         stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
                try:
                    while child.poll() is None:
                        sample()
                        remaining = timeout - (time.monotonic() - began)
                        if remaining <= 0:
                            raise GateError("step_timeout", f"{label} exceeded its {timeout}s bound")
                        try:
                            child.wait(timeout=min(remaining, POLL_SECONDS))
                        except subprocess.TimeoutExpired:
                            pass
                    if group_exists(child.pid):
                        raise GateError("live_process_group", "tool subprocesses outlived their leader")
                finally:
                    if child.poll() is None or group_exists(child.pid):
                        stop_group(child)
            sample()
            if time.monotonic() - began > timeout:
                raise GateError("step_timeout", f"{label} exceeded its {timeout}s bound")
            if child.returncode != 0:
                raise GateError("unexpected_exit", f"{label} returned {child.returncode}; see {log.name}")
        finally:
            if log.is_file():
                receipt["steps"][label] = {
                    "exit_code": child.returncode if child is not None else None,
                    "log_sha256": digest(log), "limit_seconds": timeout,
                    "seconds": round(time.monotonic() - began, 3),
                }
        report = log.read_bytes().decode("utf-8", errors="strict")
        if DIAGNOSTIC.search(report):
            raise GateError("unexpected_tool_diagnostic", f"{label} reported a diagnostic; see {log.name}")
        return report


    phase[0] = "inputs"
    combined = FROZEN_PINS | NEW_PINS
    expected_rtl = {name: sha for name, sha in combined.items() if Path(name).suffix in (".sv", ".vh")}
    if (len(FROZEN_PINS) != 15 or set(NEW_PINS) != {str(PRODUCT), str(BENCH_RTL), str(CPP)}
            or set(FROZEN_PINS) & set(NEW_PINS) or len(combined) != 18 or len(PARTS) != 5 or len(expected_rtl) != 10
            or not {str(path) for path in PARTS}.issubset(expected_rtl) or len(TOOL_MANIFEST_SHA256) != 3
            or manifest_sha(FROZEN_PINS) != FROZEN_SHA256 or manifest_sha(expected_rtl) != RTL_SHA256):
        raise GateError("invalid_source_scope", "event-service checkout projection does not match the measured one")
    paths = {name: ROOT / name for name in (*combined, str(RUNNER))}
    if any(path.resolve(strict=True) != path or not path.is_file() for path in paths.values()):
        raise GateError("unsealed_source_path", "inputs must be direct checkout files")
    source_pins = fingerprints(paths)
    if len(source_pins) != 19 or any(source_pins[k] != v for k, v in combined.items()):
        raise GateError("source_drift", "a measured or published CP event-service input changed")
    receipt.update(source_sha256=source_pins, frozen_dependency_sha256=FROZEN_SHA256, rtl_source_sha256=RTL_SHA256,
                   rejected_parser_controls=reject_result_controls())

    verilator, make, cxx = (executable(name) for name in (args.verilator, args.make, "c++"))
    tool_paths = {"verilator_launcher": verilator, "make": make, "cxx": cxx}
    tool_pins = fingerprints(tool_paths)
    receipt["tool_launcher_sha256"] = tool_pins
    version = step("verilator.version", [verilator, "--version"], timeout=10)
    if re.match(r"^Verilator 5\.050(?=\s|$)", version) is None:
        raise GateError("verilator_version", "the gate requires the pinned Verilator 5.050")
    receipt["verilator_version"] = VERILATOR_VERSION

    step("configure", [ROOT / "configure", *CONFIGURE_ARGS], cwd=configured, timeout=60)
    configured_paths = {name: configured / "hw" / name for name in CONFIGURED_HEADER_SHA256}
    if (any(path.resolve(strict=True) != path for path in configured_paths.values())
            or fingerprints(configured_paths) != CONFIGURED_HEADER_SHA256):
        raise GateError("configured_headers_changed", "isolated B2 XLEN64 generated headers do not match")
    receipt["configured_header_sha256"] = CONFIGURED_HEADER_SHA256

    common = [verilator, "--language", "1800-2012", "-DSIMULATION", "-DASSERTIONS",
              "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64", "--assert", "-Wall",
              *(f"-I{p}" for p in [configured / "hw", *(ROOT / p for p in INCLUDES)]), "--top-module", TOP]
    rtl_args = [ROOT / path for path in PARTS]
    step("lint", [*common, "--lint-only", "--Mdir", out / "lint", *rtl_args])
    obj = out / "obj"
    step("translate", [*common, "--cc", "--exe", "--output-split", "0", "--Mdir", obj,
                       "-CFLAGS", "-std=c++20", *rtl_args, ROOT / CPP])
    phase[0] = "elaboration_manifest"
    manifest = obj / f"V{TOP}__verFiles.dat"
    classes = obj / f"V{TOP}_classes.mk"
    if re.search(r"^VM_PARALLEL_BUILDS = 0$", classes.read_text(encoding="utf-8"), re.MULTILINE) is None:
        raise GateError("parallel_or_pch_build", "generated build did not disable split/PCH compilation")
    loaded, actual = discover(manifest, out, configured, {ROOT / p: sha for p, sha in expected_rtl.items()})
    manifest_sha256, classes_sha256 = digest(manifest), digest(classes)
    receipt.update(verilator_input_sha256=actual, verilator_manifest_sha256=manifest_sha256,
                   classes_sha256=classes_sha256)
    cxx_quoted = shlex.quote(str(cxx))
    step("compile", [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                     f"CXX={cxx_quoted}", f"LINK={cxx_quoted}"], cwd=obj)
    if any(path.suffix in (".gch", ".pch") for path in obj.rglob("*")):
        raise GateError("unexpected_pch", "focused compile produced a precompiled header")
    binary = obj / f"V{TOP}"
    binary_sha = digest(binary)
    result = counters(step("simulate", [binary], timeout=SIM_SECONDS))
    phase[0] = "postflight"
    sample()
    if (fingerprints(paths) != source_pins or fingerprints(tool_paths) != tool_pins or fingerprints(loaded) != actual
            or fingerprints(configured_paths) != CONFIGURED_HEADER_SHA256 or digest(manifest) != manifest_sha256
            or digest(classes) != classes_sha256 or digest(binary) != binary_sha):
        raise GateError("input_drift", "a measured input, manifest, tool, or binary changed")
    receipt.update(counts=result, binary_sha256=binary_sha, assertions_enabled=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True, help="New or empty evidence directory outside checkout")
    parser.add_argument("--verilator", default="verilator", help="Project-pinned Verilator 5.050")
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
        "scope": "opt-in typed WAIT/SIGNAL, two-client round-robin ownership and modeled dedicated AXI; "
                 "no default CP binding, clock-timeout/replay, host system or physical qualification",
        "profile": "aigpu-b2-tile", "xlen": 64, "osversion": "ubuntu/focal",
        "clients": 2,
        "assertion_flags": ["--assert", "-DASSERTIONS"],
        "storage": {
            "free_floor_bytes": FLOOR, "required_initial_free_bytes": START, "sampled_abort_bytes": ABORT,
            "artifact_cap_bytes": CAP, "sample_interval_seconds": POLL_SECONDS,
        },
        "steps": {},
    }
    phase = ["preflight"]
    try:
        verify(args, out, receipt, phase)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        code = error.code if isinstance(error, GateError) else "io_or_tool_setup_failure"
        receipt.update(outcome="fail", failure={"phase": phase[0], "code": code})
        print(f"{phase[0]}: {error}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"CP B2 event service {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
