#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify one fixed-header RFC1952 gzip member over the unchanged raw decoder."""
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
DE = Path("hw/rtl/de")
TARGET = "de_gzip"
TOP = "tb_de_gzip_top"
PRODUCT = DE / "VX_de_gzip.sv"
BENCH_RTL = DV / (TOP + ".sv")
CPP = DV / "tb_de_gzip.cpp"
RUNNER = DV / "run_de_gzip.py"
RTL = (
    DE / "VX_de_lz_parser.sv", DE / "VX_de_deflate_parser.sv", DE / "VX_de_top.sv",
    PRODUCT, BENCH_RTL,
)
FROZEN_SHA256 = '30257279fc9323596a3da80520f1bc2527f6a31689168d6ec1fbef4e6d94517a'
RTL_SHA256 = '2eb4468965c2c13f4e6c708e7a701a44078902d23d612cf5450a065ca3edb3b8'
FROZEN_PINS = {
    'hw/rtl/de/VX_de_deflate_parser.sv': 'fb25c85c5e7c1f9c50a919cf47d001ffa728a61314389efb936d07a555b95803',
    'hw/rtl/de/VX_de_lz_parser.sv': 'a4fa637435542e1b1516b28432d6a723c100d95d6d24fc9c4d16b12470285066',
    'hw/rtl/de/VX_de_top.sv': 'bb3efb060dd2549f401b7fb19e3fe155b5a8109cc15e2765e39fa6f117cca2f3',
}
NEW_PINS = {
    'hw/rtl/de/VX_de_gzip.sv': '9fef3505990934a0e34f661be1f5b92356eaa47e5b226e928925a564e0c1cffe',
    'hw/dv/hbm_de/tb_de_gzip_top.sv': '622eaad6315b5d0f57b8acdbc1f89a6e0779f80e707f7c2fabaf2518d7658bb9',
    'hw/dv/hbm_de/tb_de_gzip.cpp': 'd4fedb2a86e9a2e4b2497b804d964d97ceecba95eed3848b7dec270b6b418346',
}
VERILATOR_TOOL_SHA256 = {
    "verilator/bin/verilator_bin": "40a25f2221a514b53ccf4f1ca459f3b9f3060cb0bafd1d8b8f41016664c90586",
    "verilator/share/verilator/include/verilated_std.sv": "1872ad8e8a22c658b652850ef2557669a1b7909684089691d5447cbf4bbacf94",
    "verilator/share/verilator/include/verilated_std_waiver.vlt": "1f277392ff57efb247d3727265e162eed0459d068757bca49d743105916b7ce8",
}
LIBZ_VERSION = "1.3.1"
LIBZ_SONAME = "libz.so.1"
LIBZ_INPUT_SHA256 = {
    "zlib.h": "55190843e28bfeb23d0fc1afb7d067f4443462b42ad81515cc80872da71c95bf",
    "zconf.h": "44e543ff4514c7a9a01d648019c2c9a81d1105cbfa3c77f1faf6cd86eafa8abd",
    "libz.so.1": "6c13931760210e8b391b63a337dfe4071346c4ad6e3827694edb7b6989bb16dd",
}
ZLIB_DSO = re.compile(r"^[ \t]*libz\.so\.1[ \t]+=>[ \t]+(/[^\r\n]+?)[ \t]+\([0-9a-fxA-F]+\)[ \t]*$", re.MULTILINE)
DIAGNOSTIC = re.compile(r"(?im)^[ \t]*%|\b(?:warning|error|fatal(?: error)?)\s*:")
VERILATOR_VERSION = "5.050"
FLOOR = 10 << 30
START = FLOOR + (256 << 20)
ABORT = FLOOR + (128 << 20)
CAP = 128 << 20
POLL_SECONDS = 0.2
STEP_SECONDS = 180
SIM_SECONDS = 60
MAX_CYCLES = 120000

