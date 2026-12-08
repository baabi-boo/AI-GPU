#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify exact opt-in 128-byte gzip verification and two guarded WRITE terminals."""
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
DXA = Path("hw/rtl/dxa/v2")
DE = Path("hw/rtl/de")
TARGET = "de_gzip_readahead_store_128"
TOP = "tb_" + TARGET + "_top"
BENCH = TOP + ".sv"
CPP = "tb_" + TARGET + ".cpp"
FIXTURE = "fixture"
GENERATOR = DV / "derive_p75_gzip_readahead_store_128_dv.py"
P49_CPP = DV / "tb_de_gzip_readahead_store.cpp"
P49_SV = DV / "tb_de_gzip_readahead_store_top.sv"
PRODUCT = DE / "VX_de_gzip_readahead_store.sv"
RECORD = DE / "VX_de_gzip_readahead_record.sv"
RUNNER = DV / ("run_" + TARGET + ".py")
RTL = (
    *(HBM / f"VX_hbm3e_{name}.sv" for name in ("scheduler", "secded", "controller", "beat_guard", "guarded_top")),
    *(DXA / f"VX_dxa_v2_{name}.sv" for name in ("hbm_read", "hbm_two_slot_read", "hbm_two_slot_frame_feed")),
    *(DE / f"VX_de_{name}.sv" for name in ("lz_parser", "deflate_parser", "top", "gzip")),
    RECORD, PRODUCT,
)
FROZEN_PINS = {
    "hw/rtl/hbm3e/VX_hbm3e_scheduler.sv": "3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68",
    "hw/rtl/hbm3e/VX_hbm3e_secded.sv": "fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024",
    "hw/rtl/hbm3e/VX_hbm3e_controller.sv": "3362bed3e9e1364df63906ff096e109022154f2568e9af580cbcb8255575409b",
    "hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv": "696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv": "e32ab05d3e89b1b08c6190ca743fdc8f64ff43b4384ed2bc73801299f5af4226",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_read.sv": "f8c2e83212fbce1f26ef3c9825afe9ce5dd5d94177405e5a56a5444286d77b56",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_two_slot_read.sv": "f629f2c3aac39fc25d62b13824e994820204e00aa59186418095bab8a8087380",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_two_slot_frame_feed.sv": "d6031f333edf2fbc848644d81ec8b86e97144cb7945064b9bdbe8777d73bb372",
    "hw/rtl/de/VX_de_lz_parser.sv": "a4fa637435542e1b1516b28432d6a723c100d95d6d24fc9c4d16b12470285066",
    "hw/rtl/de/VX_de_deflate_parser.sv": "fb25c85c5e7c1f9c50a919cf47d001ffa728a61314389efb936d07a555b95803",
    "hw/rtl/de/VX_de_top.sv": "bb3efb060dd2549f401b7fb19e3fe155b5a8109cc15e2765e39fa6f117cca2f3",
    "hw/rtl/de/VX_de_gzip.sv": "9fef3505990934a0e34f661be1f5b92356eaa47e5b226e928925a564e0c1cffe",
    P49_SV.as_posix(): "bd42567fea0ab6ed8aa6f8e773371350ce1d05d05a4ea6800755e0d3f301359a",
    P49_CPP.as_posix(): "cc692a8cfe40e36f4e738a6b3af35ff254126577900dcffed15ad8ef3c255d41",
}
NEW_PINS = {
    RECORD.as_posix(): "903b7365ae2c1fce8cf909de29519e157f3a7099acac33e6911c28b3194356f3",
    PRODUCT.as_posix(): "37428e36d2ba8e365a8ad769d483358542ad09ab5c8765aa68190387f229ad21",
    GENERATOR.as_posix(): "4ec54bf56c180912234ff04b4dd5db118574f47de14b7e46bd5b8c2db2ff9d3f",
}
GENERATED_PINS = {
    BENCH: "a0ed334be95c40311f5342833bd0fa46ffbc672354a49fc526f54d3010bf01d0",
    CPP: "df89cb78c8b2075cde952e972d6eb5b62f2ef2c80a76932e1b06bfeae117a42f",
}
PROJECTION_STDOUT_SHA256 = "c23984d0e4ff2eaa2a320c0ce3f57af38f1c2896888e11c975ca3ff23f0453ac"
FROZEN_SHA256 = "19615385b1cc8220d359a96b5ca15017c4f43792bdf450bebb012eb7dc8340cc"
SOURCE_LEDGER_SHA256 = "3d78297f71b91bcef3dfd8a2f52d49aeb7c9bdd7ef79283f6f8cecf085dc220e"
OPENED_LEDGER_SHA256 = "e0aa4e8223bd097866f11b56d719e74d89394d1b60b15977c49125a52edbacad"
DIRECT_SOURCE = "3a4a96177118ba0ea47b8b9c1a98d3f213c5706d"
DIRECT_TREE = "d0f971bc457c8143137fd85bef6cb03840bb5a2a"
DIRECT_MODEL_SHA256 = "32a561242ebeb6211c7ed0e7ed44922edf0302fe7555735f2a8c74c655405f5c"
NATIVE_STDOUT_SHA256 = "d71b0f4fb8635fa209ad60ff85b19f86690ec2cd156924e98b5825a10e46a560"

