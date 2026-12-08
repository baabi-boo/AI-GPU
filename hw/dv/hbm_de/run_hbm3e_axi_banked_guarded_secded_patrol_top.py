#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify the bounded AXI reader/writer over opt-in banked SECDED patrol and modeled PHY."""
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
TARGET = "hbm3e_axi_banked_guarded_secded_patrol_top"
TOP = "tb_" + TARGET
CPP = DV / (TOP + ".cpp")
BENCH = DV / (TOP + ".sv")
RUNNER = DV / ("run_" + TARGET + ".py")
PRODUCT = HBM / ("VX_" + TARGET + ".sv")
DEPENDENCIES = tuple(HBM / f"VX_hbm3e_{name}.sv" for name in (
    "scheduler", "secded", "controller", "beat_guard", "guarded_top", "channel_guard_router",
    "banked_guarded_top", "guarded_scrub_port", "guarded_scrub_patrol", "banked_guarded_secded_patrol_service",
    "axi", "axi_guarded", "axi_guarded_read_ahead",
))
RTL = (*DEPENDENCIES, PRODUCT, BENCH)
FROZEN_PINS = {
    "hw/rtl/hbm3e/VX_hbm3e_scheduler.sv": "3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68",
    "hw/rtl/hbm3e/VX_hbm3e_secded.sv": "fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024",
    "hw/rtl/hbm3e/VX_hbm3e_controller.sv": "3362bed3e9e1364df63906ff096e109022154f2568e9af580cbcb8255575409b",
    "hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv": "696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv": "e32ab05d3e89b1b08c6190ca743fdc8f64ff43b4384ed2bc73801299f5af4226",
    "hw/rtl/hbm3e/VX_hbm3e_channel_guard_router.sv": "80656e7418e2417443ca14787a3de4d5a5cb32cb77c0b2477f9d0474a787b250",
    "hw/rtl/hbm3e/VX_hbm3e_banked_guarded_top.sv": "a064bf23fcf7d057f67d05e8ccf3e95437198851f539d8ba3ef487279c89d5ad",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_scrub_port.sv": "36efff2b0c2c269cb64b9b074b655c33764b80edfe365d08de353e1d7e2fbbd5",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_scrub_patrol.sv": "9a247656182afd5e1d15450271716f434cae44fa3272b519198c5ce75b0be71c",
    "hw/rtl/hbm3e/VX_hbm3e_banked_guarded_secded_patrol_service.sv": "80dc8eefbf70747620c16eb4dbcd500c1add75e8369ce23b6aab3be04d92af3f",
    "hw/rtl/hbm3e/VX_hbm3e_axi.sv": "32719b8d9a1e4f7a5ca25e8d544a04fb395edd0c716580b971da5f2a89480626",
    "hw/rtl/hbm3e/VX_hbm3e_axi_guarded.sv": "d27524b37f042db21f6200e520277b6cd9f140629866c682c0c39aefdfedfab2",
    "hw/rtl/hbm3e/VX_hbm3e_axi_guarded_read_ahead.sv": "553c5e32b9c412072fbb622939002853fae553852dd1a54d0a8899d9669c8ce5",
}
NEW_PINS = {
    PRODUCT.as_posix(): "af1dce5e9936fe2018bffdca4b8b673f7d72211fdd42927dfc7779e2d2bf596f",
    BENCH.as_posix(): "a3f0fd9dc784172b19e56d2959b6ed8b8372622f0dee71389b09e9c165256cfd",
    CPP.as_posix(): "b48d1954bf426be058a44c269e4e250defc4fbdd8ddb5aacee2ad1659b42199d",
}
FROZEN_SHA256 = "2a49d2cc4b150e5a901de3238a47fa65ba8258644f8cac556e27c3d134444aff"
SOURCE_LEDGER_SHA256 = "128c10e095d80bc0198ee1e0129590a258b7cde9fcc27bd771db91388c52a11a"
OPENED_LEDGER_SHA256 = "c3d6e1c8946b7ae0b53a39cfacf62aff48cc6812fbf1f9918cb3659471f8dc7a"
DIRECT_SOURCE = "cb028574530abe29c275ef9ab8ba5cc6d69d8448"
DIRECT_TREE = "b3af9d5619fb08d9e0983e4426375978a33f6513"
DIRECT_MODEL_SHA256 = "330b4913fcd6c03e59721eba00057a80be5c1d9fdc32ad3adb212a3c2d854c2e"
DIRECT_VERFILES_SHA256 = "4549acad561a26fe4044932494a88e7672778e3b78d83414c47b32485d577082"
NATIVE_STDOUT_SHA256 = "6d96d25e66d357ebc14b4a182770e8d626f8ef83ed4799b2269ce94495b1a668"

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
    "git": "bdb8478c6eee234a588a583721a9aa99f0731e450fb458a1fd67b57c38bf2711",
    "make": "8a229baf64671988cfb5af43ba3070c6ce7214cf32bcf96155115559d1466fa7",
    "cxx": "6b3696e4dcb85e1c949c732a02befa50e3983ecf94ce7e8e58d9d503b954b79d",
}
VERILATOR_VERSION = "Verilator 5.050 2026-07-01 rev v5.050"
ASSERTIONS = ("-DASSERTIONS", "--assert")
COMMON = ("--language", "1800-2012", "-DSIMULATION", *ASSERTIONS, "-Wall")
DIAGNOSTIC = re.compile(r"(?im)^[ \t]*%|\b(?:warnings?|error|fatal(?: error)?)\s*:")
FLOOR = 10 << 30
START = FLOOR + (256 << 20)
ABORT = FLOOR + (128 << 20)
CAP = 128 << 20
POLL_SECONDS = 0.2
SHORT_SECONDS = 60
COMPILE_SECONDS = 200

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


