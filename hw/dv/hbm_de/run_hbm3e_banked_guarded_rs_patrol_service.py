#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify the opt-in banked RS1 patrol service using real guarded modeled codeword PHY transactions."""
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
TARGET = "hbm3e_banked_guarded_rs_patrol_service"
TOP = "tb_" + TARGET + "_top"
CPP = DV / ("tb_" + TARGET + ".cpp")
BENCH = DV / (TOP + ".sv")
RUNNER = DV / ("run_" + TARGET + ".py")
PRODUCT = HBM / ("VX_" + TARGET + ".sv")
DEPENDENCIES = tuple(HBM / f"VX_hbm3e_{name}.sv" for name in (
    "scheduler", "secded", "symbol_ecc", "codeword_port", "codeword_channel", "beat_guard",
    "channel_guard_router", "guarded_scrub_port", "guarded_scrub_patrol", "banked_guarded_rs_codeword_top",
))
RTL = (*DEPENDENCIES, PRODUCT, BENCH)
FROZEN_PINS = {
    "hw/rtl/hbm3e/VX_hbm3e_scheduler.sv": "3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68",
    "hw/rtl/hbm3e/VX_hbm3e_secded.sv": "fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024",
    "hw/rtl/hbm3e/VX_hbm3e_symbol_ecc.sv": "a7109a56706c9704bc4ffe8221fe6cbb7af52d2e3093d91a9d2751f29e65f699",
    "hw/rtl/hbm3e/VX_hbm3e_codeword_port.sv": "7f84930fc919305c3b15d7fe379473285612f9692c00fdb4aa6d3084ca451173",
    "hw/rtl/hbm3e/VX_hbm3e_codeword_channel.sv": "10670caa0e67e16a651b3e5899df5811e24e02650cedfce1eeb1badd35088093",
    "hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv": "696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e",
    "hw/rtl/hbm3e/VX_hbm3e_channel_guard_router.sv": "80656e7418e2417443ca14787a3de4d5a5cb32cb77c0b2477f9d0474a787b250",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_scrub_port.sv": "36efff2b0c2c269cb64b9b074b655c33764b80edfe365d08de353e1d7e2fbbd5",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_scrub_patrol.sv": "9a247656182afd5e1d15450271716f434cae44fa3272b519198c5ce75b0be71c",
    "hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_codeword_top.sv": "b7ec9e2ad20841eae6aeea9d754d9e31156370d6dddd8f6abefe375728414102",
}
NEW_PINS = {
    PRODUCT.as_posix(): "353b6314206e082f11cdd77115b8229e32ab172ca3cd2abf35f6255dec654e79",
    BENCH.as_posix(): "07afaead745cb7886feda8443d3cd655707f811ee6151de94446079b6e3592a5",
    CPP.as_posix(): "1ae57b050e0014cac80cd60a7daa251d5e5d65eaff4bccda9f26a18c143ff4b0",
}
FROZEN_SHA256 = "52690c798bc7864fcd393eb380c1aacbf765535526a8066f5ce51dbd9b8f9264"
SOURCE_LEDGER_SHA256 = "290823e38f3f82b87d7ba3c30316c7c559f8b6168d48e8e82dc285c80ed724df"
OPENED_LEDGER_SHA256 = "bed1028fa96808829bb94de9d3c1e45687747082c07fa92eee163f8c4f4276d4"
DIRECT_SOURCE = "dbce7078ee9a618305205bc04c2407a3e1186531"
DIRECT_TREE = "6d5973d52f8c012926a95e2688299281d0b97b8d"
DIRECT_MODEL_SHA256 = "291995e21ca615f52cccc357b3b7c267cae67dcb7d8c4a99d730064d5c8014f6"
DIRECT_VERFILES_SHA256 = "8647b5c223c80e07582f1737a099dca58db6c8d5ef17b206c61765df80110288"
NATIVE_STDOUT_SHA256 = "6a09c0930a1a1ce716c20fcdad9745bd563fd15551e480b51bdca0ccabb06767"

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
    "checks": 6016,
    "cycles": 501,
    "mount": 1,
    "closed_edges": 51,
    "closed_refresh": 4,
    "total_refresh": 40,
    "run_mask": 7,
    "raw_mask": 7,
    "retired_mask": 7,
    "fg_admits": 2,
    "fg_retires": 2,
    "held_fg": 88,
    "pause": 1,
    "resume": 1,
    "pause_while_owed": 2,
    "duplicate_hold": 14,
    "raw_deferral": 12,
    "peer_clean": 1,
    "repair_while_held": 1,
    "corrected": 1,
    "uncorrectable": 1,
    "repair_acks": 1,
    "held0": 13,
    "held1": 21,
    "held2": 13,
    "native_returns": 6,
    "physical_returns": 6,
    "failed_addr": 809536768,
}
PREFIX = "PASS " + TARGET
RESULT = re.compile(re.escape(PREFIX) + "".join(f" {name}=(0|[1-9][0-9]*)" for name in COUNTS) + r"\n")


