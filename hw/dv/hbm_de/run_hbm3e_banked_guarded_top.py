#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify the opt-in banked HBM guard with four real single-channel children."""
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
TARGET = "hbm3e_banked_guarded_top"
TOP = "tb_" + TARGET
LEAF = "VX_hbm3e_channel_guard_router"
PRODUCT = HBM / (LEAF + ".sv")
BANKED = "VX_" + TARGET
FACADE = HBM / (BANKED + ".sv")
BENCH = DV / (TOP + ".sv")
CPP = DV / (TOP + ".cpp")
RUNNER = DV / ("run_" + TARGET + ".py")
PRODUCTION = (
    *(HBM / f"VX_hbm3e_{name}.sv" for name in ("scheduler", "secded", "controller", "beat_guard", "guarded_top")),
    PRODUCT, FACADE,
)
RTL = (*PRODUCTION, BENCH)
FROZEN_PINS = {
    "hw/rtl/hbm3e/VX_hbm3e_scheduler.sv": "3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68",
    "hw/rtl/hbm3e/VX_hbm3e_secded.sv": "fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024",
    "hw/rtl/hbm3e/VX_hbm3e_controller.sv": "3362bed3e9e1364df63906ff096e109022154f2568e9af580cbcb8255575409b",
    "hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv": "696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv": "e32ab05d3e89b1b08c6190ca743fdc8f64ff43b4384ed2bc73801299f5af4226",
}
NEW_PINS = {
    PRODUCT.as_posix(): "80656e7418e2417443ca14787a3de4d5a5cb32cb77c0b2477f9d0474a787b250",
    FACADE.as_posix(): "a064bf23fcf7d057f67d05e8ccf3e95437198851f539d8ba3ef487279c89d5ad",
    BENCH.as_posix(): "c2cd9be818697d09b2b0ea1d3c2da43ee427c6cbcd3166fadee0357d272c6e23",
    CPP.as_posix(): "fbd8cba597c3697be359b3fd4ba877920845c5539a90103d533fa08fe75bfb87",
}
FROZEN_SHA256 = "2149945c8bc960bb57b1469bc14b77e725bf69faf74a0287600446d99f3a2ac3"
SOURCE_LEDGER_SHA256 = "cf1fa1993e6a2e73988aaa5a3f71255bd2c3fe19c2e7e6bc4a5656e53cba4e1c"
OPENED_LEDGER_SHA256 = "7e8c0e06d53b9561724c6c2f8194492bbed204231f1ff10793ca83aa5788b1c5"
DIRECT_SOURCE = "80c7b64ab5fe4caf808b90566ea6c60299144fe2"
DIRECT_TREE = "8185d94e276abfa499544c24f52b917382a8ee55"
DIRECT_MODEL_SHA256 = "73e1e297366274852d92b593b9930bc6ddace245fdd5d8dd4dfeb058afd290e4"
DIRECT_SYNTHESIS_SHA256 = "7171e30a76d5f4e72014f10da20f8ff18483c3e1237c63bad696d83b38c4a672"
NATIVE_STDOUT_SHA256 = "08ac7ac01c60b2c39c367e416f7cb75fa224ddc39140fcefd73012f167c9069c"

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
YOSYS_SLANG = "share/yosys/plugins/slang.so"
YOSYS_TOOLS = {
    YOSYS_SLANG: "7a12fdbdd08e0f515e1271d515ab5d08244959d22a9045bc9c59584f76f91f3d",
    "bin/yosys": "7c3e3396b38c129dd7485be5a0a0f0da8e495a94c8fd486059e3bea043a588d6",
    "bin/yosys-abc": "9a47b87ed0f705246d61b289669c5540a42f31203da2c7971e35baed9fdfb4cf",
    "libexec/yosys": "f530db107f363749925193a5f3964edc4de3a257a3b2465ff533ca977ad01d85",
    "libexec/yosys-abc": "6438c9642b5d1e4423f8a8e933518cc9937292e12e4f32654c0370d8cf3b5ea7",
    "lib/ld-linux-x86-64.so.2": "c5e80a563850d6ab5c2f2482e4202d9c1b71fbf44854b8c399e63527202c64e1",
    "share/yosys/techmap.v": "9cae09999a99182452bd7a2b384bdf7508e0e8a745df7044a95dd0174665d847",
}
HOST_TOOLS = {
    "make": "8a229baf64671988cfb5af43ba3070c6ce7214cf32bcf96155115559d1466fa7",
    "cxx": "6b3696e4dcb85e1c949c732a02befa50e3983ecf94ce7e8e58d9d503b954b79d",
}
VERILATOR_VERSION = "Verilator 5.050 2026-07-01 rev v5.050"
YOSYS_VERSION = "Yosys 0.71+211 (git sha1 bc7e35f27, Release, Clang /usr/bin/clang++ 21.1.8)"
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

