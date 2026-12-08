#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify one-shot whole-beat boot provisioning through the unchanged native guarded HBM controller."""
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


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DV = Path("hw/dv/hbm_de")
RTL = Path("hw/rtl")
DXA = RTL / "dxa/v2"
TARGET = "hbm3e_guarded_boot_provisioner"
TOP = "tb_" + TARGET + "_top"
CPP = DV / ("tb_" + TARGET + ".cpp")
RUNNER = DV / ("run_" + TARGET + ".py")
SERVICE = RTL / "hbm3e/VX_hbm3e_guarded_boot_provisioner.sv"
TOP_FILE = DV / (TOP + ".sv")
PARTS = (
    RTL / "VX_gpu_pkg.sv",
    *(RTL / "hbm3e" / ("VX_hbm3e_" + n + ".sv") for n in ("scheduler", "secded", "controller", "beat_guard", "guarded_top")),
    SERVICE, TOP_FILE,
)
INCLUDES = (RTL, *(RTL / n for n in ("libs", "interfaces", "mem", "vm", "cache", "fpu", "core", "dxa", "dxa/v2")))
CONFIG_FLAGS = ("-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64", "-DVX_CFG_EXT_F_DISABLE", "-DVX_CFG_EXT_D_DISABLE", "-DVX_CFG_EXT_DXA_ENABLE")
ASSERTION_ARGS = ("--assert", "-DASSERTIONS")
VERSION = "5.050"
FLOOR = 10 << 30
START = FLOOR + (256 << 20)
ABORT = FLOOR + (128 << 20)
CAP = 128 << 20
POLL_SECONDS = 0.2
STEP_SECONDS = 200
SIM_SECONDS = 60
MAX_CYCLES = 30000
FROZEN_PINS = {
    'VX_config.toml': 'a1c49de52a0373b5f74706528d46bea1181c54f7769dd03994e033c7ddd710bf',
    'VX_types.toml': 'f8eb0b3343f66ebe0a3c9030c8c9150c13638e7c23744b00b2fcf8ce005d5f23',
    'ci/gen_config.py': 'b710a1b80c89d327adf079e61aec9f5d4f950d89342b633b6b00871e50abe165',
    'hw/rtl/VX_define.vh': '15b07896d0efee1253a969efa4444cd9d2159b107cc4149258ce37a08c39e0bd',
    'hw/rtl/VX_gpu_pkg.sv': 'b6e26da12236279ca4c3a3b158df149045ad3b4cb93ea5facb21f1a4e019d202',
    'hw/rtl/VX_platform.vh': '0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e',
    'hw/rtl/VX_scope.vh': '14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008',
    'hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv': '696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e',
    'hw/rtl/hbm3e/VX_hbm3e_controller.sv': '3362bed3e9e1364df63906ff096e109022154f2568e9af580cbcb8255575409b',
    'hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv': 'e32ab05d3e89b1b08c6190ca743fdc8f64ff43b4384ed2bc73801299f5af4226',
    'hw/rtl/hbm3e/VX_hbm3e_scheduler.sv': '3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68',
    'hw/rtl/hbm3e/VX_hbm3e_secded.sv': 'fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024',
}
NEW_PINS = {
    'hw/dv/hbm_de/tb_hbm3e_guarded_boot_provisioner.cpp': '127e95035fb75b50ca18f8d50e2a20f91a3a6a3a109fb6741e29bd6671bbf535',
    'hw/dv/hbm_de/tb_hbm3e_guarded_boot_provisioner_top.sv': 'f6c71e1391842d2b339845d7474440a9dabaa544f470bc42ba32dabce8262212',
    'hw/rtl/hbm3e/VX_hbm3e_guarded_boot_provisioner.sv': 'f005fd772f19b17aeb33ccb9c01a874214d3aa255c21cb0e67ab03d4146f6ba8',
}
FROZEN_SHA256 = '61507755eecd863da751918898ad843379ec35797e7f402eb030544e60097692'
RTL_SHA256 = '84d5fd9e3f452466eeaf547c5fdba06d9f73aa5944d333cfe50b8cdf42627f79'
CONFIGURED_HEADER_SHA256 = {
    'VX_config.vh': 'ae0d0729b61e6cdb1520cf3eb571329867f73b545f0b5920ae1813ff01a75ca5',
    'VX_types.vh': '1896f4b7c3872b40bd0f953e0f200ffa143da631f49150399ca098cc7f5cb120',
}
TOOL_MANIFEST_SHA256 = {
    'tool/verilator/bin/verilator_bin': '40a25f2221a514b53ccf4f1ca459f3b9f3060cb0bafd1d8b8f41016664c90586',
    'tool/verilator/share/verilator/include/verilated_std.sv': '1872ad8e8a22c658b652850ef2557669a1b7909684089691d5447cbf4bbacf94',
    'tool/verilator/share/verilator/include/verilated_std_waiver.vlt': '1f277392ff57efb247d3727265e162eed0459d068757bca49d743105916b7ce8',
}
STOCK_RECORDS = []
RESULT = {'checks': 12003, 'cycles': 1811, 'boots': 11, 'receipts': 11, 'mounts': 1, 'stream_accepts': 36, 'phy_writes': 34, 'phy_reads': 31, 'phy_errors': 2, 'rejected_corrected': 1, 'rejected_clean_mismatch': 1, 'guard_requests': 65, 'guard_returns': 65, 'native_requests': 65, 'native_returns': 65, 'extra_echoes': 2, 'transport_cuts': 3, 'held_guard_offer': 22, 'held_actual_media_echo': 30, 'held_stream': 1243, 'held_receipt': 77, 'refused_cold': 7, 'refused_zero': 7, 'refused_refill': 84}
SEALED_DIRECT_SOURCE = '7295608205acd9c4d47857b6c04c7a5a3dc1cebf'
SEALED_STDOUT_SHA256 = 'cb5c041eb031a2613de4fe39e85211e5e6f8b5e4d7a3aee9bbc60248ed95f86a'
DIAGNOSTIC = re.compile(r"(?im)^[ \t]*%|\b(?:warning|error|fatal(?: error)?)\s*:")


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
    return hashlib.sha256("".join(f"{path}\t{sha}\n" for path, sha
                                  in sorted(values.items())).encode("ascii")).hexdigest()