COUNTS = {
    "checks": 3049,
    "cycles": 262,
    "ar": 6,
    "r": 11,
    "aw": 5,
    "w": 7,
    "b": 5,
    "read_guard": 6,
    "write_guard": 2,
    "lane_admits": 9,
    "native_returns": 11,
    "phy_reads": 8,
    "phy_writes": 3,
    "phy_returns": 11,
    "younger_before_repair": 1,
    "b_before_repair": 1,
    "same_beat_wait": 47,
    "two_credit_hold": 23,
    "head_r_hold": 11,
    "next_ar_hold": 74,
    "masked_wr_hold": 9,
    "patrol_hold": 85,
    "peer1_ref": 1,
    "peer2_ref": 1,
    "peer3_ref": 1,
    "geometry_r": 5,
    "geometry_b": 3,
    "top_local": 16777215,
    "top_lane": 3,
}
PREFIX = "PASS " + TARGET
RESULT = re.compile(re.escape(PREFIX) + "".join(f" {name}=(0|[1-9][0-9]*)" for name in COUNTS) + r"\n")


def counters(text):
    match = RESULT.fullmatch(text)
    if match is None:
        raise GateError("invalid_result_record", "expected exactly one complete ordered AXI banked SECDED patrol result")
    values = dict(zip(COUNTS, map(int, match.groups())))
    if values != COUNTS or hash_text(text) != NATIVE_STDOUT_SHA256:
        raise GateError("changed_trajectory", "measured native AXI and SECDED patrol trajectory or exact output bytes differ")
    if (values["native_returns"] != values["phy_returns"]
            or values["phy_reads"] + values["phy_writes"] != values["phy_returns"]
            or not values["younger_before_repair"] == values["b_before_repair"] == 1
            or not values["peer1_ref"] == values["peer2_ref"] == values["peer3_ref"] == 1
            or min(values[name] for name in ("same_beat_wait", "two_credit_hold", "head_r_hold",
                                             "next_ar_hold", "masked_wr_hold")) < 9
            or (values["geometry_r"], values["geometry_b"]) != (5, 3)
            or (values["top_local"], values["top_lane"]) != (0xffffff, 3)):
        raise GateError("incomplete_evidence", "actual read credits, peer progress, or widened geometry did not reconcile")
    return values