VERILATOR_OPENED = {
    "bin/verilator_bin": "40a25f2221a514b53ccf4f1ca459f3b9f3060cb0bafd1d8b8f41016664c90586",
    "share/verilator/include/verilated_std.sv": "1872ad8e8a22c658b652850ef2557669a1b7909684089691d5447cbf4bbacf94",
    "share/verilator/include/verilated_std_waiver.vlt": "1f277392ff57efb247d3727265e162eed0459d068757bca49d743105916b7ce8",
}
VERILATOR_TOOLS = {
    **VERILATOR_OPENED,
    "bin/verilator": "fb2cc573b1055cf096c90e1efc9966fe56bdb4b265c83590cf2a49f7a0defcdf",
    "share/verilator/bin/verilator_includer": "c563ccfa0a90a76d48a05551aaad8ff81875446c41b44bf4f288515accb2ed40",
    "share/verilator/include/verilated.cpp": "689d3f48fe0da03ec085c26b197e8a3f11cc88baa55c6d836845570511e7ab0f",
    "share/verilator/include/verilated_threads.cpp": "fa179d4c223c110f6566837a55a522e7842b4ed68a33fd0bb910fc5be1df2ce3",
    "share/verilator/include/verilated.h": "c0432fe7bbb2d4100583048a2ec52ec346441ca2cba5dde41f28d952d2b6d7c5",
    "share/verilator/include/verilated_types.h": "fa362d371573a489e199eb2ba90775c2e6a03e08e92f9f484ca48ccd55d3299e",
}
HOST_TOOLS = {
    "make": "8a229baf64671988cfb5af43ba3070c6ce7214cf32bcf96155115559d1466fa7",
    "cxx": "6b3696e4dcb85e1c949c732a02befa50e3983ecf94ce7e8e58d9d503b954b79d",
}
VERILATOR_VERSION = "Verilator 5.050 2026-07-01 rev v5.050"
ASSERTIONS = ("--assert", "-DASSERTIONS")
COMMON = (*ASSERTIONS, "-Wall", "--top-module", TOP)
DIAGNOSTIC = re.compile(r"(?im)^[ \t]*%|\b(?:warnings?|error|fatal(?: error)?)\s*:")
FLOOR = 10 << 30
START = FLOOR + (256 << 20)
ABORT = FLOOR + (128 << 20)
CAP = 128 << 20
POLL_SECONDS = 0.2
FRONTEND_SECONDS = 95
COMPILE_SECONDS = 200
SIMULATE_SECONDS = 60

COUNTS = {
    "checks": 26343,
    "cycles": 1746,
    "commands": 4,
    "receipts": 4,
    "short_grant": 1,
    "crc_rejected": 1,
    "upper_write_failed": 1,
    "success": 1,
    "staged": 384,
    "staged_lasts": 3,
    "source_bytes": 453,
    "verify_starts": 3,
    "verify_receipts": 3,
    "verify_fails": 1,
    "source_terminals": 3,
    "gzip_terminals": 3,
    "joint_lowers": 2,
    "narrow_reads": 63,
    "narrow_returns": 63,
    "p0": 32,
    "p1": 31,
    "p2_writes": 4,
    "p3_reads": 4,
    "native_reads": 67,
    "native_writes": 4,
    "native_returns": 71,
    "phy_reads": 67,
    "phy_writes": 4,
    "phy_returns": 71,
    "ch0": 31,
    "ch1": 40,
    "full_ack": 128,
    "failure_prefix": 64,
    "physical_errors": 1,
    "modeled_writes": 3,
    "good_readbacks": 2,
    "failure_readbacks": 2,
    "footer_hold": 27,
    "lower_hold": 18,
    "upper_hold": 18,
    "receipt_hold": 36,
    "readback_hold": 36,
}
PREFIX = "PASS " + TARGET
RESULT = re.compile(re.escape(PREFIX) + "".join(f" {name}=(0|[1-9][0-9]*)" for name in COUNTS) + r"\n")


