#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare the real banked and unchanged shared HBM guards under native backpressure."""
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
TARGET = "hbm3e_banked_guard_capacity"
TOP = "tb_" + TARGET + "_top"
CPP = DV / ("tb_" + TARGET + ".cpp")
BENCH = DV / (TOP + ".sv")
RUNNER = DV / ("run_" + TARGET + ".py")
PRODUCTION = tuple(HBM / f"VX_hbm3e_{name}.sv" for name in (
    "scheduler", "secded", "controller", "beat_guard", "guarded_top", "channel_guard_router", "banked_guarded_top",
))
RTL = (*PRODUCTION, BENCH)
FROZEN_PINS = {
    "hw/rtl/hbm3e/VX_hbm3e_scheduler.sv": "3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68",
    "hw/rtl/hbm3e/VX_hbm3e_secded.sv": "fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024",
    "hw/rtl/hbm3e/VX_hbm3e_controller.sv": "3362bed3e9e1364df63906ff096e109022154f2568e9af580cbcb8255575409b",
    "hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv": "696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv": "e32ab05d3e89b1b08c6190ca743fdc8f64ff43b4384ed2bc73801299f5af4226",
    "hw/rtl/hbm3e/VX_hbm3e_channel_guard_router.sv": "80656e7418e2417443ca14787a3de4d5a5cb32cb77c0b2477f9d0474a787b250",
    "hw/rtl/hbm3e/VX_hbm3e_banked_guarded_top.sv": "a064bf23fcf7d057f67d05e8ccf3e95437198851f539d8ba3ef487279c89d5ad",
}
FIXTURE_PINS = {
    BENCH.as_posix(): "ae3369313ec7f1ec9d8331df71a18a3d1fb280dac6ed84bfcd1bb35fb6fad1cd",
    CPP.as_posix(): "d428e2a8f01b5881df20307bcbc2959722dcc5871313103fa0668261b5a7da79",
}
FROZEN_SHA256 = "e800a167b94f31e34899f7d812b7b0479345edd295b2788399b5d873ccc76584"
SOURCE_LEDGER_SHA256 = "5a187ddc05fd4d3bc32cbae82c9437e9a1c803742e6371b05556d6dd859e84cd"
OPENED_LEDGER_SHA256 = "c7e402af66d8b5158aa69816acd1457447a2a8cecbe3ce4c6aaa66dc816b37af"
DIRECT_SOURCE = "0c7679c6c8915701469a035a839247b8d04e43b0"
DIRECT_TREE = "55f1fe42680e223d9c5603d02c9cdad43db06268"
MODES = {
    "banked": {
        "direct_model_sha256": "37e2a884b70e99f124785aa1af2396c9d438763e75fc6f3da871cc3018586db4",
        "direct_verfiles_sha256": "3817dd306f71f5c460f204a3c301722c71aba687df6551cbac8f8f0a26d71dc9",
        "stdout_sha256": "7da0fe95a1fa1824122a8cb18adc7910d11ff06a84d373f7c49e24fa775ddd6b",
        "counts": {
            "control": 0,
            "checks": 1035,
            "cycles": 80,
            "held_native": 35,
            "capacity_edges": 31,
            "peer_admit": 14,
            "peer_native": 14,
            "peer_phy": 14,
            "peer_host": 14,
            "peer_refresh": 14,
            "held_host0": 16,
            "phy_reads": 5,
            "native_returns": 5,
            "host_returns": 5,
        },
    },
    "shared": {
        "direct_model_sha256": "3040b183b2a43241b430b5ae4552ba53ee0b4b41eb2c67b0ac4d5327a1755d4b",
        "direct_verfiles_sha256": "28163790025972ae96cec40444aea9f5a1fd331ec40ca64d56eef747195b5b82",
        "stdout_sha256": "581028df31cc82b9dbc02c79b6485d41189f1d78fe2b41f3c8c72943f3dd4ac3",
        "counts": {
            "control": 1,
            "checks": 1210,
            "cycles": 85,
            "held_native": 37,
            "capacity_edges": 33,
            "peer_admit": 14,
            "peer_native": 0,
            "peer_phy": 0,
            "peer_host": 0,
            "peer_refresh": 14,
            "held_host0": 17,
            "phy_reads": 5,
            "native_returns": 5,
            "host_returns": 5,
        },
    },
}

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


PREFIX = "PASS " + TARGET
FIELD_ORDER = tuple(MODES["banked"]["counts"])
RESULT = re.compile(re.escape(PREFIX) + "".join(f" {name}=(0|[1-9][0-9]*)" for name in FIELD_ORDER) + r"\n")