# Actual directed trajectory from the strict native trial.
COUNTS = {
    'checks': 27864,
    'cycles': 3831,
    'jobs': 19,
    'results': 19,
    'queued_launches': 18,
    'ok': 5,
    'bad_length': 2,
    'bad_header': 3,
    'unsupported': 1,
    'raw_error': 5,
    'bad_crc': 2,
    'bad_isize': 1,
    'member_bytes': 875,
    'raw_commands': 13,
    'raw_bytes': 542,
    'trailer_bytes': 104,
    'raw_returns': 13,
    'raw_ok': 8,
    'raw_format': 2,
    'raw_size': 3,
    'provisional': 511,
    'ok_bytes': 128,
    'rejected_bytes': 383,
    'last_bytes': 7,
    'crc_only_bytes': 64,
    'isize_only_bytes': 64,
    'both_error_bytes': 64,
    'truncated_bytes': 63,
    'trailing_bytes': 64,
    'out_stall': 455,
    'held_last': 21,
    'held_last_with_trailer_done': 10,
    'raw_wait_tail': 9,
    'rsp_hold': 114,
}
PREFIX = "PASS de_gzip"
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
        raise GateError("invalid_record", "expected one complete, uncontradicted gzip verification result")
    values = dict(zip(COUNTS, map(int, match.groups())))
    if not (values["checks"] > 0 and 0 < values["cycles"] < MAX_CYCLES):
        raise GateError("invalid_trajectory", "invalid or out-of-bounds gzip trajectory")
    if values != COUNTS:
        raise GateError("invalid_directed_counts", "a measured framed/raw transfer, error or stall witness changed")
    return values