def result_controls(text):
    counters(text)
    pairs = [f"{key}={value}" for key, value in COUNTS.items()]
    return rejects(counters, {
        "empty": "", "duplicate": text + text, "missing_line_end": text.rstrip("\n"),
        "crlf": text.replace("\n", "\r\n"), "extra_failure": text + "Assertion failed\n",
        "wrong_model": text.replace(PREFIX, PREFIX + "_other", 1),
        "unknown_field": text.replace("two_credit_hold=", "unknown_credit=", 1),
        "duplicate_field": text.replace("two_credit_hold=", "cycles=", 1),
        "reordered_fields": PREFIX + " " + " ".join([pairs[1], pairs[0], *pairs[2:]]) + "\n",
        "noncanonical_number": text.replace("top_lane=3", "top_lane=03", 1),
        "signed_number": text.replace("top_lane=3", "top_lane=+3", 1),
        **{f"alter_{name}": text.replace(f" {name}={value}", f" {name}={value + 1}", 1)
           for name, value in COUNTS.items()},
    })


def configure_tools(args):
    verilator = executable(args.verilator).resolve(strict=True)
    vroot = verilator.parent.parent
    if verilator != vroot / "bin/verilator":
        raise GateError("tool_layout", "expected the measured Verilator launcher")
    host = {"make": executable(args.make), "cxx": executable("c++"), "git": executable("git")}
    vfiles = {"verilator/" + role: vroot / role for role in VERILATOR_TOOLS}
    paths = {**host, **vfiles}
    expected = {**HOST_TOOLS, **{"verilator/" + role: sha for role, sha in VERILATOR_TOOLS.items()}}
    if any(path.resolve(strict=True).is_relative_to(ROOT) or not path.is_file() for path in paths.values()):
        raise GateError("tool_scope", "a pinned tool is not an external regular file")
    if fingerprints(paths) != expected:
        raise GateError("tool_bytes_changed", "selected launcher, compiler or measured support files differ")
    return (verilator, host["make"], host["cxx"], host["git"]), paths, expected


def commands():
    for path in (ROOT / role for role in (*RTL, CPP)):
        if re.fullmatch(r"/[A-Za-z0-9_./\-]+", str(path)) is None:
            raise GateError("ambiguous_tool_path", "source path cannot be represented by this Verilator command ledger")
    shaped = (*COMMON, "--top-module", TOP, *(ROOT / role for role in RTL))
    return (
        ("--lint-only", *shaped, "--Mdir", "lint.obj"),
        ("--cc", "--exe", "--output-split", "0", *shaped, "--Mdir", "obj", "-CFLAGS", "-std=c++17", ROOT / CPP),
    )


def model_ledger(text, out, command, source_pins, bound_tools):
    recorded = [line for line in text.splitlines() if line.startswith("C ")]
    # Compare the actual Verilator argument record, not an inferred model input list.
    expected_command = 'C "' + " ".join(map(str, command)) + '"'
    if recorded != [expected_command]:
        raise GateError("unbound_translation", "parameters, top, C++ input or ordered HDL inputs differ")
    expected = {"repository/" + role.as_posix(): source_pins[role.as_posix()] for role in RTL}
    expected.update({"verilator/" + role: sha for role, sha in VERILATOR_OPENED.items()})
    paths = {ROOT / role: "repository/" + role.as_posix() for role in RTL}
    paths.update({bound_tools["verilator/" + role].resolve(strict=True): "verilator/" + role
                  for role in VERILATOR_OPENED})
    opened = {}
    for line in text.splitlines():
        if not line.startswith("S "):
            continue
        words = shlex.split(line)
        if len(words) != 9 or words[0] != "S" or not words[1].isdecimal():
            raise GateError("unbound_open", "malformed opened-source record")
        path = (out / words[-1]).resolve(strict=True)
        role = paths.get(path)
        if role is None or role in opened or not path.is_file() or int(words[1]) != path.stat().st_size:
            raise GateError("unbound_open", "extra, duplicated or changed actual opened input")
        opened[role] = path
    if (len(opened) != 18 or manifest_sha(expected) != OPENED_LEDGER_SHA256
            or fingerprints(opened) != expected):
        raise GateError("model_inputs_changed", "expected fifteen exact opened checkout HDL and three Verilator inputs")
    return opened, expected