COUNTS = {
    "checks": 1909,
    "cycles": 166,
    "host_jobs": 9,
    "same_tag_live_peak": 4,
    "first_peer_admit_mask": 14,
    "first_peer_retire_mask": 14,
    "second_peer_admit_mask": 14,
    "second_peer_retire_mask": 14,
    "held_phy_cmd": 35,
    "owed_phy_return": 47,
    "held_host": 9,
    "duplicate_blocks": 98,
    "refresh_cmd_peers": 3,
    "refresh_return_peers": 3,
    "refresh0": 3,
    "refresh1": 3,
    "refresh2": 3,
    "refresh3": 3,
    "lane0_reads": 1,
    "lane1_reads": 2,
    "lane2_reads": 3,
    "lane3_reads": 3,
    "masked_writes": 1,
    "physical_returns": 10,
    "turn_accepted": 1,
    "exact_mask_readback": 1,
}
PREFIX = "PASS " + TARGET
RESULT = re.compile(re.escape(PREFIX) + "".join(f" {name}=(0|[1-9][0-9]*)" for name in COUNTS) + r"\n")
ABC_NOTICE = 'ABC: Warning: The network is combinational (run "fraig" or "fraig_sweep").'
ABC_NOTICES = 33
CHECK_IDS = ("5", "6.4", "6.26", "7")
GENERIC_CELLS = 39063
SLANG_OK = "Build succeeded: 0 errors, 0 warnings"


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
        raise GateError("invalid_result_record", "expected one complete ordered four-lane banked HBM result")
    values = dict(zip(COUNTS, map(int, match.groups())))
    if (values != COUNTS or hash_text(text) != NATIVE_STDOUT_SHA256
            or not (values["checks"] > 0 and 0 < values["cycles"] < 4096)):
        raise GateError("changed_trajectory", "measured four-lane native trajectory changed")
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
        "unknown_field": good.replace("host_jobs=", "unexpected_jobs=", 1),
        "duplicate_field": good.replace("host_jobs=", "cycles=", 1),
        "reordered_fields": PREFIX + " " + " ".join([pair[1], pair[0], *pair[2:]]) + "\n",
        "noncanonical_zero": good.replace("host_jobs=9", "host_jobs=09", 1),
        "signed_number": good.replace("host_jobs=9", "host_jobs=+9", 1),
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
    yosys = executable(args.yosys).resolve(strict=True)
    vroot, yroot = verilator.parent.parent, yosys.parent.parent
    if verilator != vroot / "bin/verilator" or yosys != yroot / "bin/yosys":
        raise GateError("tool_layout", "expected the measured Verilator and OSS CAD Suite launchers")
    host = {"make": executable(args.make), "cxx": executable("c++")}
    vfiles = {"verilator/" + role: vroot / role for role in VERILATOR_TOOLS}
    yfiles = {"yosys/" + role: yroot / role for role in YOSYS_TOOLS}
    bind = {**host, **vfiles, **yfiles}
    expected = {**HOST_TOOLS, **{"verilator/" + k: h for k, h in VERILATOR_TOOLS.items()},
                **{"yosys/" + k: h for k, h in YOSYS_TOOLS.items()}}
    if any(p.resolve(strict=True).is_relative_to(ROOT) or not p.is_file() for p in bind.values()):
        raise GateError("tool_scope", "a pinned tool is not an external regular file")
    if fingerprints(bind) != expected:
        raise GateError("tool_bytes_changed", "selected launcher, tool binaries or measured support files differ")
    return (verilator, yosys, host["make"], host["cxx"]), bind, expected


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
    if (len(expected) != 11 or manifest_sha(expected) != OPENED_LEDGER_SHA256
            or fingerprints(loaded) != expected):
        raise GateError("model_inputs_changed", "expected eight exact checkout HDL and three Verilator inputs")
    return loaded, expected