def counters(mode, text):
    expected = MODES[mode]
    match = RESULT.fullmatch(text)
    if match is None:
        raise GateError("invalid_result_record", f"{mode} must emit exactly one complete ordered capacity result")
    values = dict(zip(FIELD_ORDER, map(int, match.groups())))
    if values != expected["counts"] or hash_text(text) != expected["stdout_sha256"]:
        raise GateError("changed_trajectory", f"{mode} native result or exact output bytes differ")
    return values


def verify_comparison(receipts):
    if tuple(receipts) != tuple(MODES):
        raise GateError("incomplete_comparison", "expected banked and then shared")
    banked, shared = (receipts[mode]["counts"] for mode in MODES)
    for index, values in enumerate((banked, shared)):
        if (values["control"] != index or not 0 < values["capacity_edges"] <= values["held_native"] < values["cycles"]
                or values["held_host0"] < 9 or values["peer_admit"] != 14 or values["peer_refresh"] != 14
                or any(values[n] != 5 for n in ("phy_reads", "native_returns", "host_returns"))):
            raise GateError("incomplete_comparison", "true blocked/native/physical/public evidence did not reconcile")
    keys = ("peer_native", "peer_phy", "peer_host")
    witness = {mode: {key: data["counts"][key] for key in keys} for mode, data in receipts.items()}
    if tuple(witness["banked"].values()) != (14, 14, 14) or tuple(witness["shared"].values()) != (0, 0, 0):
        raise GateError("incomplete_comparison", "only the banked branch may progress peer data during the exact hold")
    return witness


def result_controls(mode, text):
    counters(mode, text)
    expected = MODES[mode]["counts"]
    pairs = [f"{key}={expected[key]}" for key in FIELD_ORDER]
    return rejects(lambda candidate: counters(mode, candidate), {
        "empty": "", "duplicate": text + text, "missing_line_end": text.rstrip("\n"),
        "crlf": text.replace("\n", "\r\n"), "extra_failure": text + "Assertion failed\n",
        "wrong_model": text.replace(PREFIX, PREFIX + "_other", 1),
        "unknown_field": text.replace("capacity_edges=", "unexpected_edges=", 1),
        "duplicate_field": text.replace("capacity_edges=", "checks=", 1),
        "reordered_fields": PREFIX + " " + " ".join([pairs[1], pairs[0], *pairs[2:]]) + "\n",
        "noncanonical_number": text.replace("phy_reads=5", "phy_reads=05", 1),
        "signed_number": text.replace("phy_reads=5", "phy_reads=+5", 1),
        **{f"alter_{name}": text.replace(f" {name}={value}", f" {name}={value + 1}", 1)
           for name, value in expected.items()},
    })


def configure_tools(args):
    verilator = executable(args.verilator).resolve(strict=True)
    vroot = verilator.parent.parent
    if verilator != vroot / "bin/verilator":
        raise GateError("tool_layout", "expected the measured Verilator launcher")
    host = {"make": executable(args.make), "cxx": executable("c++")}
    vfiles = {"verilator/" + role: vroot / role for role in VERILATOR_TOOLS}
    paths = {**host, **vfiles}
    expected = {**HOST_TOOLS, **{"verilator/" + role: sha for role, sha in VERILATOR_TOOLS.items()}}
    if any(path.resolve(strict=True).is_relative_to(ROOT) or not path.is_file() for path in paths.values()):
        raise GateError("tool_scope", "a pinned tool is not an external regular file")
    if fingerprints(paths) != expected:
        raise GateError("tool_bytes_changed", "selected launcher, compiler or measured support files differ")
    return (verilator, host["make"], host["cxx"]), paths, expected


def mode_flag(mode):
    return f"-GSHARED_CONTROL=1'b{MODES[mode]['counts']['control']}"


def commands(mode):
    for path in (ROOT / role for role in (*RTL, CPP)):
        if re.fullmatch(r"/[A-Za-z0-9_./\-]+", str(path)) is None:
            raise GateError("ambiguous_tool_path", "source path cannot be represented by this Verilator command ledger")
    shaped = (*COMMON, "--top-module", TOP, mode_flag(mode), *(ROOT / role for role in RTL))
    return (
        ("--lint-only", *shaped, "--Mdir", "lint.obj"),
        ("--cc", "--exe", "--output-split", "0", *shaped, "--Mdir", "obj", "-CFLAGS", "-std=c++17", ROOT / CPP),
    )


def model_ledger(text, out, command, source_pins, bound_tools):
    recorded = [line for line in text.splitlines() if line.startswith("C ")]
    # Verilator records a single double-quoted joined command, including
    # the literal HDL apostrophe. Do not interpret the inside as a shell.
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
    if (len(opened) != 11 or manifest_sha(expected) != OPENED_LEDGER_SHA256
            or fingerprints(opened) != expected):
        raise GateError("model_inputs_changed", "expected eight exact opened checkout HDL and three Verilator inputs")
    return opened, expected