def manifest_controls(check, text):
    command = next(line for line in text.splitlines() if line.startswith("C "))
    opened = next(line for line in text.splitlines() if line.startswith("S "))
    first, second = (role.name for role in RTL[:2])
    reordered = command.replace(first, "_first_hdl_").replace(second, first).replace("_first_hdl_", second)
    return rejects(check, {
        "wrong_actual_top": text.replace(command, command.replace(TOP, TOP + "_other", 1), 1),
        "wrong_actual_cpp": text.replace(command, command.replace(CPP.name, "other.cpp", 1), 1),
        "wrong_frontend_mode": text.replace(command, command.replace(" -DSIMULATION", "", 1), 1),
        "assertions_disabled": text.replace(command, command.replace(" --assert", "", 1), 1),
        "reordered_actual_hdl": text.replace(command, reordered, 1),
        "extra_actual_command": text + command + "\n",
        "extra_actual_open": text + opened + "\n",
        "missing_actual_open": text.replace(opened + "\n", "", 1),
    })


def compiled_driver(text):
    tokens = shlex.split(text.replace("\\\n", " "))
    if (tokens[:3] != [f"{CPP.stem}.o:", str(ROOT / CPP), f"V{TOP}.h"]
            or tokens.count(str(ROOT / CPP)) != 1):
        raise GateError("unbound_driver", "compiler dependency record does not bind the fixture and generated header")