def manifest_controls(check, text):
    command = next(line for line in text.splitlines() if line.startswith("C "))
    opened = next(line for line in text.splitlines() if line.startswith("S "))
    first, second = (p.name for p in RTL[:2])
    reordered = command.replace(first, "__first_hdl__").replace(second, first).replace("__first_hdl__", second)
    return rejects(check, {
        "wrong_actual_top": text.replace(command, command.replace(TOP, TOP + "_other", 1), 1),
        "wrong_actual_cpp": text.replace(command, command.replace(CPP.name, "other.cpp", 1), 1),
        "reordered_actual_hdl": text.replace(command, reordered, 1),
        "extra_actual_command": text + command + "\n",
        "extra_actual_open": text + opened + "\n",
        "missing_actual_open": text.replace(opened + "\n", "", 1),
    })


def synthesis_steps(leaf):
    return (
        ("read_slang", "--ignore-assertions", "--top", LEAF, str(leaf)),
        ("hierarchy", "-check", "-top", LEAF),
        ("proc",),
        ("opt",),
        ("check", "-assert"),
        ("synth", "-top", LEAF),
        ("check", "-assert"),
        ("stat",),
    )


def synthesis_script(leaf):
    # The source path is the only nonconstant argument in the Yosys script.
    # Keep the measured unquoted spelling; reject whitespace or delimiters
    # rather than relying on a second frontend's path escaping.
    if not re.fullmatch(r"/[A-Za-z0-9_/.\-]+", str(leaf)):
        raise GateError("unsupported_synthesis_path", "checkout path cannot be represented in the fixed Slang flow")
    return "; ".join(" ".join(tokens) for tokens in synthesis_steps(leaf))


def synthesis_report(text, leaf, techmap):
    run_begin = "-- Running command " + chr(96)
    run_end = "' --"
    lines = text.splitlines()
    run = [s for s in lines if s.startswith(run_begin)]
    if len(run) != 1 or not run[0].endswith(run_end):
        raise GateError("unbound_synthesis", "Yosys did not record exactly one router flow")
    parsed = tuple(tuple(shlex.split(s)) for s in run[0][len(run_begin):-len(run_end)].split(";"))
    if parsed != synthesis_steps(leaf) or digest(leaf) != NEW_PINS[PRODUCT.as_posix()]:
        raise GateError("unbound_synthesis", "router source, Slang top or exact check -assert commands differ")

    frontend = re.compile(r"^[0-9.]+\. Executing Verilog-2005 frontend: (.+)$")
    check = re.compile(r"^([0-9]+(?:\.[0-9]+)*)\. Executing CHECK pass \(checking for obvious problems\)\.$")
    slang = [i for i, line in enumerate(lines) if line == "1. Executing SLANG frontend."]
    if (len(slang) != 1 or lines[slang[0] + 1:slang[0] + 3] != ["Top level design units:", f"    {LEAF}"]
            or lines.count(SLANG_OK) != 1
            or not slang[0] < lines.index(SLANG_OK) < slang[0] + 8
            or any(line for line in lines[slang[0] + 3:lines.index(SLANG_OK)])):
        raise GateError("unbound_slang", "expected one successful diagnostic-free Slang read of the router")

    opens, reports = [], []
    abc = 0
    for i, line in enumerate(lines):
        if m := frontend.fullmatch(line):
            opens.append(Path(m[1]).resolve(strict=True))
        if m := check.fullmatch(line):
            if lines[i + 1:i + 3] != [f"Checking module {LEAF}...", "Found and reported 0 problems."]:
                raise GateError("failed_yosys_check", "a real router CHECK did not report zero problems")
            reports.append(m[1])
        if line == ABC_NOTICE:
            abc += 1
        elif line != SLANG_OK:
            no_diagnostics(line)
    summaries = [line for line in lines if line.startswith("Found and reported ")]
    stats = re.findall(r"(?m)^[ \t]+([1-9][0-9]*) cells$", text)
    design_stats = [line for line in lines if line.startswith("=== ")]
    if (opens != [techmap] or abc != ABC_NOTICES or tuple(reports) != CHECK_IDS
            or len(summaries) != len(CHECK_IDS) or stats != [str(GENERIC_CELLS)] * 2
            or design_stats != [f"=== {LEAF} ==="] * 2):
        raise GateError("changed_synthesis_receipt", "measured Slang/ABC/CHECK and generic cell records changed")
    return {
        "leaf": PRODUCT.as_posix(), "leaf_sha256": NEW_PINS[PRODUCT.as_posix()],
        "frontend": "Slang", "slang_plugin_sha256": YOSYS_TOOLS[YOSYS_SLANG],
        "geometry": {"channels": 4, "clients": 4}, "slang_errors": 0, "slang_warnings": 0,
        "template": "yosys/share/yosys/techmap.v", "template_sha256": YOSYS_TOOLS["share/yosys/techmap.v"],
        "explicit_checks_with_assert": 2, "zero_problem_checks": list(reports), "generic_cells": GENERIC_CELLS,
        "exact_abc_notice": ABC_NOTICE, "abc_notice_count": abc,
    }