def check_stock_diagnostics(transcript):
    pattern = re.compile(r"^%Warning-([A-Z0-9_]+): (.+?):([1-9][0-9]*):([1-9][0-9]*): (.*)$")
    actual = []
    for line in transcript.splitlines():
        m = pattern.fullmatch(line)
        if m is None:
            if DIAGNOSTIC.search(line):
                raise GateError("unlisted_diagnostic", "unlisted Verilator diagnostic")
            continue
        code, name, row, col, message = m.groups()
        path = Path(name).resolve()
        if not path.is_file() or not path.is_relative_to(ROOT):
            raise GateError("unfrozen_warning_source", "warning outside frozen stock files")
        actual.append({"path": path.relative_to(ROOT).as_posix(), "code": code, "line": int(row),
                       "column": int(col), "message": message, "source_sha256": digest(path)})
    key = lambda record: json.dumps(record, sort_keys=True, separators=(",", ":"))
    if sorted(actual, key=key) != STOCK_RECORDS:
        raise GateError("changed_stock_policy", "exact measured inherited diagnostics differ")
    return STOCK_RECORDS


def reject_stock_controls(check, transcript):
    probes = (
        "%Warning-WIDTH: foreign.sv:1:1: unapproved warning\n",
        "foreign.cpp:1:1: warning: unapproved warning\n",
        "%Error: unapproved error\n",
        "%Fatal: unapproved fatal\n",
    )
    for probe in probes:
        try:
            check(transcript + probe)
        except RuntimeError:
            continue
        raise GateError("stock_control_failed", "accepted injected tool diagnostic")
    return ["unlisted_diagnostic", "compiler_warning", "verilator_error", "verilator_fatal"]


