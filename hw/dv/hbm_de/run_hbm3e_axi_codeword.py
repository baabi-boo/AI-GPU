#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify AXI to a guarded and statically selected encoded memory aperture.

Run strict independent SECDED and symbol-format models against the same
directed AXI bench and separately modeled encoded stores. The format handshake
is a provisioning declaration. This is not media detection, transcoding,
a stock top qualification, or a physical HBM/PHY measurement.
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
HBM = Path("hw/rtl/hbm3e")
TARGET = "hbm3e_axi_codeword"
TOP = "tb_hbm3e_axi_codeword_top"
CPP = DV / "tb_hbm3e_axi_codeword.cpp"
RUNNER = DV / ("run_" + TARGET + ".py")
PRODUCT = HBM / "VX_hbm3e_axi_codeword_top.sv"
TEST_TOP = DV / (TOP + ".sv")
COMMON = (
    *(HBM / f"VX_hbm3e_{name}.sv" for name in ("scheduler", "codeword_port", "codeword_channel",
                                             "codeword_array", "beat_guard", "codeword_guarded_top",
                                             "axi", "axi_guarded")),
    PRODUCT, TEST_TOP,
)
MODES = {"default_secded": (0, HBM / "VX_hbm3e_secded.sv"),
         "explicit_symbol": (1, HBM / "VX_hbm3e_symbol_ecc.sv")}
RTL_PROJECTIONS = {
    "default_secded": "f619673cc2ba7072856f3060aa5ef277e3d4b7b4ae68dec932a13521ce3cfcdd",
    "explicit_symbol": "d0754091c6452dfeab2a5520d9ac15fb8573e68a20a74bf36a33722560bb994d",
}
FROZEN_SHA256 = "d67d0b2b34fa5e81b9357f8f25ad5ede1775819e37ff15c0942c41da753108c6"
SOURCE_RTL_SHA256 = "389100530670febde04bae6ff85c2b7409b812bb2bb219faf66de09c4a03cab6"
FROZEN_PINS = {
    "hw/rtl/hbm3e/VX_hbm3e_axi.sv": "32719b8d9a1e4f7a5ca25e8d544a04fb395edd0c716580b971da5f2a89480626",
    "hw/rtl/hbm3e/VX_hbm3e_axi_guarded.sv": "d27524b37f042db21f6200e520277b6cd9f140629866c682c0c39aefdfedfab2",
    "hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv": "696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e",
    "hw/rtl/hbm3e/VX_hbm3e_codeword_array.sv": "7c9dab86f45ab776265ce525912a19a8f3ba25a89390bbacf6ebedbcd55909c9",
    "hw/rtl/hbm3e/VX_hbm3e_codeword_channel.sv": "10670caa0e67e16a651b3e5899df5811e24e02650cedfce1eeb1badd35088093",
    "hw/rtl/hbm3e/VX_hbm3e_codeword_guarded_top.sv": "f5fba4cadaede35b99304e9c1e7e105b317dbcc4f3fdf2c5261846840e84a1bf",
    "hw/rtl/hbm3e/VX_hbm3e_codeword_port.sv": "7f84930fc919305c3b15d7fe379473285612f9692c00fdb4aa6d3084ca451173",
    "hw/rtl/hbm3e/VX_hbm3e_scheduler.sv": "3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68",
    "hw/rtl/hbm3e/VX_hbm3e_secded.sv": "fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024",
    "hw/rtl/hbm3e/VX_hbm3e_symbol_ecc.sv": "a7109a56706c9704bc4ffe8221fe6cbb7af52d2e3093d91a9d2751f29e65f699",
}
NEW_PINS = {
    "hw/dv/hbm_de/tb_hbm3e_axi_codeword.cpp": "2b03f0824888d3e9f85e367a286d4b54bce6f1136f26526937e2501d389a98aa",
    "hw/dv/hbm_de/tb_hbm3e_axi_codeword_top.sv": "17b47befb2edd136a0c5a93635a7a454b1dc61847f3379ca50958d3980f8a25d",
    "hw/rtl/hbm3e/VX_hbm3e_axi_codeword_top.sv": "427577865bc1390bf2c94fab6fa6eac33e51a4d5ab2eef7dde7b8da254d3ed5b",
}
TOOL_SHA256 = {
    "verilator/bin/verilator_bin": "40a25f2221a514b53ccf4f1ca459f3b9f3060cb0bafd1d8b8f41016664c90586",
    "verilator/share/verilator/include/verilated_std.sv": "1872ad8e8a22c658b652850ef2557669a1b7909684089691d5447cbf4bbacf94",
    "verilator/share/verilator/include/verilated_std_waiver.vlt": "1f277392ff57efb247d3727265e162eed0459d068757bca49d743105916b7ce8",
}