def verify(args, out, receipt, phase):
    storage = receipt["storage"]

    def sample(reserve=False):
        free, size = disk_sample(out)
        storage.setdefault("initial_available_bytes", free)
        storage["minimum_sampled_available_bytes"] = min(storage.get("minimum_sampled_available_bytes", free), free)
        storage["maximum_sampled_artifact_bytes"] = max(storage.get("maximum_sampled_artifact_bytes", size), size)
        storage["last_sampled_available_bytes"] = free
        if free < (START if reserve else ABORT) or size > CAP:
            raise GateError("storage_envelope", f"{free} available raw bytes, {size} allocated bytes")

    sample(reserve=True)
    env = dict(os.environ, LC_ALL="C", PYTHONDONTWRITEBYTECODE="1", CCACHE_DISABLE="1")
    deny_prefixes = ("VERILATOR_", "BASH_FUNC_", "GIT_")
    deny_names = {"MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES", "OBJCACHE", "CC", "CXX",
                  "CFLAGS", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH",
                  "C_INCLUDE_PATH", "COMPILER_PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "LIBRARY_PATH",
                  "BASH_ENV", "ENV", "PYTHONPATH", "PYTHONHOME"}
    for name in tuple(env):
        if name in deny_names or name.startswith(deny_prefixes):
            env.pop(name)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    def step(scope, steps, name, argv, cwd=None, timeout=SHORT_SECONDS):
        phase[0] = (scope.relative_to(out) / name).as_posix()
        sample()
        log = scope / (name + ".log")
        start = time.monotonic()
        child = None
        try:
            with log.open("xb") as stream:
                child = subprocess.Popen(list(map(str, argv)), cwd=cwd or scope,
                                         env=dict(env, TMPDIR=str(scope / "tmp")), start_new_session=True,
                                         stdout=stream, stderr=subprocess.STDOUT)
                try:
                    while child.poll() is None:
                        sample()
                        remaining = timeout - (time.monotonic() - start)
                        if remaining <= 0:
                            raise GateError("step_timeout", f"{phase[0]} exceeded {timeout}s")
                        try:
                            child.wait(timeout=min(remaining, POLL_SECONDS))
                        except subprocess.TimeoutExpired:
                            pass
                    if group_exists(child.pid):
                        raise GateError("unsettled_process_group", f"{phase[0]} did not retire its complete tool group")
                finally:
                    if child.poll() is None or group_exists(child.pid):
                        stop_group(child)
            sample()
            if time.monotonic() - start > timeout:
                raise GateError("step_timeout", f"{phase[0]} exceeded {timeout}s")
            if child.returncode != 0:
                raise GateError("unexpected_exit", f"{phase[0]} returned {child.returncode}; see {log.name}")
        finally:
            if log.is_file():
                steps[name] = {"exit_code": child.returncode if child else None,
                               "log": log.relative_to(out).as_posix(), "log_sha256": digest(log),
                               "seconds": round(time.monotonic() - start, 3), "limit_seconds": timeout}
        text = log.read_bytes().decode("utf-8", errors="strict")
        no_diagnostics(text)
        return text

    phase[0] = "source_and_tools"
    pins = {**FROZEN_PINS, **NEW_PINS}
    if (tuple(COUNTS)[:2] != ("checks", "cycles") or len(COUNTS) != 29
            or len(FROZEN_PINS) != 13 or len(pins) != 16 or len(RTL) != 15
            or set(FROZEN_PINS) != {path.as_posix() for path in DEPENDENCIES}
            or set(NEW_PINS) != {PRODUCT.as_posix(), BENCH.as_posix(), CPP.as_posix()}
            or set(pins) != {path.as_posix() for path in (*RTL, CPP)}
            or manifest_sha(FROZEN_PINS) != FROZEN_SHA256 or manifest_sha(pins) != SOURCE_LEDGER_SHA256):
        raise GateError("invalid_source_scope", "runner differs from the measured native AXI banked SECDED patrol closure")
    source_paths = {role: ROOT / role for role in (*pins, RUNNER.as_posix())}
    if any(path.resolve(strict=True) != path or not path.is_file() for path in source_paths.values()):
        raise GateError("unsealed_input", "expected direct checkout files")
    sources = fingerprints(source_paths)
    if len(sources) != 17 or any(sources[role] != sha for role, sha in pins.items()):
        raise GateError("changed_input", "native AXI banked SECDED patrol source differs from sealed bytes")
    (verilator, make, cxx, git), tool_paths, tool_hashes = configure_tools(args)
    steps = receipt["steps"]
    receipt.update(source_sha256=sources, tool_sha256=tool_hashes,
                   frozen_dependency_sha256=FROZEN_SHA256, source_ledger_sha256=SOURCE_LEDGER_SHA256,
                   rejected_strict_diagnostic_controls=rejects(no_diagnostics, {
                       "verilator_warning": "%Warning-WIDTH: unlisted diagnostic\n",
                       "verilator_error": "%Error: unlisted diagnostic\n",
                       "verilator_fatal": "%Fatal: unlisted diagnostic\n",
                       "host_warning": "file.cpp:1:1: warning: unlisted diagnostic\n",
                   }))
    (out / "tmp").mkdir()
    git_cmd = [git, "--no-optional-locks", "-C", ROOT, "-c", "core.fsmonitor=false",
               "-c", "core.untrackedCache=false"]

    def clean_checkout(stage):
        subdir = step(out, steps, f"git-root-{stage}", [*git_cmd, "rev-parse", "--show-toplevel"], timeout=15)
        head = step(out, steps, f"git-head-{stage}", [*git_cmd, "rev-parse", "--verify", "HEAD"], timeout=15)
        dirty = step(out, steps, f"git-status-{stage}",
                     [*git_cmd, "status", "--porcelain=v1", "--untracked-files=all"], timeout=15)
        if subdir != str(ROOT) + "\n" or re.fullmatch(r"[a-f0-9]{40}\n", head) is None or dirty:
            raise GateError("dirty_checkout", "a clean exact Git checkout is required")
        return head.rstrip("\n")

    checkout_head = clean_checkout("before")
    receipt["checkout_head"] = checkout_head
    if step(out, steps, "verilator-version", [verilator, "--version"], timeout=10) != VERILATOR_VERSION + "\n":
        raise GateError("wrong_verilator", "Verilator version differs from the measured release")
    receipt["verilator_version"] = VERILATOR_VERSION
    lint_cmd, translate_cmd = commands()
    step(out, steps, "lint", [verilator, *lint_cmd])
    step(out, steps, "translate", [verilator, *translate_cmd])

    phase[0] = "bound_model"
    obj = out / "obj"
    model_files = {
        "classes": obj / f"V{TOP}_classes.mk",
        "makefile": obj / f"V{TOP}.mk",
        "manifest": obj / f"V{TOP}__verFiles.dat",
    }
    if re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", model_files["classes"].read_bytes()) != [b"0"]:
        raise GateError("parallel_or_pch_build", "generated model did not disable parallel/PCH compilation")
    model_hashes = fingerprints(model_files)
    transcript = model_files["manifest"].read_bytes().decode("utf-8", errors="strict")
    bind_model = lambda text: model_ledger(text, out, translate_cmd, pins, tool_paths)
    opened, opened_hashes = bind_model(transcript)
    receipt.update(verilator_input_sha256=opened_hashes, opened_input_ledger_sha256=OPENED_LEDGER_SHA256,
                   class_manifest_sha256=model_hashes["classes"], model_makefile_sha256=model_hashes["makefile"],
                   verfiles_sha256=model_hashes["manifest"],
                   rejected_manifest_controls=manifest_controls(bind_model, transcript),
                   verilator_command_binding={"hdl_top": TOP, "cpp": CPP.as_posix(),
                                               "cpp_sha256": sources[CPP.as_posix()],
                                               "ordered_hdl": [role.as_posix() for role in RTL]})

    phase[0] = "compile_preflight"
    sample(reserve=True)
    cxx_arg = shlex.quote(str(cxx))
    step(out, steps, "compile",
         [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
          f"CXX={cxx_arg}", f"LINK={cxx_arg}"], cwd=obj, timeout=COMPILE_SECONDS)
    phase[0] = "compiled_model"
    if any(path.suffix in (".gch", ".pch") for path in out.rglob("*")):
        raise GateError("unexpected_pch", "configured build created a precompiled header")
    if fingerprints(model_files) != model_hashes:
        raise GateError("changed_model", "serial build changed bound translation output")
    driver = obj / f"{CPP.stem}.d"
    compiled_driver(driver.read_bytes().decode("utf-8", errors="strict"))
    binary = obj / f"V{TOP}"
    binary_sha, driver_sha = digest(binary), digest(driver)

    result = step(out, steps, "simulate", [binary])
    phase[0] = "bound_result"
    observed = counters(result)
    controls = result_controls(result)
    if clean_checkout("after") != checkout_head:
        raise GateError("changed_checkout", "checkout HEAD changed while running")
    phase[0] = "postflight"
    sample()
    if (fingerprints(source_paths) != sources or fingerprints(tool_paths) != tool_hashes
            or fingerprints(opened) != opened_hashes or fingerprints(model_files) != model_hashes
            or digest(driver) != driver_sha or digest(binary) != binary_sha
            or any(digest(out / record["log"]) != record["log_sha256"] for record in steps.values())):
        raise GateError("binding_changed_after_run", "a bound source, tool, binary, manifest or log changed")
    receipt.update(assertions_enabled=True, counts=observed, binary_sha256=binary_sha,
                   cpp_dependency_manifest_sha256=driver_sha, rejected_result_controls=controls)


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
        "scope": "Opt-in aligned unlocked 64-byte INCR AXI over banked SECDED patrol. Two internal read credits "
                 "within one accepted burst remain booked until actual ordered R, and the next AR waits for that burst "
                 "to drain. Genuine younger physical read, guarded masked B and peer refresh while older repair is "
                 "owed, a same-beat fence, the last legal 4 GiB-aperture beat, and directional geometry drains "
                 "without new demand (out-of-aperture DECERR before in-range page SLVERR). Modeled PHY; not general "
                 "AXI, multiple independent outstanding ARs, global order, default integration, or physical HBM.",
        "bound_direct_source": DIRECT_SOURCE, "bound_direct_tree": DIRECT_TREE,
        "bound_direct_model_sha256": DIRECT_MODEL_SHA256, "bound_direct_verfiles_sha256": DIRECT_VERFILES_SHA256,
        "bound_direct_stdout_sha256": NATIVE_STDOUT_SHA256, "assertion_flags": list(ASSERTIONS),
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
    print(f"AXI banked HBM SECDED patrol {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