class GateError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def hash_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def fingerprints(paths):
    return {label: digest(path) for label, path in paths.items()}


def manifest_sha(pins):
    return hash_text("".join(f"{name}\t{sha}\n" for name, sha in sorted(pins.items())))


def counters(text):
    match = RESULT.fullmatch(text)
    if match is None:
        raise GateError("invalid_result_record", "expected exactly one complete ordered 128-byte gzip store result")
    values = dict(zip(COUNTS, map(int, match.groups())))
    if (values != COUNTS or hash_text(text) != NATIVE_STDOUT_SHA256
            or not (values["checks"] > 0 and 0 < values["cycles"] < 4096)):
        raise GateError("changed_trajectory", "measured 128-byte gzip store result changed")
    return values


def no_diagnostics(text):
    if DIAGNOSTIC.search(text):
        raise GateError("unexpected_diagnostic", "tool reported an unlisted diagnostic")


def rejects(check, cases):
    for name, transcript in cases.items():
        try:
            check(transcript)
        except (GateError, ValueError):
            continue
        raise GateError("parser_control_failed", f"accepted altered transcript: {name}")
    return list(cases)


def result_controls():
    pair = [f"{name}={v}" for name, v in COUNTS.items()]
    good = PREFIX + " " + " ".join(pair) + "\n"
    counters(good)
    return rejects(counters, {
        "empty": "", "duplicate": good + good, "missing_line_end": good.rstrip("\n"),
        "crlf": good.replace("\n", "\r\n"), "extra_failure": good + "Assertion failed\n",
        "wrong_model": good.replace(PREFIX, PREFIX + "_other", 1),
        "unknown_field": good.replace("commands=", "other_commands=", 1),
        "duplicate_field": good.replace("commands=", "cycles=", 1),
        "reordered_fields": PREFIX + " " + " ".join([pair[1], pair[0], *pair[2:]]) + "\n",
        "noncanonical_zero": good.replace("commands=4", "commands=04", 1),
        "signed_number": good.replace("commands=4", "commands=+4", 1),
        **{f"alter_{name}": good.replace(f" {name}={value}", f" {name}={value + 1}", 1)
           for name, value in COUNTS.items()},
    })


def executable(name):
    selected = shutil.which(name)
    if selected is None:
        raise GateError("missing_tool", f"cannot locate {name}")
    return Path(selected).absolute()


def group_exists(pid, sig=0):
    try:
        os.killpg(pid, sig)
        return True
    except ProcessLookupError:
        return False


def stop_group(process):
    if group_exists(process.pid, signal.SIGTERM):
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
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
            pass
    return fs.f_bavail * fs.f_frsize, size


def configure_tools(args):
    verilator = executable(args.verilator).resolve(strict=True)
    vroot = verilator.parent.parent
    if verilator != vroot / "bin/verilator":
        raise GateError("tool_layout", "expected the measured Verilator launcher")
    host = {"make": executable(args.make), "cxx": executable("c++")}
    bind = {**host, **{"verilator/" + role: vroot / role for role in VERILATOR_TOOLS}}
    expected = {**HOST_TOOLS, **{"verilator/" + k: h for k, h in VERILATOR_TOOLS.items()}}
    if any(p.resolve(strict=True).is_relative_to(ROOT) or not p.is_file() for p in bind.values()):
        raise GateError("tool_scope", "a pinned tool is not an external regular file")
    if fingerprints(bind) != expected:
        raise GateError("tool_bytes_changed", "selected launcher, compiler or measured tooling support differs")
    return (verilator, host["make"], host["cxx"]), bind, expected