def manifest_controls(mode, check, text):
    command = next(line for line in text.splitlines() if line.startswith("C "))
    opened = next(line for line in text.splitlines() if line.startswith("S "))
    first, second = (role.name for role in RTL[:2])
    reordered = command.replace(first, "_first_hdl_").replace(second, first).replace("_first_hdl_", second)
    other = "shared" if mode == "banked" else "banked"
    return rejects(check, {
        "wrong_actual_top": text.replace(command, command.replace(TOP, TOP + "_other", 1), 1),
        "wrong_actual_cpp": text.replace(command, command.replace(CPP.name, "other.cpp", 1), 1),
        "wrong_topology": text.replace(command, command.replace(mode_flag(mode), mode_flag(other), 1), 1),
        "missing_topology": text.replace(command, command.replace(" " + mode_flag(mode), "", 1), 1),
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
            raise GateError("storage_envelope", f"{free} available raw bytes, {size} allocated bytes across both modes")

    sample(reserve=True)
    env = dict(os.environ, LC_ALL="C", PYTHONDONTWRITEBYTECODE="1", CCACHE_DISABLE="1")
    deny_prefixes = ("VERILATOR_", "BASH_FUNC_")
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
    pins = {**FROZEN_PINS, **FIXTURE_PINS}
    if (tuple(MODES) != ("banked", "shared")
            or tuple(data["counts"]["control"] for data in MODES.values()) != (0, 1)
            or any(tuple(data["counts"]) != FIELD_ORDER for data in MODES.values())
            or len(FROZEN_PINS) != 7 or len(pins) != 9 or len(RTL) != 8
            or set(FROZEN_PINS) != {role.as_posix() for role in PRODUCTION}
            or set(FIXTURE_PINS) != {BENCH.as_posix(), CPP.as_posix()}
            or set(pins) != {role.as_posix() for role in (*RTL, CPP)}
            or manifest_sha(FROZEN_PINS) != FROZEN_SHA256 or manifest_sha(pins) != SOURCE_LEDGER_SHA256):
        raise GateError("invalid_source_scope", "runner does not describe the measured identical RTL and fixture closure")
    source_paths = {name: ROOT / name for name in (*pins, RUNNER.as_posix())}
    if any(path.resolve(strict=True) != path or not path.is_file() for path in source_paths.values()):
        raise GateError("unsealed_input", "expected direct checkout files")
    sources = fingerprints(source_paths)
    if len(sources) != 10 or any(sources[name] != sha for name, sha in pins.items()):
        raise GateError("changed_input", "product RTL or native fixture differs from the sealed comparison")
    (verilator, make, cxx), tool_paths, tool_hashes = configure_tools(args)
    receipt.update(source_sha256=sources, tool_sha256=tool_hashes,
                   frozen_dependency_sha256=FROZEN_SHA256, source_ledger_sha256=SOURCE_LEDGER_SHA256,
                   rejected_strict_diagnostic_controls=rejects(no_diagnostics, {
                       "verilator_warning": "%Warning-WIDTH: unlisted diagnostic\n",
                       "verilator_error": "%Error: unlisted diagnostic\n",
                       "verilator_fatal": "%Fatal: unlisted diagnostic\n",
                       "host_warning": "file.cpp:1:1: warning: unlisted diagnostic\n",
                   }))
    (out / "tmp").mkdir()
    if step(out, receipt["steps"], "verilator-version", [verilator, "--version"], timeout=10) != VERILATOR_VERSION + "\n":
        raise GateError("wrong_verilator", "Verilator version differs from the exact measured release")
    receipt["verilator_version"] = VERILATOR_VERSION
    native_artifacts = {}
    opened_by_mode = {}
    for mode, known in MODES.items():
        phase[0] = mode + "/preflight"
        sample(reserve=True)
        scope = out / mode
        (scope / "tmp").mkdir(parents=True)
        entry = {"steps": {}, "top": TOP, "topology_parameter": mode_flag(mode),
                 "bound_direct_model_sha256": known["direct_model_sha256"],
                 "bound_direct_verfiles_sha256": known["direct_verfiles_sha256"],
                 "bound_direct_stdout_sha256": known["stdout_sha256"]}
        receipt["modes"][mode] = entry
        steps = entry["steps"]
        lint_cmd, translate_cmd = commands(mode)
        step(scope, steps, "lint", [verilator, *lint_cmd])
        step(scope, steps, "translate", [verilator, *translate_cmd])
        phase[0] = mode + "/bound_model"
        obj = scope / "obj"
        model_files = {
            "classes": obj / f"V{TOP}_classes.mk",
            "makefile": obj / f"V{TOP}.mk",
            "manifest": obj / f"V{TOP}__verFiles.dat",
        }
        classes = model_files["classes"].read_bytes()
        if re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", classes) != [b"0"]:
            raise GateError("parallel_or_pch_build", f"{mode} generated model did not disable parallel/PCH compilation")
        model_hashes = fingerprints(model_files)
        transcript = model_files["manifest"].read_bytes().decode("utf-8", errors="strict")
        bind_model = lambda text: model_ledger(text, scope, translate_cmd, pins, tool_paths)
        opened, opened_hashes = bind_model(transcript)
        opened_by_mode[mode] = opened
        entry.update(verilator_input_sha256=opened_hashes, opened_input_ledger_sha256=OPENED_LEDGER_SHA256,
                     class_manifest_sha256=model_hashes["classes"], model_makefile_sha256=model_hashes["makefile"],
                     verfiles_sha256=model_hashes["manifest"],
                     rejected_manifest_controls=manifest_controls(mode, bind_model, transcript),
                     verilator_command_binding={"hdl_top": TOP, "cpp": CPP.as_posix(),
                                                 "cpp_sha256": sources[CPP.as_posix()],
                                                 "ordered_hdl": [role.as_posix() for role in RTL]})

        phase[0] = mode + "/compile_preflight"
        sample(reserve=True)
        cxx_arg = shlex.quote(str(cxx))
        step(scope, steps, "compile",
             [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
              f"CXX={cxx_arg}", f"LINK={cxx_arg}"], cwd=obj, timeout=COMPILE_SECONDS)
        phase[0] = mode + "/compiled_model"
        if any(path.suffix in (".gch", ".pch") for path in scope.rglob("*")):
            raise GateError("unexpected_pch", f"{mode} created a precompiled header")
        if fingerprints(model_files) != model_hashes:
            raise GateError("changed_model", f"{mode} build changed the bound translation output")
        driver = obj / f"{CPP.stem}.d"
        compiled_driver(driver.read_bytes().decode("utf-8", errors="strict"))
        binary = obj / f"V{TOP}"
        binary_sha, driver_sha = digest(binary), digest(driver)
        result = step(scope, steps, "simulate", [binary])
        phase[0] = mode + "/bound_result"
        entry.update(counts=counters(mode, result), binary_sha256=binary_sha,
                     cpp_dependency_manifest_sha256=driver_sha, assertions_enabled=True,
                     rejected_result_controls=result_controls(mode, result))
        model_files.update(driver=driver, binary=binary)
        model_hashes.update(driver=driver_sha, binary=binary_sha)
        native_artifacts[mode] = (model_files, model_hashes)

    phase[0] = "postflight"
    sample()
    if fingerprints(source_paths) != sources or fingerprints(tool_paths) != tool_hashes:
        raise GateError("binding_changed_after_run", "a bound checkout file or tool changed while running")
    for mode, entry in receipt["modes"].items():
        model_files, model_hashes = native_artifacts[mode]
        if (fingerprints(opened_by_mode[mode]) != entry["verilator_input_sha256"]
                or fingerprints(model_files) != model_hashes
                or any(digest(out / step["log"]) != step["log_sha256"] for step in entry["steps"].values())):
            raise GateError("binding_changed_after_run", f"{mode} input, binary, manifest or log changed")
    witness = verify_comparison(receipt["modes"])
    receipt.update(assertions_enabled=True, comparison_peer_masks=witness,
                   counts={mode: entry["counts"] for mode, entry in receipt["modes"].items()},
                   verilator_input_sha256={mode: entry["verilator_input_sha256"]
                                           for mode, entry in receipt["modes"].items()})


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
        "scope": "Modeled PHY, identical five-read workload in two exact four-channel, one-slot profiles. "
                 "During each real lane-zero native capacity block peers admit and refresh; only the "
                 "banked children admit native peer reads, use the PHY and retire peer data before credit. Both "
                 "eventually settle all reads, separately holding lane-zero public credit. This is not a throughput "
                 "benchmark, a claim about all arbitration/workloads, default integration, or physical HBM.",
        "bound_direct_source": DIRECT_SOURCE, "bound_direct_tree": DIRECT_TREE,
        "assertion_flags": list(ASSERTIONS), "mode_order": list(MODES),
        "storage": {"free_floor_bytes": FLOOR, "required_initial_free_bytes": START, "sampled_abort_bytes": ABORT,
                    "artifact_cap_bytes": CAP, "sample_interval_seconds": POLL_SECONDS},
        "steps": {}, "modes": {},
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
    print(f"Banked/shared HBM capacity {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