def reject_result_controls():
    good = PREFIX + "".join(f" {k}={v}" for k, v in COUNTS.items()) + "\n"
    counters(good)
    invalid = [
        "", good + good, good.rstrip("\n"), good + "FAIL de_gzip\n",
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
        raise GateError("result_control_failed", "gzip result parser accepted a contradictory or altered transcript")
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




def parse_manifest(manifest, cwd, expected_rtl):
    lookup = {ROOT / name: "source/" + name for name in expected_rtl}
    tool_labels = {Path(name).name: name for name in VERILATOR_TOOL_SHA256}
    loaded, paths_seen = {}, set()
    for row in manifest.read_text(encoding="utf-8", errors="strict").splitlines():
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
    if len(expected) != 8 or fingerprints(loaded) != expected:
        raise GateError("manifest_drift", "expected exactly five RTL and three pinned Verilator tool inputs")
    return loaded, expected


def absolute_directory(text):
    if re.fullmatch(r"/[^\r\n\x00]*\n", text) is None:
        raise GateError("invalid_pkg_config_path", "pkg-config did not report exactly one absolute directory")
    path = Path(text.rstrip("\n")).resolve(strict=True)
    if not path.is_dir():
        raise GateError("invalid_pkg_config_path", "pkg-config directory is not present")
    return path


def reference_headers(transcript, includedir):
    # GCC and Clang -M use a Make target and backslash-newline continuations.
    # The probe is preprocessor-only and uses this run's clean bench compiler.
    flat = transcript.replace("\\\n", " ")
    prefix = "zlib_headers:"
    if not flat.startswith(prefix) or len(flat.splitlines()) != 1:
        raise GateError("invalid_header_probe", "unrecognized C++ preprocessor dependency record")
    paths = [Path(name).resolve(strict=True) for name in shlex.split(flat[len(prefix):])]
    headers = {}
    for name in ("zlib.h", "zconf.h"):
        selected = [path for path in paths if path.name == name]
        if len(selected) != 1 or selected[0] != (includedir / name).resolve(strict=True):
            raise GateError("zlib_header_selection", f"the compiler did not select the installed {name}")
        headers[name] = selected[0]
    return headers


def resolved_libz(transcript):
    paths = ZLIB_DSO.findall(transcript)
    if len(paths) != 1 or re.search(r"(?m)=>[ \t]+not found(?:[ \t]*$)", transcript):
        raise GateError("zlib_runtime_resolution", "expected one resolved dynamic libz.so.1 and no missing DSO")
    path = Path(paths[0]).resolve(strict=True)
    if not path.is_file():
        raise GateError("zlib_runtime_resolution", "the linked libz could not be read")
    return path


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
                 "C_INCLUDE_PATH", "LIBRARY_PATH", "PKG_CONFIG_PATH", "PKG_CONFIG_LIBDIR", "PKG_CONFIG_SYSROOT_DIR",
                 "LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT"):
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
    if (len(FROZEN_PINS) != 3 or set(NEW_PINS) != {str(PRODUCT), str(BENCH_RTL), str(CPP)}
            or len(combined) != 6 or len(expected_rtl) != 5 or len(VERILATOR_TOOL_SHA256) != 3
            or manifest_sha(FROZEN_PINS) != FROZEN_SHA256 or manifest_sha(expected_rtl) != RTL_SHA256):
        raise GateError("invalid_source_scope", "gzip gate source projection is not the measured one")
    paths = {name: ROOT / name for name in (*combined, str(RUNNER))}
    if any(path.resolve(strict=True) != path or not path.is_file() for path in paths.values()):
        raise GateError("unsealed_source_path", "source inputs must be direct checkout files")
    source_pins = fingerprints(paths)
    if len(source_pins) != 7 or any(source_pins[k] != v for k, v in combined.items()):
        raise GateError("source_drift", "a measured or published gzip source changed")
    receipt.update(source_sha256=source_pins, frozen_dependency_sha256=FROZEN_SHA256, rtl_source_sha256=RTL_SHA256,
                   rejected_parser_controls=reject_result_controls())

    verilator, make, cxx, pkg_config, ldd = (executable(name) for name in
                                            (args.verilator, args.make, "c++", "pkg-config", "ldd"))
    tool_paths = {"verilator_launcher": verilator, "make": make, "cxx": cxx, "pkg_config": pkg_config, "ldd": ldd}
    tool_pins = fingerprints(tool_paths)
    receipt["tool_launcher_sha256"] = tool_pins
    version = step("verilator.version", [verilator, "--version"], timeout=10)
    if re.match(r"^Verilator 5\.050(?=\s|$)", version) is None:
        raise GateError("verilator_version", "the gate requires the pinned Verilator 5.050")
    receipt["verilator_version"] = VERILATOR_VERSION

    libz_pc_version = step("libz.pkg_version", [pkg_config, "--modversion", "zlib"], timeout=10).strip()
    if libz_pc_version != LIBZ_VERSION:
        raise GateError("zlib_pkg_version", "independent libz pkg-config version must be 1.3.1")
    include_dir = absolute_directory(step("libz.includedir", [pkg_config, "--variable=includedir", "zlib"], timeout=10))
    lib_dir = absolute_directory(step("libz.libdir", [pkg_config, "--variable=libdir", "zlib"], timeout=10))
    probe = out / "zlib_headers.cpp"
    probe.write_text("#include <zlib.h>\n", encoding="ascii")
    header_deps = step("libz.header_deps", [cxx, "-std=c++17", "-M", "-MT", "zlib_headers", probe], timeout=10)
    libz_paths = reference_headers(header_deps, include_dir)
    libz_paths[LIBZ_SONAME] = (lib_dir / LIBZ_SONAME).resolve(strict=True)
    if fingerprints(libz_paths) != LIBZ_INPUT_SHA256:
        raise GateError("zlib_input_drift", "compiler-selected zlib headers or installed library differ from measured bytes")

    common = [verilator, "--assert", "-DASSERTIONS", "-Wall", "--top-module", TOP]
    rtl_args = [ROOT / path for path in RTL]
    step("lint", [*common, "--lint-only", "--Mdir", out / "lint", *rtl_args])
    obj = out / "obj"
    step("translate", [*common, "--cc", "--exe", "--output-split", "0", "--Mdir", obj,
                       "-CFLAGS", "-std=c++17", "-LDFLAGS", "-lz", *rtl_args, ROOT / CPP])
    phase[0] = "elaboration_manifest"
    manifest = obj / f"V{TOP}__verFiles.dat"
    classes = obj / f"V{TOP}_classes.mk"
    if re.search(r"^VM_PARALLEL_BUILDS = 0$", classes.read_text(encoding="utf-8"), re.MULTILINE) is None:
        raise GateError("parallel_or_pch_build", "generated build did not disable split/PCH compilation")
    loaded, actual = parse_manifest(manifest, out, expected_rtl)
    records = [row for row in manifest.read_text(encoding="utf-8").splitlines() if row.startswith("C ")]
    if len(records) != 1:
        raise GateError("invocation_binding", "missing sole actual translation command")
    shell_words = shlex.split(records[0])
    if len(shell_words) != 2 or shell_words[0] != "C":
        raise GateError("invocation_binding", "malformed actual translation command")
    argv = shlex.split(shell_words[1])
    top_flags = [i for i,a in enumerate(argv) if a.split("=",1)[0] in ("--top-module","-top-module")]
    if (len(top_flags) != 1 or argv[top_flags[0]:top_flags[0]+2] != ["--top-module",TOP]
            or any(a.lstrip("-").split("=",1)[0] == "prefix" for a in argv)
            or argv.count("--assert") != 1 or argv.count("-DASSERTIONS") != 1
            or [a for a in argv if a.endswith((".cpp",".cc",".cxx"))] != [str(ROOT / CPP)]
            or argv[-1] != str(ROOT / CPP)
            or argv.count("-LDFLAGS") != 1 or argv[argv.index("-LDFLAGS")+1] != "-lz"):
        raise GateError("invocation_binding", "actual HDL top, C++ fixture or independent libz binding changed")
    receipt["verilator_command_binding"] = {"hdl_top":TOP,"cpp_fixture":CPP.as_posix(),
                                             "explicit_prefix":False,"libz_link_flag":"-lz"}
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
    report = step("libz.runtime_ldd", [ldd, binary], timeout=10)
    loaded_libz = resolved_libz(report)
    if loaded_libz != libz_paths[LIBZ_SONAME] or digest(loaded_libz) != LIBZ_INPUT_SHA256[LIBZ_SONAME]:
        raise GateError("unmatched_runtime_library", "the binary did not resolve the measured libz.so.1")
    simulated = step("simulate", [binary], timeout=SIM_SECONDS)
    result = counters(simulated)
    if hashlib.sha256(simulated.encode("utf-8")).hexdigest() != "ff67e681c686108a16c3def581f67d29992d89647c72bc5415c82306d5b982c9":
        raise GateError("raw_stdout_drift", "exact verified native stdout changed")
    phase[0] = "postflight"
    sample()
    if (fingerprints(paths) != source_pins or fingerprints(tool_paths) != tool_pins or fingerprints(loaded) != actual
            or fingerprints(libz_paths) != LIBZ_INPUT_SHA256 or digest(manifest) != manifest_sha256
            or digest(classes) != classes_sha256 or digest(binary) != binary_sha):
        raise GateError("input_drift", "a measured input, manifest, library, or binary changed")
    receipt.update(counts=result, binary_sha256=binary_sha, assertions_enabled=True, zlib={
        "pkg_config_version": libz_pc_version,
        "benchmark_compile_and_runtime_version": LIBZ_VERSION,
        "dynamic_soname": LIBZ_SONAME,
        "input_sha256": LIBZ_INPUT_SHA256,
    })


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
        "scope": "opt-in RFC 1952 fixed-header single gzip member and unchanged raw DE, finite libz cross-checked corpus; "
                 "no default integration, physical timing, or complete mapped implementation claim",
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
    print(f"DE gzip {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