def digest_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def counters(transcript):
    grammar = re.escape(f"PASS {TARGET}") + "".join(
        f" {key}=(0|[1-9][0-9]*)" for key in RESULT
    ) + r"\n"
    match = re.fullmatch(grammar, transcript)
    if not match:
        raise GateError("invalid_result_record", "expected one complete guarded HBM boot provisioning result")
    actual = dict(zip(RESULT, map(int, match.groups())))
    if (actual != RESULT or digest_text(transcript) != SEALED_STDOUT_SHA256
            or not (actual["checks"] > 0 and 0 < actual["cycles"] < MAX_CYCLES)):
        raise GateError("trajectory_changed", "directed guarded HBM boot provisioning result changed")
    return actual


def reject_counter_controls():
    good = f"PASS {TARGET}" + "".join(f" {key}={value}" for key, value in RESULT.items()) + "\n"
    counters(good)
    bad = ["", good + good, good.rstrip("\n"), good + "FAIL after baseline\n",
           good + "CHECKS_FAILED=1\n", good + "SVA_FAILURES=1\n",
           good + "Assertion failed\n", good.replace(TARGET, TARGET + "_other", 1),
           *(good.replace(f" {key}={value}", f" {key}={value + 1}", 1)
             for key, value in RESULT.items())]
    for candidate in bad:
        try:
            counters(candidate)
        except GateError:
            continue
        raise GateError("counter_control_failed", "parser accepted a contradictory result")
    return len(bad)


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
            label = "configured/hw/" + configured_paths[path]
        elif path in checkout_rtl:
            label = "repository/" + path.relative_to(ROOT).as_posix()
        elif path.name in tool_labels and not path.is_relative_to(ROOT) and not path.is_relative_to(cwd):
            label = tool_labels[path.name]
        else:
            raise GateError("unlisted_elaboration_input", "untracked configured, checkout, or Verilator input")
        if label in loaded:
            raise GateError("invalid_verilator_manifest", "duplicate logical elaboration dependency")
        loaded[label] = path
    expected = {("repository/" + path.relative_to(ROOT).as_posix()): sha for path, sha in checkout_rtl.items()}
    expected.update({"configured/hw/" + key: value for key, value in CONFIGURED_HEADER_SHA256.items()})
    expected.update(TOOL_MANIFEST_SHA256)
    if len(expected) != 16 or fingerprints(loaded) != expected:
        raise GateError("verilator_input_drift", "not exactly the measured 11 checkout HDL, 2 configured headers, and 3 Verilator tool inputs")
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
            raise GateError("storage_envelope", f"{free} available raw bytes, {size} allocated bytes")

    sample(first=True)
    temporary, configured = out / "tmp", out / "configured"
    temporary.mkdir()
    configured.mkdir()
    env = dict(os.environ, TMPDIR=str(temporary), PYTHONDONTWRITEBYTECODE="1", LC_ALL="C", CCACHE_DISABLE="1", XLEN="64")
    for name in ("VERILATOR_BIN", "VERILATOR_ROOT", "MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES",
                 "OBJCACHE", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH",
                 "PYTHONPATH", "PYTHONHOME", "BASH_ENV", "ENV"):
        env.pop(name, None)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    check_stock = None

    def step(label, argv, cwd=out, timeout=STEP_SECONDS, accept_stock=False):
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
                        raise GateError("live_process_group", "tool subprocesses outlived the leader")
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
        transcript = log.read_bytes().decode("utf-8", errors="strict")
        if accept_stock:
            try:
                receipt["steps"][label]["stock_diagnostics"] = check_stock(transcript)
            except RuntimeError as error:
                raise GateError("unexpected_stock_diagnostics", str(error)) from error
        elif DIAGNOSTIC.search(transcript):
            raise GateError("unexpected_tool_diagnostic", f"{label} reported an unlisted diagnostic")
        return transcript

    phase[0] = "inputs"
    all_pins = {**FROZEN_PINS, **NEW_PINS}
    if (len(FROZEN_PINS) != 12 or len(NEW_PINS) != 3 or len(all_pins) != 15 or len(PARTS) != 8
            or set(FROZEN_PINS) & set(NEW_PINS) or set(NEW_PINS) != {str(SERVICE), str(TOP_FILE), str(CPP)}
            or not {str(p) for p in PARTS}.issubset(all_pins)
            or manifest_sha(FROZEN_PINS) != FROZEN_SHA256):
        raise GateError("invalid_source_scope", "invalid list of published or new service inputs")
    source_paths = {p: ROOT / p for p in (*all_pins, RUNNER.as_posix())}
    if any(p.resolve(strict=True) != p or not p.is_file() for p in source_paths.values()):
        raise GateError("unsealed_source_path", "inputs must be direct checkout files")
    sources = fingerprints(source_paths)
    if len(sources) != 16 or any(sources[p] != sha for p, sha in all_pins.items()):
        raise GateError("source_drift", "a published or released bench input differs from its sealed bytes")
    rtl_ledger = {name: sha for name, sha in all_pins.items() if Path(name).suffix in (".sv", ".vh")}
    if len(rtl_ledger) != 11 or manifest_sha(rtl_ledger) != RTL_SHA256:
        raise GateError("invalid_rtl_scope", "checkout Verilator input projection differs")
    checkout_rtl = {ROOT / name: sha for name, sha in rtl_ledger.items()}
    if any(FROZEN_PINS.get(rec["path"]) != rec["source_sha256"] for rec in STOCK_RECORDS):
        raise GateError("unbound_stock_warning_source", "diagnostic from an unpinned source")
    check_stock = check_stock_diagnostics
    verilator, make, cxx = (executable(name) for name in (args.verilator, args.make, "c++"))
    tool_paths = {"verilator_launcher": verilator, "make": make, "cxx": cxx}
    tools = fingerprints(tool_paths)
    controls = reject_counter_controls()
    receipt.update(
        source_sha256=sources, frozen_dependency_sha256=FROZEN_SHA256, checkout_hdl_sha256=RTL_SHA256,
        tool_launcher_sha256=tools, rejected_parser_controls=controls,
        inherited_warning_baseline={"count": len(STOCK_RECORDS), "records": STOCK_RECORDS, "steps": ["lint", "translate"]},
    )

    text = step("verilator.version", [verilator, "--version"], timeout=10)
    if re.match(r"^Verilator 5\.050(?=\s|$)", text) is None:
        raise GateError("verilator_version", "the configured gate requires pinned Verilator 5.050")
    receipt["verilator_version"] = VERSION
    (configured / "hw").mkdir()
    gen = ROOT / "ci/gen_config.py"
    common_config = ("--xlen", "64", "--format", "verilog")
    step("configure_config", [sys.executable, gen, "--config", ROOT / "VX_config.toml", *common_config,
         "--output", configured / "hw/VX_config.vh"], cwd=configured, timeout=30)
    step("configure_types", [sys.executable, gen, "--config", ROOT / "VX_types.toml", *common_config,
         "--resolved", "--output", configured / "hw/VX_types.vh"], cwd=configured, timeout=30)
    config_paths = {name: configured / "hw" / name for name in CONFIGURED_HEADER_SHA256}
    if any(p.resolve(strict=True) != p for p in config_paths.values()) or fingerprints(config_paths) != CONFIGURED_HEADER_SHA256:
        raise GateError("configured_headers_changed", "isolated B2 XLEN64 generated headers do not match")
    receipt["configured_header_sha256"] = CONFIGURED_HEADER_SHA256
    base = [verilator, "--language", "1800-2012", "-DSIMULATION", "-DNDEBUG", "-DASSERTIONS",
            *CONFIG_FLAGS, "--assert", "-Wall", "--top-module", TOP,
            *(f"-I{p}" for p in [configured / "hw", *(ROOT / p for p in INCLUDES)])]
    sources_argv = [ROOT / part for part in PARTS]
    # Only the two front-end actions transport the exact measured stock
    # diagnostics. Compilation and simulation stay strictly diagnostic-free.
    lint = step("lint", [*base, "-Wno-fatal", "--lint-only", "--Mdir", out / "lint", *sources_argv],
                accept_stock=True)
    receipt["rejected_warning_controls"] = reject_stock_controls(check_stock, lint)
    obj = out / "obj"
    step("translate", [*base, "-Wno-fatal", "--cc", "--exe", "--output-split", "0", "--Mdir", obj,
                       "-CFLAGS", "-std=c++17", *sources_argv, ROOT / CPP], accept_stock=True)
    phase[0] = "elaboration_manifest"
    classes = obj / f"V{TOP}_classes.mk"
    if re.search(r"^VM_PARALLEL_BUILDS = 0$", classes.read_text(encoding="utf-8"), re.MULTILINE) is None:
        raise GateError("parallel_or_pch_build", "generated build did not disable split/PCH compilation")
    manifest = obj / f"V{TOP}__verFiles.dat"
    loaded, loaded_hashes = discover(manifest, out, configured, checkout_rtl)
    commands = [row for row in manifest.read_text(encoding="utf-8").splitlines()
                if row.startswith("C ")]
    if len(commands) != 1 or not commands[0][2:].startswith(chr(34)) or not commands[0].endswith(chr(34)):
        raise GateError("unbound_verilator_command", "missing sole actual Verilator command")
    words = shlex.split(commands[0][3:-1])
    if (words.count("--top-module") != 1 or words[words.index("--top-module")+1] != TOP
            or any(word.lstrip("-").split("=", 1)[0] == "prefix" for word in words)
            or words.count(str(ROOT / CPP)) != 1
            or [w for w in words if w.endswith((".cpp", ".cxx", ".cc", ".c", ".C", ".cu"))] != [str(ROOT / CPP)]
            or words.count("--exe") != 1 or words.count("--cc") != 1
            or not {"--assert", "-DASSERTIONS"}.issubset(words)):
        raise GateError("unbound_verilator_command", "actual command differs from exact trial binding")
    receipt["verilator_command_binding"] = {"hdl_top": TOP, "cpp_fixture": CPP.as_posix(), "explicit_prefix": False}
    manifests = (digest(manifest), digest(classes))
    receipt.update(verilator_input_sha256=loaded_hashes, manifest_sha256=manifests[0], classes_sha256=manifests[1])
    cxx_cmd = shlex.quote(str(cxx))
    step("compile", [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                     f"CXX={cxx_cmd}", f"LINK={cxx_cmd}"], cwd=obj)
    if any(p.suffix in (".gch", ".pch") for p in out.rglob("*")):
        raise GateError("unexpected_pch", "focused run generated a precompiled header")
    binary = obj / f"V{TOP}"
    binary_sha = digest(binary)
    result = counters(step("simulate", [binary], timeout=SIM_SECONDS))
    phase[0] = "postflight"
    sample()
    if (fingerprints(source_paths) != sources or fingerprints(tool_paths) != tools
            or fingerprints(loaded) != loaded_hashes or fingerprints(config_paths) != CONFIGURED_HEADER_SHA256
            or (digest(manifest), digest(classes)) != manifests or digest(binary) != binary_sha):
        raise GateError("verification_inputs_changed", "a bound source, tool, generated header or model changed")
    receipt.update(counts=result, binary_sha256=binary_sha, assertions_enabled=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="New or empty evidence directory outside the checkout")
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
        "scope": "isolated host boot stream with real HBM guard/controller/SECDED write and clean exact READ, "
                 "modeled PHY; no stock CPU/firmware, default, cache, coherence or device qualification",
        "bound_direct_source": SEALED_DIRECT_SOURCE,
        "native_memory_shape": "three exact static aligned physical windows, distinct full per-beat write and read tags",
        "xlen": 64,
        "assertion_flags": list(ASSERTION_ARGS),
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
    print(f"HBM guarded whole-beat boot provisioner {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
