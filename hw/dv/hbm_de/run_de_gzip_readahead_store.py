#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify genuine guarded write acceptance of a checked read-ahead gzip record."""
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
HBM = Path("hw/rtl/hbm3e")
TARGET = "de_gzip_readahead_store"
TOP = "tb_de_gzip_readahead_store_top"
DXA = Path("hw/rtl/dxa/v2")
DE = Path("hw/rtl/de")
PRODUCT = DE / "VX_de_gzip_readahead_store.sv"
VERIFIED = DE / "VX_de_gzip_readahead_record.sv"
FEED = DXA / "VX_dxa_v2_hbm_two_slot_frame_feed.sv"
TWO_SLOT = DXA / "VX_dxa_v2_hbm_two_slot_read.sv"
READER = DXA / "VX_dxa_v2_hbm_read.sv"
BENCH_RTL = DV / (TOP + ".sv")
CPP = DV / ("tb_" + TARGET + ".cpp")
RUNNER = DV / ("run_" + TARGET + ".py")
RTL = (
    *(HBM / f"VX_hbm3e_{name}.sv" for name in ("scheduler", "secded", "controller", "beat_guard", "guarded_top")),
    READER, TWO_SLOT, FEED,
    *(DE / f"VX_de_{n}.sv" for n in ("lz_parser","deflate_parser","top","gzip")),
    VERIFIED, PRODUCT, BENCH_RTL,
)
FROZEN_SHA256 = 'ed8058b5a15edd3d62c87b7f2af4516125abfc4125a6ac404f74870a401ecb37'
RTL_SHA256 = 'b84720060d18fc6136f029d0888b9c5a4759cdda50b62ed53327f0a0dcbf0124'
FROZEN_PINS = {
    'hw/rtl/hbm3e/VX_hbm3e_scheduler.sv': '3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68',
    'hw/rtl/hbm3e/VX_hbm3e_secded.sv': 'fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024',
    'hw/rtl/hbm3e/VX_hbm3e_controller.sv': '3362bed3e9e1364df63906ff096e109022154f2568e9af580cbcb8255575409b',
    'hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv': '696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e',
    'hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv': 'e32ab05d3e89b1b08c6190ca743fdc8f64ff43b4384ed2bc73801299f5af4226',
    'hw/rtl/dxa/v2/VX_dxa_v2_hbm_read.sv': 'f8c2e83212fbce1f26ef3c9825afe9ce5dd5d94177405e5a56a5444286d77b56',
    'hw/rtl/dxa/v2/VX_dxa_v2_hbm_two_slot_read.sv': 'f629f2c3aac39fc25d62b13824e994820204e00aa59186418095bab8a8087380',
    'hw/rtl/dxa/v2/VX_dxa_v2_hbm_two_slot_frame_feed.sv': 'd6031f333edf2fbc848644d81ec8b86e97144cb7945064b9bdbe8777d73bb372',
    'hw/rtl/de/VX_de_lz_parser.sv': 'a4fa637435542e1b1516b28432d6a723c100d95d6d24fc9c4d16b12470285066',
    'hw/rtl/de/VX_de_deflate_parser.sv': 'fb25c85c5e7c1f9c50a919cf47d001ffa728a61314389efb936d07a555b95803',
    'hw/rtl/de/VX_de_top.sv': 'bb3efb060dd2549f401b7fb19e3fe155b5a8109cc15e2765e39fa6f117cca2f3',
    'hw/rtl/de/VX_de_gzip.sv': '9fef3505990934a0e34f661be1f5b92356eaa47e5b226e928925a564e0c1cffe',
    'hw/rtl/de/VX_de_gzip_readahead_record.sv': '4ce9ff0ddf6135ddcdf0c9c4b55f5867bb8cd7fa354dd46bb697a78ca78fad54',
}
NEW_PINS = {
    'hw/rtl/de/VX_de_gzip_readahead_store.sv': '05fc79367f3b0ae5979ff2fc56e9229916b67868cd1525cb4ffc848f6bf52091',
    'hw/dv/hbm_de/tb_de_gzip_readahead_store_top.sv': 'bd42567fea0ab6ed8aa6f8e773371350ce1d05d05a4ea6800755e0d3f301359a',
    'hw/dv/hbm_de/tb_de_gzip_readahead_store.cpp': 'cc692a8cfe40e36f4e738a6b3af35ff254126577900dcffed15ad8ef3c255d41',
}
VERILATOR_TOOL_SHA256 = {
    "verilator/bin/verilator_bin": "40a25f2221a514b53ccf4f1ca459f3b9f3060cb0bafd1d8b8f41016664c90586",
    "verilator/share/verilator/include/verilated_std.sv": "1872ad8e8a22c658b652850ef2557669a1b7909684089691d5447cbf4bbacf94",
    "verilator/share/verilator/include/verilated_std_waiver.vlt": "1f277392ff57efb247d3727265e162eed0459d068757bca49d743105916b7ce8",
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

BOUND_DIRECT_SOURCE = 'd516330ffa4a2e8c3c3925df91b5bec867abb670'
COUNTS = {
    'checks': 13897,
    'cycles': 1019,
    'commands': 4,
    'receipts': 4,
    'scope_rejected': 1,
    'crc_rejected': 1,
    'write_failed': 1,
    'success': 1,
    'verify_starts': 3,
    'verify_returns': 3,
    'verify_fails': 1,
    'source_terminals': 3,
    'gzip_terminals': 3,
    'source_bytes': 261,
    'staged': 192,
    'staged_lasts': 3,
    'narrow_reads': 39,
    'narrow_returns': 39,
    'p0': 20,
    'p1': 19,
    'p2': 2,
    'p3': 1,
    'native_reads': 40,
    'native_writes': 2,
    'native_returns': 42,
    'phy_reads': 40,
    'phy_writes': 2,
    'phy_returns': 42,
    'lane0': 26,
    'lane1': 16,
    'joint_writes': 2,
    'media_write_failures': 1,
    'modeled_commits': 1,
    'native_corrected': 1,
    'guard_corrected': 1,
    'narrow_corrected': 1,
    'footer_hold': 18,
    'write_ack_hold': 20,
    'receipt_hold': 36,
    'next_offer_hold': 9,
    'peer_hold': 9,
}
NATIVE_STDOUT_SHA256 = 'c05148be8603cc926cc81a318520ba9458c463915ae9791c430d59e102001c4f'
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
        raise GateError("invalid_record", "expected one complete, uncontradicted gzip read-ahead store result")
    values = dict(zip(COUNTS, map(int, match.groups())))
    if not (values["checks"] > 0 and 0 < values["cycles"] < MAX_CYCLES):
        raise GateError("invalid_trajectory", "invalid or out-of-bounds gzip read-ahead store trajectory")
    if values != COUNTS:
        raise GateError("invalid_directed_counts", "a measured guarded/native transfer, error or stall witness changed")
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




def translation_binding(records, cwd):
    if len(records) != 1:
        raise GateError("invalid_verilator_invocation", "expected exactly one recorded translation command")
    outer = shlex.split(records[0])
    if len(outer) != 2 or outer[0] != "C":
        raise GateError("invalid_verilator_invocation", "malformed Verilator command record")
    argv = shlex.split(outer[1])
    flags = ("--top-module", "-top-module")
    indices = [i for i, arg in enumerate(argv) if arg.split("=", 1)[0] in flags]
    if len(indices) != 1 or argv[indices[0]:indices[0] + 2] != ["--top-module", TOP]:
        raise GateError("incorrect_bound_model", "recorded HDL top is not the actual gzip read-ahead store top")
    if any(arg.split("=", 1)[0] in ("--prefix", "-prefix") for arg in argv):
        raise GateError("incorrect_bound_model", "unexpected alternate model prefix")
    if argv.count("--assert") != 1 or argv.count("-DASSERTIONS") != 1:
        raise GateError("missing_assertion_flags", "recorded translation did not declare both assertion flags")
    cpp_inputs = [(cwd / arg).resolve(strict=True) for arg in argv if arg.endswith((".cpp", ".cxx", ".cc", ".c", ".C", ".cu"))]
    if (cpp_inputs != [ROOT / CPP] or (cwd / argv[-1]).resolve(strict=True) != ROOT / CPP
            or argv.count("--exe") != 1 or argv.count("--cc") != 1):
        raise GateError("incorrect_bound_fixture", "recorded translation C++ is not the exact scoreboard")
    return {"hdl_top": argv[indices[0] + 1], "explicit_prefix": False, "cpp_fixture": CPP.as_posix()}


def parse_manifest(manifest, cwd, expected_rtl):
    lookup = {ROOT / name: "source/" + name for name in expected_rtl}
    tool_labels = {Path(name).name: name for name in VERILATOR_TOOL_SHA256}
    loaded, paths_seen = {}, set()
    rows = manifest.read_text(encoding="utf-8", errors="strict").splitlines()
    binding = translation_binding([row for row in rows if row.startswith("C ")], cwd)
    for row in rows:
        if not row.startswith("S "):
            continue
        words = shlex.split(row)
        if len(words) < 3 or words[0] != "S":
            raise GateError("invalid_manifest", "malformed Verilator source input record")
        path = (cwd / words[-1]).resolve(strict=True)
        if path in paths_seen or not path.is_file():
            raise GateError("invalid_manifest", "duplicate or non-file Verilator source")
        paths_seen.add(path)
        if path in lookup:
            label = lookup[path]
        elif path.name in tool_labels and not path.is_relative_to(ROOT) and not path.is_relative_to(cwd):
            label = tool_labels[path.name]
        else:
            raise GateError("unexpected_elaboration_input", "unlisted file in actual Verilator inputs")
        if label in loaded:
            raise GateError("invalid_manifest", "duplicate logical Verilator input")
        loaded[label] = path
    expected = {"source/" + name: sha for name, sha in expected_rtl.items()} | VERILATOR_TOOL_SHA256
    if len(expected) != 18 or fingerprints(loaded) != expected:
        raise GateError("manifest_drift", "expected exactly fifteen RTL and three pinned Verilator tool inputs")
    return loaded, expected, binding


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
    temporary = out / "tmp"
    temporary.mkdir()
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
    expected_rtl = {str(path): combined[str(path)] for path in RTL}
    if (len(FROZEN_PINS) != 13 or set(NEW_PINS) != {str(PRODUCT), str(BENCH_RTL), str(CPP)}
            or set(FROZEN_PINS) & set(NEW_PINS) or len(combined) != 16 or len(expected_rtl) != 15
            or len(VERILATOR_TOOL_SHA256) != 3
            or manifest_sha(FROZEN_PINS) != FROZEN_SHA256 or manifest_sha(expected_rtl) != RTL_SHA256):
        raise GateError("invalid_source_scope", "gzip read-ahead store projection is not the measured one")
    paths = {name: ROOT / name for name in (*combined, str(RUNNER))}
    if any(path.resolve(strict=True) != path or not path.is_file() for path in paths.values()):
        raise GateError("unsealed_source_path", "source inputs must be direct checkout files")
    source_pins = fingerprints(paths)
    if len(source_pins) != 17 or any(source_pins[k] != v for k, v in combined.items()):
        raise GateError("source_drift", "a measured or published gzip read-ahead store input changed")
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

    common = [verilator, "--assert", "-DASSERTIONS", "-Wall", "--top-module", TOP]
    rtl_args = [ROOT / path for path in RTL]
    step("lint", [*common, "--lint-only", "--Mdir", out / "lint", *rtl_args])
    obj = out / "obj"
    step("translate", [*common, "--cc", "--exe", "--output-split", "0", "--Mdir", obj,
                       "-CFLAGS", "-std=c++17", *rtl_args, ROOT / CPP])
    phase[0] = "elaboration_manifest"
    manifest = obj / f"V{TOP}__verFiles.dat"
    classes = obj / f"V{TOP}_classes.mk"
    if re.search(r"^VM_PARALLEL_BUILDS = 0$", classes.read_text(encoding="utf-8"), re.MULTILINE) is None:
        raise GateError("parallel_or_pch_build", "generated build did not disable split/PCH compilation")
    loaded, actual, binding = parse_manifest(manifest, out, expected_rtl)
    manifest_sha256, classes_sha256 = digest(manifest), digest(classes)
    receipt.update(verilator_input_sha256=actual, verilator_manifest_sha256=manifest_sha256,
                   classes_sha256=classes_sha256, verilator_command_binding=binding)
    cxx_quoted = shlex.quote(str(cxx))
    step("compile", [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                     f"CXX={cxx_quoted}", f"LINK={cxx_quoted}"], cwd=obj)
    if any(path.suffix in (".gch", ".pch") for path in obj.rglob("*")):
        raise GateError("unexpected_pch", "focused compile produced a precompiled header")
    binary = obj / f"V{TOP}"
    binary_sha = digest(binary)
    result = counters(step("simulate", [binary], timeout=SIM_SECONDS))
    if receipt["steps"]["simulate"]["log_sha256"] != NATIVE_STDOUT_SHA256:
        raise GateError("changed_native_transcript", "literal gzip read-ahead store transcript changed")
    phase[0] = "postflight"
    sample()
    if (fingerprints(paths) != source_pins or fingerprints(tool_paths) != tool_pins or fingerprints(loaded) != actual
            or digest(manifest) != manifest_sha256 or digest(classes) != classes_sha256 or digest(binary) != binary_sha):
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
        "scope": "opt-in verified gzip read-ahead record to actual guarded full write and independent modeled readback; "
                 "no rollback, default route, global isolation, hardware persistence or full gzip claim",
        "bound_direct_source": BOUND_DIRECT_SOURCE,
        "guard_clients": 4,
        "modeled_phy_channels": 2,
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
    print(f"Gzip read-ahead store {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