def checked_fixture(directory):
    files = {name: directory / name for name in GENERATED_PINS}
    if (directory.resolve(strict=True) != directory
            or sorted(name.name for name in directory.iterdir()) != sorted(files)
            or any(path.resolve(strict=True) != path or not path.is_file() for path in files.values())
            or fingerprints(files) != GENERATED_PINS):
        raise GateError("generated_fixture_drift", "P49 projection did not produce the two exact P75 artifacts")
    return files


def model_ledger(text, out, command, source_pins, bound_tools):
    records = [row for row in text.splitlines() if row.startswith("C ")]
    if len(records) != 1:
        raise GateError("unbound_translation", "expected exactly one actual Verilator translation command")
    outer = shlex.split(records[0])
    if len(outer) != 2 or outer[0] != "C" or shlex.split(outer[1]) != list(map(str, command)):
        raise GateError("unbound_translation", "actual arguments, model, C++ input or ordered HDL inputs differ")
    expected = {"repository/" + p.as_posix(): source_pins[p.as_posix()] for p in RTL}
    expected.update({"verilator/" + k: v for k, v in VERILATOR_OPENED.items()})
    paths = {ROOT / p: "repository/" + p.as_posix() for p in RTL}
    bench_label = FIXTURE + "/" + BENCH
    expected[bench_label] = GENERATED_PINS[BENCH]
    paths[out / FIXTURE / BENCH] = bench_label
    paths.update({bound_tools["verilator/" + k].resolve(strict=True): "verilator/" + k
                  for k in VERILATOR_OPENED})
    loaded = {}
    for row in text.splitlines():
        if not row.startswith("S "):
            continue
        words = shlex.split(row)
        if len(words) != 9 or words[0] != "S" or not words[1].isdecimal():
            raise GateError("unbound_open", "malformed opened-source record")
        path = (out / words[-1]).resolve(strict=True)
        role = paths.get(path)
        if not role or role in loaded or not path.is_file() or int(words[1]) != path.stat().st_size:
            raise GateError("unbound_open", "extra, duplicated or changed actual opened input")
        loaded[role] = path
    if (len(expected) != 18 or manifest_sha(expected) != OPENED_LEDGER_SHA256
            or fingerprints(loaded) != expected):
        raise GateError("model_inputs_changed", "expected fourteen checkout HDL, one generated HDL and three Verilator opens")
    return loaded, expected


def manifest_controls(check, text):
    command = next(line for line in text.splitlines() if line.startswith("C "))
    opened = next(line for line in text.splitlines() if line.startswith("S "))
    first, second = (p.name for p in RTL[:2])
    reordered = command.replace(first, "__first_hdl__").replace(second, first).replace("__first_hdl__", second)
    return rejects(check, {
        "wrong_actual_top": text.replace(command, command.replace(TOP, TOP + "_other", 1), 1),
        "wrong_actual_cpp": text.replace(command, command.replace(CPP, "other.cpp", 1), 1),
        "reordered_actual_hdl": text.replace(command, reordered, 1),
        "extra_actual_command": text + command + "\n",
        "extra_actual_open": text + opened + "\n",
        "missing_actual_open": text.replace(opened + "\n", "", 1),
    })