def counters(text):
    match = RESULT.fullmatch(text)
    if match is None:
        raise GateError("invalid_result_record", "expected exactly one complete ordered banked RS1 patrol result")
    values = dict(zip(COUNTS, map(int, match.groups())))
    if values != COUNTS or hash_text(text) != NATIVE_STDOUT_SHA256:
        raise GateError("changed_trajectory", "measured native RS1 patrol trajectory or exact output bytes differ")
    if (values["mount"] != 1 or values["closed_refresh"] != 4
            or not values["run_mask"] == values["raw_mask"] == values["retired_mask"] == 7
            or not values["fg_admits"] == values["fg_retires"] == 2
            or not values["native_returns"] == values["physical_returns"] == 6
            or not values["pause"] == values["resume"] == values["uncorrectable"] == values["repair_acks"] == 1
            or not values["peer_clean"] == values["repair_while_held"] == 1
            or not 0 < values["pause_while_owed"] < values["raw_deferral"] <= values["duplicate_hold"]
            or values["raw_deferral"] != 12):
        raise GateError("incomplete_evidence", "actual mount, localized raw pressure or independent typed/native debt did not reconcile")
    return values


def result_controls(text):
    counters(text)
    pairs = [f"{key}={value}" for key, value in COUNTS.items()]
    return rejects(counters, {
        "empty": "", "duplicate": text + text, "missing_line_end": text.rstrip("\n"),
        "crlf": text.replace("\n", "\r\n"), "extra_failure": text + "Assertion failed\n",
        "wrong_model": text.replace(PREFIX, PREFIX + "_other", 1),
        "unknown_field": text.replace("mount=", "unknown_mount=", 1),
        "duplicate_field": text.replace("mount=", "cycles=", 1),
        "reordered_fields": PREFIX + " " + " ".join([pairs[1], pairs[0], *pairs[2:]]) + "\n",
        "noncanonical_number": text.replace("repair_acks=1", "repair_acks=01", 1),
        "signed_number": text.replace("repair_acks=1", "repair_acks=+1", 1),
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
    if (len(opened) != 15 or manifest_sha(expected) != OPENED_LEDGER_SHA256
            or fingerprints(opened) != expected):
        raise GateError("model_inputs_changed", "expected twelve exact opened checkout HDL and three Verilator inputs")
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
    if (tuple(COUNTS)[:2] != ("checks", "cycles") or len(COUNTS) != 28
            or len(FROZEN_PINS) != 10 or len(pins) != 13 or len(RTL) != 12
            or set(FROZEN_PINS) != {path.as_posix() for path in DEPENDENCIES}
            or set(NEW_PINS) != {PRODUCT.as_posix(), BENCH.as_posix(), CPP.as_posix()}
            or set(pins) != {path.as_posix() for path in (*RTL, CPP)}
            or manifest_sha(FROZEN_PINS) != FROZEN_SHA256 or manifest_sha(pins) != SOURCE_LEDGER_SHA256):
        raise GateError("invalid_source_scope", "runner differs from the measured native RS1 patrol closure")
    source_paths = {role: ROOT / role for role in (*pins, RUNNER.as_posix())}
    if any(path.resolve(strict=True) != path or not path.is_file() for path in source_paths.values()):
        raise GateError("unsealed_input", "expected direct checkout files")
    sources = fingerprints(source_paths)
    if len(sources) != 14 or any(sources[role] != sha for role, sha in pins.items()):
        raise GateError("changed_input", "native RS1 patrol source differs from sealed bytes")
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
        "scope": "Opt-in RS1 patrol on three active patrol lanes, with real modeled refresh on all four while "
                 "unarmed and closed, then one accepted RS1 mount. Actual same-tag lane-specific Pause/Resume, raw "
                 "unaccepted duplicate foreground pressure with no hints, and one exact independently credited "
                 "repair while a peer receipt remains held. Separate genuine uncorrectable read gives generic "
                 "media status without rewrite. Modeled codeword PHY only: not wrong-format rejection, a format "
                 "probe, device-level Chipkill, default integration, or physical HBM qualification.",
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
    print(f"Banked HBM RS1 patrol {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