# Each complete line must match the independently measured format-specific
# model; the caller cannot choose a label, skip one mode, or skip a witness.
EXPECTED = {
    "default_secded": ("PASS hbm3e_axi_codeword_secded", {
        "checks": 3622,
        "cycles": 483,
        "format": 0,
        "resets": 4,
        "declarations": 4,
        "mounts": 2,
        "rejects": 2,
        "unbound_offers": 27,
        "rejected_offers": 16,
        "rebind_offers": 261,
        "aw": 3,
        "w": 4,
        "b": 3,
        "ar": 4,
        "r": 7,
        "b_ok": 2,
        "b_error": 1,
        "r_ok": 5,
        "r_error": 2,
        "guard_reads": 7,
        "guard_writes": 4,
        "guard_results": 11,
        "guard_errors": 3,
        "read_corrected": 1,
        "rmw_corrected": 1,
        "native_reads": 11,
        "native_writes": 3,
        "phy_reads": 11,
        "phy_writes": 3,
        "phy_returns": 14,
        "phy_errors": 1,
        "lane0_read": 6,
        "lane1_read": 5,
        "lane0_write": 1,
        "lane1_write": 2,
        "pair_returns": 4,
        "blocked_rmw": 1,
        "write_hold": 31,
        "corrected_write_hold": 13,
        "b_hold": 24,
        "r_hold": 42,
    }),
    "explicit_symbol": ("PASS hbm3e_axi_codeword_symbol", {
        "checks": 7290,
        "cycles": 1088,
        "format": 1,
        "resets": 4,
        "declarations": 4,
        "mounts": 2,
        "rejects": 2,
        "unbound_offers": 27,
        "rejected_offers": 16,
        "rebind_offers": 653,
        "aw": 3,
        "w": 4,
        "b": 3,
        "ar": 4,
        "r": 7,
        "b_ok": 2,
        "b_error": 1,
        "r_ok": 5,
        "r_error": 2,
        "guard_reads": 7,
        "guard_writes": 4,
        "guard_results": 11,
        "guard_errors": 3,
        "read_corrected": 1,
        "rmw_corrected": 1,
        "native_reads": 11,
        "native_writes": 3,
        "phy_reads": 11,
        "phy_writes": 3,
        "phy_returns": 14,
        "phy_errors": 1,
        "lane0_read": 6,
        "lane1_read": 5,
        "lane0_write": 2,
        "lane1_write": 1,
        "pair_returns": 4,
        "blocked_rmw": 1,
        "write_hold": 31,
        "corrected_write_hold": 13,
        "b_hold": 24,
        "r_hold": 42,
    }),
}
MAX_CYCLES = 12000
VERILATOR_VERSION = "5.050"
DIAGNOSTIC = re.compile(r"(?im)^[ \t]*%|\b(?:warning|error|fatal(?: error)?)\s*:")
FLOOR = 10 << 30
START = FLOOR + (256 << 20)
ABORT = FLOOR + (128 << 20)
CAP = 128 << 20
POLL_SECONDS = 0.2
STEP_SECONDS = 180
SIM_SECONDS = 60


class GateError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fingerprints(paths):
    return {label: digest(path) for label, path in paths.items()}


def manifest_digest(values):
    return hashlib.sha256("".join(f"{name}\t{sha}\n" for name, sha
                                  in sorted(values.items())).encode("ascii")).hexdigest()


def counters(mode, transcript):
    marker, expected = EXPECTED[mode]
    grammar = re.escape(marker) + "".join(f" {key}=(0|[1-9][0-9]*)" for key in expected) + r"\n"
    match = re.fullmatch(grammar, transcript)
    if not match:
        raise GateError("invalid_result_record", f"{mode} must emit one complete uncontradicted result line")
    values = dict(zip(expected, map(int, match.groups())))
    if not (values["checks"] > 0 and 0 < values["cycles"] < MAX_CYCLES):
        raise GateError("invalid_trajectory", f"{mode} exceeded the bound or checked no observations")
    if values != expected:
        raise GateError("invalid_workload_counts", f"{mode} changed measured format, handshake, or error witnesses")
    return values