def synthesis_controls(check, text):
    command = next(line for line in text.splitlines() if line.startswith("-- Running command "))
    return rejects(check, {
        "wrong_slang_top": text.replace(command, command.replace(LEAF, LEAF + "_other", 1), 1),
        "missing_slang_frontend": text.replace("1. Executing SLANG frontend.\n", "", 1),
        "nested_slang_warning": text.replace(SLANG_OK, SLANG_OK.replace("0 warnings", "1 warning"), 1),
        "extra_yosys_warning": text + "Warning: other diagnostic\n",
        "extra_abc_notice": text + ABC_NOTICE + "\n",
        "missing_measured_abc_notice": text.replace(ABC_NOTICE + "\n", "", 1),
        "missing_explicit_assert": text.replace(command, command.replace("check -assert", "check", 1), 1),
        "nonzero_problems": text.replace("Found and reported 0 problems.", "Found and reported 1 problems.", 1),
        "changed_stat": re.sub(rf"(?m)^([ \t]+){GENERIC_CELLS} cells$",
                               lambda m: f"{m[1]}{GENERIC_CELLS - 1} cells", text, count=1),
        "fatal": text + "ERROR: additional diagnostic\n",
    })


def compiled_driver(text):
    # GCC's first prerequisite is the actual C++ compiled into the object;
    # the second is the freshly generated public top header.
    tokens = shlex.split(text.replace("\\\n", " "))
    if (tokens[:3] != [f"{TOP}.o:", str(ROOT / CPP), f"V{TOP}.h"]
            or tokens.count(str(ROOT / CPP)) != 1):
        raise GateError("unbound_driver", "host compiler dependency record does not bind the fixture and model header")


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
    deny_prefixes = ("VERILATOR_", "YOSYS_", "BASH_FUNC_")
    deny_names = {"MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES", "OBJCACHE", "CC", "CXX",
                  "CFLAGS", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH",
                  "C_INCLUDE_PATH", "COMPILER_PATH", "LD_PRELOAD", "LD_LIBRARY_PATH", "LIBRARY_PATH",
                  "BASH_ENV", "ENV", "PYTHONPATH", "PYTHONHOME", "ABC"}
    for name in tuple(env):
        if name in deny_names or name.startswith(deny_prefixes):
            env.pop(name)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    def step(name, argv, cwd=out, timeout=SHORT_SECONDS, allow_synthesis=False):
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
        if not allow_synthesis:
            no_diagnostics(text)
        return text

    phase[0] = "source_and_tools"
    pins = {**FROZEN_PINS, **NEW_PINS}
    if (set(FROZEN_PINS) & set(NEW_PINS) or len(pins) != 9 or len(RTL) != 8
            or set(pins) != {p.as_posix() for p in (*RTL, CPP)}
            or manifest_sha(FROZEN_PINS) != FROZEN_SHA256 or manifest_sha(pins) != SOURCE_LEDGER_SHA256):
        raise GateError("invalid_source_scope", "runner does not describe the measured source closure")
    source_paths = {name: ROOT / name for name in (*pins, RUNNER.as_posix())}
    if any(path.resolve(strict=True) != path or not path.is_file() for path in source_paths.values()):
        raise GateError("unsealed_input", "expected direct checkout files")
    sources = fingerprints(source_paths)
    if len(sources) != 10 or any(sources[k] != h for k, h in pins.items()):
        raise GateError("changed_input", "source, model or native harness no longer has its sealed bytes")
    (verilator, yosys, make, cxx), tool_paths, tool_hashes = configure_tools(args)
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
    if step("yosys-version", [yosys, "-V"], timeout=10) != YOSYS_VERSION + "\n":
        raise GateError("wrong_yosys", "Yosys version differs from the exact measured release")
    receipt.update(verilator_version=VERILATOR_VERSION, yosys_version=YOSYS_VERSION)

    rtl = tuple(ROOT / path for path in RTL)
    lint_two = ("--language", "1800-2012", "-Wall", "--assert", "-DSIMULATION", "-DASSERTIONS",
                "--top-module", BANKED, "-GCHANNELS=2", "--Mdir", "lint-two.obj",
                *(ROOT / path for path in PRODUCTION))
    step("lint-two", [verilator, "--lint-only", *lint_two])
    fixture_common = (*COMMON, "--top-module", TOP, *rtl)
    step("lint", [verilator, "--lint-only", *fixture_common, "--Mdir", "lint.obj"])
    receipt["lint_profiles"] = {
        "two_channel_product": {"top": BANKED, "channels": 2, "step": "lint-two", "diagnostics": 0},
        "four_channel_native": {"top": TOP, "channels": 4, "step": "lint", "diagnostics": 0},
    }
    argv = ("--cc", "--exe", "--output-split", "0", *fixture_common, "--Mdir", "obj",
            "-CFLAGS", "-std=c++17", ROOT / CPP)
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
                   verilator_command_binding={"hdl_top": TOP, "cpp": CPP.as_posix(), "cpp_sha256": sources[CPP.as_posix()],
                                               "explicit_prefix": False, "ordered_hdl": [p.as_posix() for p in RTL]})

    leaf = ROOT / PRODUCT
    synth_log = out / "leaf-synthesis.tool.log"
    slang_plugin = tool_paths["yosys/" + YOSYS_SLANG]
    synth = step("leaf-synthesis", [yosys, "-Q", "-T", "-m", slang_plugin, "-l", synth_log,
                                    "-p", synthesis_script(leaf)], allow_synthesis=True)
    if synth_log.read_bytes() != synth.encode("utf-8"):
        raise GateError("unbound_synthesis_log", "Yosys logfile disagrees with the complete process transcript")
    bound_synth = lambda text: synthesis_report(text, leaf, tool_paths["yosys/share/yosys/techmap.v"].resolve(strict=True))
    receipt["synthesis"] = bound_synth(synth)
    receipt["rejected_synthesis_controls"] = synthesis_controls(bound_synth, synth)

    cxx_arg = shlex.quote(str(cxx))
    step("compile", [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                     f"CXX={cxx_arg}", f"LINK={cxx_arg}"], cwd=obj, timeout=COMPILE_SECONDS)
    if any(path.suffix in (".gch", ".pch") for path in out.rglob("*")):
        raise GateError("unexpected_pch", "configured run created a precompiled header")
    driver_manifest = obj / f"{TOP}.d"
    compiled_driver(driver_manifest.read_bytes().decode("utf-8", errors="strict"))
    driver_hash = digest(driver_manifest)
    binary = obj / f"V{TOP}"
    binary_hash = digest(binary)
    observed = counters(step("simulate", [binary]))
    phase[0] = "postflight"
    sample()
    if (fingerprints(source_paths) != sources or fingerprints(tool_paths) != tool_hashes
            or fingerprints(opened) != opened_hashes or digest(classes) != classes_hash
            or digest(manifest) != manifest_hash or digest(driver_manifest) != driver_hash or digest(binary) != binary_hash
            or digest(synth_log) != receipt["steps"]["leaf-synthesis"]["log_sha256"]):
        raise GateError("binding_changed_after_run", "a bound source, tool, model, synthesis transcript or binary changed")
    receipt.update(counts=observed, binary_sha256=binary_hash, cpp_dependency_manifest_sha256=driver_hash,
                   assertions_enabled=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True, help="new or empty directory outside the checkout")
    parser.add_argument("--verilator", default="verilator", help="exact measured Verilator 5.050 launcher")
    parser.add_argument("--make", default="make")
    parser.add_argument("--yosys", default="yosys", help="exact measured OSS CAD Suite Yosys and Slang plugin")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        parser.error("--out-dir must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    receipt = {
        "schema_version": 1,
        "scope": "opt-in four-lane banked HBM guard with independent real one-channel guard/controllers: peers "
                 "retire and refresh during bounded lane-zero physical command/return holds, equal tags on distinct "
                 "clients, same-client tag reuse after actual host acceptance, and real masked-write readback. "
                 "Separate checks cover two-lane elaboration and generic four-lane router synthesis. Modeled PHY, not "
                 "shared native controller saturation, default-system behavior, physical timing or silicon.",
        "bound_direct_source": DIRECT_SOURCE, "bound_direct_tree": DIRECT_TREE,
        "bound_direct_model_sha256": DIRECT_MODEL_SHA256, "bound_direct_stdout_sha256": NATIVE_STDOUT_SHA256,
        "bound_direct_synthesis_log_sha256": DIRECT_SYNTHESIS_SHA256,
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
    print(f"Banked HBM guard {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
