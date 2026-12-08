#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify the opt-in 33-bit global span planner over four modeled guarded RS1 lanes."""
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
TARGET = "hbm3e_banked_guarded_rs_span_service"
TOP = "tb_" + TARGET + "_top"
CPP_NAME, SV_NAME = "tb_" + TARGET + ".cpp", TOP + ".sv"
PRODUCT_NAME = "VX_" + TARGET + ".sv"
PRODUCT_MANIFEST = "banked-guarded-rs-span.json"
PROD_ROLE, SV_ROLE, CPP_ROLE = "generated-prod", "generated-sv", "generated-cpp"
RUNNER = DV / ("run_" + TARGET + ".py")
PRODUCT_GENERATOR = Path("hw/scripts/derive_hbm3e_banked_guarded_rs_span.py")
SV_GENERATOR = DV / "derive_p91_banked_guarded_rs_span_sv.py"
CPP_GENERATOR = DV / "derive_p91_banked_guarded_rs_span_cpp.py"
P80_PRODUCT = HBM / "VX_hbm3e_banked_guarded_secded_span_service.sv"
P80_BOARD = DV / "tb_hbm3e_banked_guarded_secded_span_service_top.sv"
P80_DRIVER = DV / "tb_hbm3e_banked_guarded_secded_span_service.cpp"
P82_DRIVER = DV / "tb_hbm3e_banked_guarded_rs_patrol_service.cpp"
RS_PATROL = HBM / "VX_hbm3e_banked_guarded_rs_patrol_service.sv"
RS_CODEWORD = HBM / "VX_hbm3e_banked_guarded_rs_codeword_top.sv"
SCRUB_PATROL = HBM / "VX_hbm3e_guarded_scrub_patrol.sv"
RTL = tuple(HBM / f"VX_hbm3e_{name}.sv" for name in (
    "scheduler", "secded", "symbol_ecc", "codeword_port", "codeword_channel", "beat_guard", "channel_guard_router",
    "guarded_scrub_port", "guarded_scrub_patrol", "banked_guarded_rs_codeword_top", "banked_guarded_rs_patrol_service",
))
FROZEN_PINS = {
    'hw/dv/hbm_de/tb_hbm3e_banked_guarded_rs_patrol_service.cpp': '1ae57b050e0014cac80cd60a7daa251d5e5d65eaff4bccda9f26a18c143ff4b0',
    'hw/dv/hbm_de/tb_hbm3e_banked_guarded_secded_span_service.cpp': 'd7ae47adead052a9a2ccfc4be2bbea1b0e3df051a51cd71fad0c134017b04537',
    'hw/dv/hbm_de/tb_hbm3e_banked_guarded_secded_span_service_top.sv': '49e3284864a87ebd16bd5eaf0eb2f818b11197dbeb5eacb89017dd2e51ff1cc0',
    'hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_codeword_top.sv': 'b7ec9e2ad20841eae6aeea9d754d9e31156370d6dddd8f6abefe375728414102',
    'hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_patrol_service.sv': '353b6314206e082f11cdd77115b8229e32ab172ca3cd2abf35f6255dec654e79',
    'hw/rtl/hbm3e/VX_hbm3e_banked_guarded_secded_span_service.sv': '362191d2a97d78c58ceb44d479bac8ca6a2f93e7d20aa48b7691173f9cfa2566',
    'hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv': '696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e',
    'hw/rtl/hbm3e/VX_hbm3e_channel_guard_router.sv': '80656e7418e2417443ca14787a3de4d5a5cb32cb77c0b2477f9d0474a787b250',
    'hw/rtl/hbm3e/VX_hbm3e_codeword_channel.sv': '10670caa0e67e16a651b3e5899df5811e24e02650cedfce1eeb1badd35088093',
    'hw/rtl/hbm3e/VX_hbm3e_codeword_port.sv': '7f84930fc919305c3b15d7fe379473285612f9692c00fdb4aa6d3084ca451173',
    'hw/rtl/hbm3e/VX_hbm3e_guarded_scrub_patrol.sv': '9a247656182afd5e1d15450271716f434cae44fa3272b519198c5ce75b0be71c',
    'hw/rtl/hbm3e/VX_hbm3e_guarded_scrub_port.sv': '36efff2b0c2c269cb64b9b074b655c33764b80edfe365d08de353e1d7e2fbbd5',
    'hw/rtl/hbm3e/VX_hbm3e_scheduler.sv': '3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68',
    'hw/rtl/hbm3e/VX_hbm3e_secded.sv': 'fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024',
    'hw/rtl/hbm3e/VX_hbm3e_symbol_ecc.sv': 'a7109a56706c9704bc4ffe8221fe6cbb7af52d2e3093d91a9d2751f29e65f699',
}
NEW_PINS = {
    'hw/dv/hbm_de/derive_p91_banked_guarded_rs_span_cpp.py': '40f079099b9cfb5433dd4afd3b539020c477d3ebb019e876eee9cf03968f2d45',
    'hw/dv/hbm_de/derive_p91_banked_guarded_rs_span_sv.py': 'ba93deb37903a9519a9474e9b5dffe2e591a759318c42d21a57bc067d488b211',
    'hw/scripts/derive_hbm3e_banked_guarded_rs_span.py': 'a2a7a564eda007a968ac600b0338074466d3f417a21120c9addb3245d38348e3',
}
FROZEN_SHA256 = 'a1a43b907412af7725a7fbe78939beae6eeb6ef16cbd7f6ca44e521a59b24a9e'
SOURCE_LEDGER_SHA256 = '91b5f5352f37edc8bbe88e695b8c900b1e926e86e8c177f2d20e3af4c5dbe5a3'
OPENED_LEDGER_SHA256 = '1619a33f84f0d7189bf251856021f56688f90731edc5150405dfb4ad8f62eb40'
PRODUCT_SHA256 = '374f1286db5e3ad4781e1307fbaa042c05be9ea11012ea7f44b73a8c30c88095'
PRODUCT_INVERSE_SHA256 = '75387a253921deb8c320b8096da3f03b35d657840fe9dce9903bfe3746618878'
SV_SHA256 = '57ec5e6388698eba4b65b6cfdf65c9e5776ba6ab13174461cefbae21e83b16e9'
CPP_SHA256 = 'f61d54a1e187fbb6517fac2a1b1bcceddd2f30f90e4fc82ecc7ad1b1784c7814'
SV_PROJECTION_STDOUT_SHA256 = '5d11e1a5eda0bd311b25456f08719d564e5391a5b4d3deb7f6f4ba3da5640c79'
CPP_PROJECTION_STDOUT_SHA256 = '4ffc9e00b8d99ae94ad7d668337815e381a5c7eaded5cd69a56d70b592fa4247'
DIRECT_SOURCE = 'ca04760a1063bbd9d5c3840abd2dc314a62032a4'
DIRECT_TREE = 'a13b0e0a30862c70c049ac88de0a1fb94d0f02d2'
DIRECT_MODEL_SHA256 = '1623dc25c5d00dad4e58155cc30b489418edf78fc765e67db6cae6db31e0a054'
DIRECT_VERFILES_SHA256 = 'dde026b3a7f7eedf6fef5975c0bc373f91eaed2a56de7fa23899f4e0680d15cf'
DIRECT_DRIVER_SHA256 = 'da27a503c63f2eb355e45a5a74e50e3b700735427d2b19056e73d36cfbfa8f93'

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
    "share/verilator/include/verilated_config.h": "70022b780e3a096bb00de054014abce44651bf4d588c60b6994c82451c3742f6",
    "share/verilator/include/verilatedos.h": "c84ffea20b12f0dab05260d4e64e1e7e8f99ba9eae4152ceb329c56e3590d1e7",
    "share/verilator/include/verilated_funcs.h": "d5ded32979d550ffcd00dc12131a805999d8529ad6c45f2ae8b16b343d017f89",
    "share/verilator/include/verilated.mk": "cb5f4e411dccaea1123e96fd7994c6879c38c1b3b1fdc1346bb7ef527d8aef0f",
}
DRIVER_HEADERS = tuple("verilator/share/verilator/include/" + name for name in (
    "verilated.h", "verilated_config.h", "verilatedos.h", "verilated_types.h", "verilated_funcs.h",
))
HOST_TOOLS = {
    "git": "bdb8478c6eee234a588a583721a9aa99f0731e450fb458a1fd67b57c38bf2711",
    "make": "8a229baf64671988cfb5af43ba3070c6ce7214cf32bcf96155115559d1466fa7",
    "cxx": "6b3696e4dcb85e1c949c732a02befa50e3983ecf94ce7e8e58d9d503b954b79d",
    "python": "23bc148d2b48964b621c5561ff2b81c1d9c7b717967a7491efbf12f4304882b5",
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


MODE_ORDER = ("mounted", "wrong_first")
MODE_ARGS = {"mounted": (), "wrong_first": ("--wrong-first",)}
MODE_LOG = {"mounted": "simulate-mounted", "wrong_first": "simulate-wrong-first"}
MODE_PREFIX = {
    "mounted": "PASS hbm3e_banked_guarded_rs_span_service",
    "wrong_first": "PASS hbm3e_banked_guarded_rs_span_wrong_first",
}
RESULTS = {
    'mounted': {
        'checks': 5691,
        'cycles': 430,
        'cases': 4,
        'format_accepts': 1,
        'cold_hold': 9,
        'guard_returns': 9,
        'child_launches': 8,
        'child_receipts': 8,
        'scrub_escrow': 9,
        'guard_admit': 9,
        'top_reads': 5,
        'top_quota3': 2,
        'top_end': 4294967296,
        'capped_reads': 2,
        'capped_target': 11,
        'capped_dispatched': 9,
        'capped_plan': 2147500352,
        'media_reads': 2,
        'media_writes': 1,
        'media_mask': 6,
        'join_hold': 12,
        'overlap_hold': 9,
        'corrected_reads': 1,
        'uncorrectable_reads': 1,
        'repair_acks': 1,
        'held_top': 10,
        'held_capped': 10,
        'held_media': 10,
        'held_bad': 10,
        'bad_end': 4294967360,
        'phy_returns': 10,
        'native_returns': 10,
        'refresh_total': 32,
    },
    'wrong_first': {
        'checks': 1022,
        'cycles': 63,
        'format_accepts': 1,
        'format_fault': 1,
        'held_bad_span': 59,
        'span_admits': 0,
        'span_receipts': 0,
        'guard_admits': 0,
        'phy_demand': 0,
        'closed_ref0': 1,
        'closed_ref1': 1,
        'closed_ref2': 1,
        'closed_ref3': 1,
    },
}
NATIVE_STDOUT_SHA256 = {
    'mounted': 'e950aefbb313ce6409c4e46f69d991a6bb6e032b75e82334cca4db7f1ba67d09',
    'wrong_first': '1a7a1bfc98ca1d8e7f2133fb7f5807e0154182353e749ea47b13efeabd3f076c',
}


def counters(mode, text):
    baseline = RESULTS[mode]
    pattern = re.escape(MODE_PREFIX[mode]) + "".join(f" {k}=(0|[1-9][0-9]*)" for k in baseline) + r"\n"
    match = re.fullmatch(pattern, text)
    if match is None:
        raise GateError("invalid_result_record", f"{mode}: expected one ordered banked RS1 global span result")
    v = dict(zip(baseline, map(int, match.groups())))
    if v != baseline or hash_text(text) != NATIVE_STDOUT_SHA256[mode] or not (v["checks"] > 0 and 0 < v["cycles"] < 5000):
        raise GateError("changed_trajectory", f"{mode}: exact native span, repair or format trajectory differs")
    if mode == "mounted":
        valid = (
            len(v) == 33 and v["cases"] == 4 and v["cold_hold"] >= 8
            and v["guard_returns"] == v["scrub_escrow"] == v["guard_admit"] == 9
            and v["child_launches"] == v["child_receipts"] == 8
            and (v["top_reads"], v["top_quota3"], v["top_end"], v["bad_end"]) == (5, 2, 0x100000000, 0x100000040)
            and (v["capped_reads"], v["capped_target"], v["capped_dispatched"], v["capped_plan"])
            == (2, 11, 9, 0x80004140)
            and (v["media_reads"], v["media_writes"], v["media_mask"]) == (2, 1, 6)
            and v["corrected_reads"] == v["uncorrectable_reads"] == v["repair_acks"] == 1
            and v["native_returns"] == v["phy_returns"]
            == v["top_reads"] + v["capped_reads"] + v["media_reads"] + v["media_writes"] == 10
            and min(v[k] for k in ("join_hold", "overlap_hold", "held_top", "held_capped", "held_media", "held_bad")) > 0
            and v["refresh_total"] >= 4
        )
    else:
        valid = (
            len(v) == 13 and v["format_fault"] == 1 and v["held_bad_span"] >= 8
            and not any(v[k] for k in ("span_admits", "span_receipts", "guard_admits", "phy_demand"))
            and all(v["closed_ref"+str(lane)] > 0 for lane in range(4))
        )
    if not valid or v["format_accepts"] != 1:
        raise GateError("incomplete_evidence", f"{mode}: exact physical, capped span or closed-format evidence did not reconcile")
    return v


def expected_stdout(mode):
    return MODE_PREFIX[mode] + " " + " ".join(f"{k}={v}" for k, v in RESULTS[mode].items()) + "\n"


def result_controls(mode, text):
    counters(mode, text)
    pairs = [f"{key}={value}" for key, value in RESULTS[mode].items()]
    other = "wrong_first" if mode == "mounted" else "mounted"
    cases = {
        "empty": "", "duplicate": text + text, "missing_line_end": text.rstrip("\n"),
        "crlf": text.replace("\n", "\r\n"), "extra_failure": text + "Assertion failed\n",
        "wrong_model": text.replace(MODE_PREFIX[mode], MODE_PREFIX[mode] + "_other", 1),
        "other_mode_result": expected_stdout(other),
        "unknown_field": text.replace("format_accepts=", "unknown_format=", 1),
        "duplicate_field": text.replace("format_accepts=", "cycles=", 1),
        "reordered_fields": MODE_PREFIX[mode] + " " + " ".join([pairs[1], pairs[0], *pairs[2:]]) + "\n",
        "noncanonical_number": text.replace("format_accepts=1", "format_accepts=01", 1),
        "signed_number": text.replace("format_accepts=1", "format_accepts=+1", 1),
        **{f"alter_{name}": text.replace(f" {name}={value}", f" {name}={value + 1}", 1)
           for name, value in RESULTS[mode].items()},
    }
    if mode == "mounted":
        cases["truncated_top_end"] = text.replace(f" top_end={RESULTS[mode]['top_end']}", " top_end=0", 1)
    return rejects(lambda result: counters(mode, result), cases)


def configure_tools(args):
    verilator = executable(args.verilator).resolve(strict=True)
    vroot = verilator.parent.parent
    if verilator != vroot / "bin/verilator":
        raise GateError("tool_layout", "expected the measured Verilator launcher")
    host = {"make": executable(args.make), "cxx": executable("c++"), "git": executable("git"),
            "python": executable("python3")}
    vfiles = {"verilator/" + role: vroot / role for role in VERILATOR_TOOLS}
    paths = {**host, **vfiles}
    expected = {**HOST_TOOLS, **{"verilator/" + role: sha for role, sha in VERILATOR_TOOLS.items()}}
    if any(path.resolve(strict=True).is_relative_to(ROOT) or not path.is_file() for path in paths.values()):
        raise GateError("tool_scope", "a pinned tool is not an external regular file")
    if fingerprints(paths) != expected:
        raise GateError("tool_bytes_changed", "selected launcher, compiler or measured support files differ")
    return (verilator, host["make"], host["cxx"], host["git"], host["python"]), paths, expected


def commands(product, board, cpp):
    parts = (*(ROOT / role for role in RTL), product, board)
    for path in (*parts, cpp):
        if re.fullmatch(r"/[A-Za-z0-9_./\-]+", str(path)) is None:
            raise GateError("ambiguous_tool_path", "source path cannot be represented by the exact Verilator command ledger")
    shaped = (*COMMON, "--top-module", TOP, *parts)
    return (
        (*shaped, "--lint-only", "--Mdir", "lint.obj"),
        ("--cc", "--exe", "--output-split", "0", *shaped, "--Mdir", "obj", "-CFLAGS", "-std=c++17", cpp),
    )


def model_ledger(text, command, source_pins, product, board, bound_tools):
    recorded = [line for line in text.splitlines() if re.match(r"^C\b", line)]
    expected_command = 'C "' + " ".join(map(str, command)) + '"'
    if recorded != [expected_command]:
        raise GateError("unbound_translation", "parameters, top, driver or ordered HDL inputs differ")
    expected = {"repository/" + role.as_posix(): source_pins[role.as_posix()] for role in RTL}
    expected[PROD_ROLE + "/" + PRODUCT_NAME] = PRODUCT_SHA256
    expected[SV_ROLE + "/" + SV_NAME] = SV_SHA256
    expected.update({"verilator/" + role: sha for role, sha in VERILATOR_OPENED.items()})
    paths = {ROOT / role: "repository/" + role.as_posix() for role in RTL}
    paths[product] = PROD_ROLE + "/" + PRODUCT_NAME
    paths[board] = SV_ROLE + "/" + SV_NAME
    paths.update({bound_tools["verilator/" + role].resolve(strict=True): "verilator/" + role
                  for role in VERILATOR_OPENED})
    opened = {}
    for line in text.splitlines():
        if not re.match(r"^S\b", line):
            continue
        words = shlex.split(line)
        if len(words) != 9 or words[0] != "S" or any(not word.isdecimal() for word in words[1:7]):
            raise GateError("unbound_open", "malformed opened-source record")
        path = Path(words[-1])
        role = paths.get(path)
        if (role is None or role in opened or not path.is_file()
                or path.resolve(strict=True) != path or int(words[1]) != path.stat().st_size):
            raise GateError("unbound_open", "extra, duplicated, non-canonical or changed actual opened input")
        opened[role] = path
    if (len(opened) != 16 or len(paths) != 16 or manifest_sha(expected) != OPENED_LEDGER_SHA256
            or fingerprints(opened) != expected):
        raise GateError("model_inputs_changed", "expected exact checkout HDL, generated product and board, and Verilator inputs")
    return opened, expected


def manifest_controls(check, text):
    command = next(line for line in text.splitlines() if line.startswith("C "))
    opened = next(line for line in text.splitlines() if line.startswith("S "))
    first, second = (role.name for role in RTL[:2])
    reordered = command.replace(first, "_first_hdl_").replace(second, first).replace("_first_hdl_", second)
    words = shlex.split(opened)
    resized = opened.replace(words[1], str(int(words[1]) + 1), 1)
    return rejects(check, {
        "wrong_actual_top": text.replace(command, command.replace(TOP, TOP + "_other", 1), 1),
        "wrong_actual_cpp": text.replace(command, command.replace(CPP_NAME, "other.cpp", 1), 1),
        "wrong_generated_board": text.replace(command, command.replace(SV_NAME, "other_board.sv", 1), 1),
        "wrong_generated_product": text.replace(command, command.replace(PRODUCT_NAME, "other_product.sv", 1), 1),
        "wrong_frontend_mode": text.replace(command, command.replace(" -DSIMULATION", "", 1), 1),
        "assertions_disabled": text.replace(command, command.replace(" --assert", "", 1), 1),
        "reordered_actual_hdl": text.replace(command, reordered, 1),
        "extra_actual_command": text + command + "\n",
        "extra_actual_open": text + opened + "\n",
        "missing_actual_open": text.replace(opened + "\n", "", 1),
        "resized_actual_open": text.replace(opened, resized, 1),
    })


def compiled_driver(text, cpp, tool_paths):
    words = shlex.split(text.replace("\\\n", " "))
    expected = [f"{cpp.stem}.o:", str(cpp), f"V{TOP}.h",
                *(str(tool_paths[role]) for role in DRIVER_HEADERS)]
    if words != expected:
        raise GateError("unbound_driver", "actual compiler dependency record changed generated C++, model header or runtime")


def checked_projection(directory, expected):
    paths = {name: directory / name for name in expected}
    if (sorted(p.name for p in directory.iterdir()) != sorted(paths)
            or any(p.resolve(strict=True) != p or not p.is_file() for p in paths.values())
            or fingerprints(paths) != expected):
        raise GateError("generated_fixture_drift", f"source-bound output {directory.name} changed")
    return paths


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
    if (len(FROZEN_PINS) != 15 or len(NEW_PINS) != 3 or len(pins) != 18 or len(RTL) != 11
            or set(FROZEN_PINS) & set(NEW_PINS)
            or set(FROZEN_PINS) != {p.as_posix() for p in (*RTL, P80_PRODUCT, P80_BOARD, P80_DRIVER, P82_DRIVER)}
            or set(NEW_PINS) != {p.as_posix() for p in (PRODUCT_GENERATOR, SV_GENERATOR, CPP_GENERATOR)}
            or not {p.as_posix() for p in (RS_PATROL, RS_CODEWORD, SCRUB_PATROL)}.issubset(FROZEN_PINS)
            or manifest_sha(FROZEN_PINS) != FROZEN_SHA256 or manifest_sha(pins) != SOURCE_LEDGER_SHA256
            or tuple(RESULTS) != MODE_ORDER or tuple(NATIVE_STDOUT_SHA256) != MODE_ORDER):
        raise GateError("invalid_source_scope", "runner differs from the measured native banked RS1 span closure")
    source_paths = {role: ROOT / role for role in (*pins, RUNNER.as_posix())}
    if any(path.resolve(strict=True) != path or not path.is_file() for path in source_paths.values()):
        raise GateError("unsealed_input", "expected direct checkout files")
    sources = fingerprints(source_paths)
    if len(sources) != 19 or any(sources[role] != sha for role, sha in pins.items()):
        raise GateError("changed_input", "native banked RS1 span source differs from sealed bytes")
    (verilator, make, cxx, git, python), tool_paths, tool_hashes = configure_tools(args)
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
    product_dir, sv_dir, cpp_dir = out / PROD_ROLE, out / SV_ROLE, out / CPP_ROLE
    prod_log = step(out, steps, "derive_product", [python, "-B", ROOT / PRODUCT_GENERATOR,
                    "--source", ROOT / P80_PRODUCT, "--rs-patrol", ROOT / RS_PATROL,
                    "--rs-codeword", ROOT / RS_CODEWORD, "--scrub-patrol", ROOT / SCRUB_PATROL,
                    "--out-dir", product_dir])
    prod_pins = {PRODUCT_NAME: PRODUCT_SHA256, PRODUCT_MANIFEST: PRODUCT_INVERSE_SHA256}
    product_files = checked_projection(product_dir, prod_pins)
    expected_product_receipt = {
        "artifact": {"filename": PRODUCT_NAME, "sha256": PRODUCT_SHA256},
        "format_version": 1, "inverse_verified": True, "recipe": "banked-rs-span-v1",
        "sources": {p.name: sources[p.as_posix()] for p in (P80_PRODUCT, RS_PATROL, RS_CODEWORD, SCRUB_PATROL)},
    }
    if (prod_log.encode() != product_files[PRODUCT_MANIFEST].read_bytes()
            or json.loads(prod_log) != expected_product_receipt):
        raise GateError("inverse_receipt_drift", "generated product did not report its exact owned source inverse")
    sv_log = step(out, steps, "derive_sv", [python, "-B", ROOT / SV_GENERATOR, ROOT / P80_BOARD, sv_dir])
    cpp_log = step(out, steps, "derive_cpp", [python, "-B", ROOT / CPP_GENERATOR, ROOT / P80_DRIVER, ROOT / P82_DRIVER, cpp_dir])
    if hash_text(sv_log) != SV_PROJECTION_STDOUT_SHA256 or hash_text(cpp_log) != CPP_PROJECTION_STDOUT_SHA256:
        raise GateError("projection_receipt_drift", "exact P91 board/C++ derivation receipt changed")
    product = product_files[PRODUCT_NAME]
    board = checked_projection(sv_dir, {SV_NAME: SV_SHA256})[SV_NAME]
    cpp = checked_projection(cpp_dir, {CPP_NAME: CPP_SHA256})[CPP_NAME]
    receipt["generated_product_sha256"] = {PROD_ROLE + "/" + name: val for name, val in prod_pins.items()}
    receipt["generated_fixture_sha256"] = {SV_ROLE + "/" + SV_NAME: SV_SHA256, CPP_ROLE + "/" + CPP_NAME: CPP_SHA256}
    receipt["fixture_derivation_sha256"] = {"product": PRODUCT_INVERSE_SHA256, "sv": SV_PROJECTION_STDOUT_SHA256,
                                            "cpp": CPP_PROJECTION_STDOUT_SHA256}
    lint_cmd, translate_cmd = commands(product, board, cpp)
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
    bind_model = lambda text: model_ledger(text, translate_cmd, pins, product, board, tool_paths)
    opened, opened_hashes = bind_model(transcript)
    receipt.update(verilator_input_sha256=opened_hashes, opened_input_ledger_sha256=OPENED_LEDGER_SHA256,
                   class_manifest_sha256=model_hashes["classes"], model_makefile_sha256=model_hashes["makefile"],
                   verfiles_sha256=model_hashes["manifest"],
                   rejected_manifest_controls=manifest_controls(bind_model, transcript),
                   verilator_command_binding={"hdl_top": TOP, "cpp": CPP_ROLE + "/" + CPP_NAME,
                                               "cpp_sha256": CPP_SHA256,
                                               "ordered_hdl": [p.as_posix() for p in RTL] +
                                                              [PROD_ROLE + "/" + PRODUCT_NAME, SV_ROLE + "/" + SV_NAME]})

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
    driver = obj / f"{cpp.stem}.d"
    driver_text = driver.read_bytes().decode("utf-8", errors="strict")
    check_driver = lambda text: compiled_driver(text, cpp, tool_paths)
    check_driver(driver_text)
    receipt["rejected_cpp_dependency_controls"] = rejects(check_driver, {
        "wrong_cpp": driver_text.replace(str(cpp), str(cpp.parent / "other.cpp"), 1),
        "other_model_header": driver_text.replace(f"V{TOP}.h", "other_model.h", 1),
        "extra_runtime_input": driver_text + "extra.h\n",
    })
    binary = obj / f"V{TOP}"
    binary_sha, driver_sha = digest(binary), digest(driver)

    mode_rows = receipt["modes"]
    for mode in MODE_ORDER:
        label, argv = MODE_LOG[mode], MODE_ARGS[mode]
        if digest(binary) != binary_sha:
            raise GateError("changed_binary_between_modes", f"{mode}: exact shared simulator changed")
        result = step(out, steps, label, [binary, *argv])
        observed = counters(mode, result)
        controls = result_controls(mode, result)
        if digest(binary) != binary_sha:
            raise GateError("changed_binary_between_modes", f"{mode}: exact shared simulator changed")
        log = steps[label]
        mode_rows[mode] = {"argv": list(argv), "counts": observed, "stdout_sha256": log["log_sha256"],
                           "binary_sha256": binary_sha, "steps": {"simulate": log},
                           "rejected_result_controls": controls}
    if tuple(mode_rows) != MODE_ORDER:
        raise GateError("changed_mode_order", "both independently reset same-binary receipts are required")
    if clean_checkout("after") != checkout_head:
        raise GateError("changed_checkout", "checkout HEAD changed while running")
    phase[0] = "postflight"
    sample()
    checked_projection(product_dir, prod_pins)
    checked_projection(sv_dir, {SV_NAME: SV_SHA256})
    checked_projection(cpp_dir, {CPP_NAME: CPP_SHA256})
    if (fingerprints(source_paths) != sources or fingerprints(tool_paths) != tool_hashes
            or fingerprints(opened) != opened_hashes or fingerprints(model_files) != model_hashes
            or digest(driver) != driver_sha or digest(binary) != binary_sha
            or any(digest(out / record["log"]) != record["log_sha256"] for record in steps.values())):
        raise GateError("binding_changed_after_run", "a bound source, tool, binary, manifest or log changed")
    receipt.update(assertions_enabled=True, counts={mode: mode_rows[mode]["counts"] for mode in MODE_ORDER},
                   binary_sha256=binary_sha, cpp_dependency_manifest_sha256=driver_sha,
                   rejected_result_controls={mode: mode_rows[mode]["rejected_result_controls"] for mode in MODE_ORDER})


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
        "scope": "Two separately reset runs of one opt-in, source-bound 33-bit span planner over four modeled "
                 "guarded RS1 lanes. The mounted run visits the legal final five aligned beats through the 4 GiB "
                 "exclusive end, checks distinct target/dispatched masks under a cap, holds a genuine repair while "
                 "a different lane reports uncorrectable, retains the joined result, and rejects an upper overrun "
                 "without data demand. A wrong first format stays closed with a held malformed span and later "
                 "correct declaration while all four lanes still refresh. No complete-device, hardware, default "
                 "integration or globally committed prefix claim.",
        "mode_order": list(MODE_ORDER), "modes": {},
        "bound_direct_source": DIRECT_SOURCE, "bound_direct_tree": DIRECT_TREE,
        "bound_direct_model_sha256": DIRECT_MODEL_SHA256, "bound_direct_verfiles_sha256": DIRECT_VERFILES_SHA256,
        "bound_direct_stdout_sha256": NATIVE_STDOUT_SHA256, "bound_direct_cpp_dependency_sha256": DIRECT_DRIVER_SHA256,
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
    print(f"Banked HBM RS1 global span {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