def rejected_parser_controls():
    positive = {mode: prefix + "".join(f" {k}={v}" for k, v in values.items()) + "\n"
                for mode, (prefix, values) in EXPECTED.items()}
    result = {}
    for mode, good in positive.items():
        counters(mode, good)
        _, values = EXPECTED[mode]
        others = [record for different, record in positive.items() if different != mode]
        bad = [
            "", good + good, good.rstrip("\n"), good + "FAIL after model result\n",
            good + "CHECKS_FAILED=1\n", good + "SVA_FAILURES=1\n", good + "Assertion failed\n",
            good.replace("PASS ", "PASS other_", 1), *others,
            good.replace(f" checks={values['checks']}", " checks=0", 1),
            good.replace(f" cycles={values['cycles']}", f" cycles={MAX_CYCLES}", 1),
            *(good.replace(f" {key}={n}", f" {key}={n + 1}", 1) for key, n in values.items()),
        ]
        for record in bad:
            try:
                counters(mode, record)
            except GateError:
                continue
            raise GateError("result_control_failed", f"{mode} accepted a wrong-mode or contradictory result")
        result[mode] = len(bad)
    return result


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



def selected_inputs(manifest, cwd, rtl_expected):
    rtl = {ROOT / path: "source/" + path for path in rtl_expected}
    # The standard SV, built-in waiver file, and backend are pinned. Do not
    # permit an older/newer tool, an extra checkout input, or the opposite ECC
    # leaf even if a loose include path could find it.
    tool_labels = {Path(label).name: label for label in TOOL_SHA256}
    selected = {}
    seen = set()
    for row in manifest.read_text(encoding="utf-8", errors="strict").splitlines():
        if not row.startswith("S "):
            continue
        parsed = shlex.split(row)
        if len(parsed) < 3 or parsed[0] != "S":
            raise GateError("invalid_verilator_manifest", "malformed Verilator source input record")
        path = (cwd / parsed[-1]).resolve(strict=True)
        if not path.is_file() or path in seen:
            raise GateError("invalid_verilator_manifest", "duplicate or non-file elaboration input")
        seen.add(path)
        if path in rtl:
            label = rtl[path]
        elif path.name in tool_labels and not path.is_relative_to(ROOT) and not path.is_relative_to(cwd):
            label = tool_labels[path.name]
        else:
            raise GateError("unlisted_verilator_input", "unexpected source or tool input for this static format")
        if label in selected:
            raise GateError("invalid_verilator_manifest", "duplicate logical source input")
        selected[label] = path
    expected = {"source/" + name: sha for name, sha in rtl_expected.items()}
    expected.update(TOOL_SHA256)
    if len(expected) != 14 or fingerprints(selected) != expected:
        raise GateError("mode_manifest_drift", "not exactly the selected 11 RTL inputs and 3 pinned tool inputs")
    return selected, expected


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
                 "OBJCACHE", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH"):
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
    all_pins = {**FROZEN_PINS, **NEW_PINS}
    rtl_pins = {path: sha for path, sha in all_pins.items() if path.endswith(".sv")}
    if (len(FROZEN_PINS) != 10 or set(NEW_PINS) != {str(PRODUCT), str(TEST_TOP), str(CPP)}
            or set(FROZEN_PINS) & set(NEW_PINS) or len(all_pins) != 13
            or set(rtl_pins) != {str(path) for path in (*COMMON, *(leaf for _, leaf in MODES.values()))}
            or manifest_digest(FROZEN_PINS) != FROZEN_SHA256 or manifest_digest(rtl_pins) != SOURCE_RTL_SHA256):
        raise GateError("invalid_source_scope", "unexpected production, fixture, or tool manifest scope")
    if set(EXPECTED) != set(MODES):
        raise GateError("unsealed_result_contract", "both measured modes are required")
    source_paths = {name: ROOT / name for name in (*all_pins, str(RUNNER))}
    if any(path.resolve(strict=True) != path or not path.is_file() for path in source_paths.values()):
        raise GateError("unsealed_source_path", "verification inputs must be direct checkout files")
    sources = fingerprints(source_paths)
    if len(sources) != 14 or any(sources[name] != pin for name, pin in all_pins.items()):
        raise GateError("source_drift", "a published or released codeword verification input differs")

    verilator, make, cxx = (executable(name) for name in (args.verilator, args.make, "c++"))
    tool_paths = {"verilator_launcher": verilator, "make": make, "cxx": cxx}
    tools = fingerprints(tool_paths)
    receipt.update(source_sha256=sources, frozen_dependency_sha256=FROZEN_SHA256, rtl_union_sha256=SOURCE_RTL_SHA256,
                   tool_launcher_sha256=tools, rejected_parser_controls=rejected_parser_controls())
    version = step("verilator.version", [verilator, "--version"], timeout=10)
    if re.match(r"^Verilator 5\.050(?=\s|$)", version) is None:
        raise GateError("verilator_version", "this gate requires the pinned Verilator 5.050")
    receipt["verilator_version"] = VERILATOR_VERSION

    seals = {}
    cxx_cmd = shlex.quote(str(cxx))
    for name, (format_id, leaf) in MODES.items():
        phase[0] = "inputs." + name
        ordered = (leaf, *COMMON)
        rtl_expected = {str(path): rtl_pins[str(path)] for path in ordered}
        if len(rtl_expected) != 11 or manifest_digest(rtl_expected) != RTL_PROJECTIONS[name]:
            raise GateError("mode_rtl_scope", "selected static ECC source cohort drifted")
        rtl_args = [ROOT / path for path in ordered]
        base = [verilator, "-Wall", "--assert", "-DASSERTIONS", "--top-module", TOP, f"-GECC_FORMAT={format_id}"]
        step(f"lint.{name}", [*base, "--lint-only", "--Mdir", out / f"lint.{name}", *rtl_args])
        obj = out / f"{name}.obj"
        step(f"translate.{name}", [*base, "--cc", "--exe", "--output-split", "0", "--Mdir", obj,
                                   "-CFLAGS", f"-std=c++20 -DAXI_CODEWORD_FORMAT={format_id}", *rtl_args, ROOT / CPP])
        phase[0] = "elaboration_manifest." + name
        manifest = obj / f"V{TOP}__verFiles.dat"
        classes = obj / f"V{TOP}_classes.mk"
        if re.search(r"^VM_PARALLEL_BUILDS = 0$", classes.read_text(encoding="utf-8"), re.MULTILINE) is None:
            raise GateError("parallel_or_pch_build", "generated build did not disable split/PCH compilation")
        loaded, loaded_pins = selected_inputs(manifest, out, rtl_expected)
        effective = (digest(manifest), digest(classes))
        step(f"compile.{name}", [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                                  f"CXX={cxx_cmd}", f"LINK={cxx_cmd}"], cwd=obj)
        if any(path.suffix in (".gch", ".pch") for path in obj.rglob("*")):
            raise GateError("unexpected_pch", "focused compile produced a precompiled header")
        binary = obj / f"V{TOP}"
        executable_sha = digest(binary)
        result = counters(name, step(f"simulate.{name}", [binary], timeout=SIM_SECONDS))
        seals[name] = (loaded, loaded_pins, manifest, classes, effective, binary, executable_sha)
        receipt["cases"][name] = {
            "ecc_format": format_id, "selected_leaf": str(leaf), "counts": result,
            "rtl_source_sha256": RTL_PROJECTIONS[name], "verilator_input_sha256": loaded_pins,
            "verilator_manifest_sha256": effective[0], "classes_sha256": effective[1],
            "binary_sha256": executable_sha, "strict_diagnostics": True,
        }

    phase[0] = "postflight"
    sample()
    if fingerprints(source_paths) != sources or fingerprints(tool_paths) != tools:
        raise GateError("verification_inputs_changed", "a repository input or tool launcher changed")
    if len({entry[-1] for entry in seals.values()}) != 2:
        raise GateError("identical_format_models", "both formats unexpectedly used the same compiled model")
    for loaded, loaded_pins, manifest, classes, effective, binary, executable_sha in seals.values():
        if (fingerprints(loaded) != loaded_pins or (digest(manifest), digest(classes)) != effective
                or digest(binary) != executable_sha):
            raise GateError("mode_seal_changed", "an elaborated source, class manifest, or binary changed")
    receipt["assertions_enabled"] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True, help="New or empty evidence directory outside checkout")
    parser.add_argument("--verilator", default="verilator", help="Project-pinned Verilator 5.050")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        parser.error("--out-dir must be outside checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    receipt = {
        "schema_version": 1,
        "scope": "opt-in AXI through the shared guard and two static encoded-model banks; "
                 "no automatic format detection/conversion, default replacement, mapped, or physical qualification",
        "assertion_flags": ["--assert", "-DASSERTIONS"],
        "storage": {
            "free_floor_bytes": FLOOR, "required_initial_free_bytes": START, "sampled_abort_bytes": ABORT,
            "artifact_cap_bytes": CAP, "sample_interval_seconds": POLL_SECONDS,
        },
        "steps": {},
        "cases": {},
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
    print(f"HBM AXI codeword {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