def verify(args, out, receipt, phase):
    storage = receipt["storage"]

    def sample(first=False):
        free, size = disk_sample(out)
        if first:
            storage["initial_available_bytes"] = free
        storage["minimum_sampled_available_bytes"] = min(storage.get("minimum_sampled_available_bytes", free), free)
        storage["maximum_sampled_artifact_bytes"] = max(storage.get("maximum_sampled_artifact_bytes", size), size)
        storage["last_sampled_available_bytes"] = free
        if free < (START if first else ABORT) or size > CAP:
            raise GateError("storage_envelope", f"{free} available raw bytes, {size} allocated bytes")

    sample(first=True)
    temp = out / "tmp"
    temp.mkdir()
    env = dict(os.environ, TMPDIR=str(temp), LC_ALL="C", PYTHONDONTWRITEBYTECODE="1", CCACHE_DISABLE="1")
    deny_prefixes = ("VERILATOR_", "BASH_FUNC_")
    deny_names = {"MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES", "OBJCACHE", "CC", "CXX",
                  "CFLAGS", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH",
                  "C_INCLUDE_PATH", "COMPILER_PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "LIBRARY_PATH",
                  "BASH_ENV", "ENV", "PYTHONPATH", "PYTHONHOME", "LD_AUDIT"}
    for name in tuple(env):
        if name in deny_names or name.startswith(deny_prefixes):
            env.pop(name)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    def step(name, argv, cwd=out, timeout=FRONTEND_SECONDS):
        phase[0] = name
        sample()
        log = out / (name + ".log")
        start = time.monotonic()
        child = None
        try:
            with log.open("xb") as stream:
                child = subprocess.Popen(list(map(str, argv)), cwd=cwd, env=env, start_new_session=True,
                                         stdout=stream, stderr=subprocess.STDOUT)
                try:
                    while child.poll() is None:
                        sample()
                        remaining = timeout - (time.monotonic() - start)
                        if remaining <= 0:
                            raise GateError("step_timeout", f"{name} exceeded {timeout}s")
                        try:
                            child.wait(timeout=min(remaining, POLL_SECONDS))
                        except subprocess.TimeoutExpired:
                            pass
                    if group_exists(child.pid):
                        raise GateError("unsettled_process_group", f"{name} did not retire its complete tool process group")
                finally:
                    if child.poll() is None or group_exists(child.pid):
                        stop_group(child)
            sample()
            if time.monotonic() - start > timeout:
                raise GateError("step_timeout", f"{name} exceeded {timeout}s")
            if child.returncode != 0:
                raise GateError("unexpected_exit", f"{name} returned {child.returncode}; see {log.name}")
        finally:
            if log.is_file():
                receipt["steps"][name] = {
                    "exit_code": child.returncode if child else None, "log_sha256": digest(log),
                    "limit_seconds": timeout, "seconds": round(time.monotonic() - start, 3),
                }
        text = log.read_bytes().decode("utf-8", errors="strict")
        no_diagnostics(text)
        return text

    phase[0] = "source_and_tools"
    pins = {**FROZEN_PINS, **NEW_PINS}
    if (set(FROZEN_PINS) & set(NEW_PINS) or len(FROZEN_PINS) != 14 or len(pins) != 17 or len(RTL) != 14
            or set(pins) != {p.as_posix() for p in (*RTL, P49_SV, P49_CPP, GENERATOR)}
            or manifest_sha(FROZEN_PINS) != FROZEN_SHA256 or manifest_sha(pins) != SOURCE_LEDGER_SHA256):
        raise GateError("invalid_source_scope", "runner does not describe the measured source closure")
    source_paths = {name: ROOT / name for name in (*pins, RUNNER.as_posix())}
    if any(path.resolve(strict=True) != path or not path.is_file() for path in source_paths.values()):
        raise GateError("unsealed_input", "expected direct checkout files")
    sources = fingerprints(source_paths)
    if len(sources) != 18 or any(sources[k] != h for k, h in pins.items()):
        raise GateError("changed_input", "source, model or native harness no longer has its sealed bytes")
    (verilator, make, cxx), tool_paths, tool_hashes = configure_tools(args)
    receipt.update(source_sha256=sources, tool_sha256=tool_hashes,
                   frozen_dependency_sha256=FROZEN_SHA256, source_ledger_sha256=SOURCE_LEDGER_SHA256,
                   rejected_result_controls=result_controls(),
                   rejected_strict_diagnostic_controls=rejects(no_diagnostics, {
                       "verilator_warning": "%Warning-WIDTH: additional diagnostic\n",
                       "verilator_error": "%Error: additional diagnostic\n",
                       "verilator_fatal": "%Fatal: additional diagnostic\n",
                       "host_warning": "file.cpp:1:1: warning: additional diagnostic\n",
                   }))

    if step("verilator-version", [verilator, "--version"], timeout=10) != VERILATOR_VERSION + "\n":
        raise GateError("wrong_verilator", "Verilator version differs from the exact measured release")
    receipt["verilator_version"] = VERILATOR_VERSION
    fixture = out / FIXTURE
    projection = step("derive", [sys.executable, ROOT / GENERATOR, ROOT / DV, fixture], timeout=30)
    if hash_text(projection) != PROJECTION_STDOUT_SHA256:
        raise GateError("unbound_projection_receipt", "generator's exact two-file receipt changed")
    generated = checked_fixture(fixture)
    receipt.update(generated_fixture_sha256=GENERATED_PINS,
                   frozen_p49_fixture_sha256={p.name: sources[p.as_posix()] for p in (P49_SV, P49_CPP)})
    rtl = (*(ROOT / path for path in RTL), generated[BENCH])
    step("lint", [verilator, *COMMON, "--lint-only", "--Mdir", "lint.obj", *rtl])
    argv = (*COMMON, "--cc", "--exe", "--output-split", "0", "--Mdir", "obj",
            "-CFLAGS", "-std=c++17", *rtl, generated[CPP])
    step("translate", [verilator, *argv])
    phase[0] = "bound_model"
    obj = out / "obj"
    classes = obj / f"V{TOP}_classes.mk"
    manifest = obj / f"V{TOP}__verFiles.dat"
    if re.search(rb"^VM_PARALLEL_BUILDS = 0$", classes.read_bytes(), re.MULTILINE) is None:
        raise GateError("parallel_or_pch_build", "generated model did not disable parallel/PCH compilation")
    transcript = manifest.read_bytes().decode("utf-8", errors="strict")
    bind_model = lambda text: model_ledger(text, out, argv, pins, tool_paths)
    opened, opened_hashes = bind_model(transcript)
    classes_hash, manifest_hash = digest(classes), digest(manifest)
    receipt.update(verilator_input_sha256=opened_hashes, opened_input_ledger_sha256=OPENED_LEDGER_SHA256,
                   class_manifest_sha256=classes_hash, verfiles_sha256=manifest_hash,
                   rejected_manifest_controls=manifest_controls(bind_model, transcript),
                   verilator_command_binding={"hdl_top": TOP, "cpp_fixture": FIXTURE + "/" + CPP,
                                               "cpp_sha256": GENERATED_PINS[CPP], "explicit_prefix": False,
                                               "ordered_hdl": [p.as_posix() for p in RTL] + [FIXTURE + "/" + BENCH]})

    cxx_arg = shlex.quote(str(cxx))
    step("compile", [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                     f"CXX={cxx_arg}", f"LINK={cxx_arg}"], cwd=obj, timeout=COMPILE_SECONDS)
    if any(path.suffix in (".gch", ".pch") for path in out.rglob("*")):
        raise GateError("unexpected_pch", "configured run created a precompiled header")
    binary = obj / f"V{TOP}"
    binary_hash = digest(binary)
    observed = counters(step("simulate", [binary], timeout=SIMULATE_SECONDS))
    phase[0] = "postflight"
    sample()
    checked_fixture(fixture)
    if (fingerprints(source_paths) != sources or fingerprints(tool_paths) != tool_hashes
            or fingerprints(opened) != opened_hashes or digest(classes) != classes_hash
            or digest(manifest) != manifest_hash or digest(binary) != binary_hash
            or digest(out / "derive.log") != PROJECTION_STDOUT_SHA256):
        raise GateError("binding_changed_after_run", "a bound source, generator receipt, tool, model or binary changed")
    receipt.update(counts=observed, binary_sha256=binary_hash, assertions_enabled=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True, help="new or empty directory outside the checkout")
    parser.add_argument("--verilator", default="verilator", help="exact measured Verilator 5.050 launcher")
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
        "scope": "opt-in 128-byte stored gzip record with real trailer validation before any output WRITE, two serial "
                 "full guarded WRITE acknowledgments, and an exact 64-byte acknowledged prefix on the matched upper "
                 "media failure. Independent modeled guard readback; no importer, default route, arbitrary-tail, "
                 "rollback or physical persistence claim.",
        "record_bytes": 128, "guard_clients": 4, "modeled_phy_channels": 2,
        "bound_direct_source": DIRECT_SOURCE, "bound_direct_tree": DIRECT_TREE,
        "bound_direct_model_sha256": DIRECT_MODEL_SHA256, "bound_direct_stdout_sha256": NATIVE_STDOUT_SHA256,
        "assertion_flags": list(ASSERTIONS),
        "storage": {"free_floor_bytes": FLOOR, "required_initial_free_bytes": START, "sampled_abort_bytes": ABORT,
                    "artifact_cap_bytes": CAP, "sample_interval_seconds": POLL_SECONDS},
        "steps": {},
    }
    phase = ["preflight"]
    try:
        verify(args, out, receipt, phase)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        code = error.code if isinstance(error, GateError) else "tool_or_io_error"
        receipt.update(outcome="fail", failure={"phase": phase[0], "code": code})
        print(f"{phase[0]}: {error}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"Verified gzip read-ahead store 128B {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
