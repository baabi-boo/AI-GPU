#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify bounded AXI and global span work in one modeled guarded RS1 domain."""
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
TARGET = "hbm3e_axi_banked_guarded_rs_span_top"
TOP = "tb_" + TARGET
CPP_NAME, SV_NAME = TOP + ".cpp", TOP + ".sv"
PRODUCT_NAME = "VX_" + TARGET + ".sv"
PRODUCT_MANIFEST = "axi-banked-guarded-rs-span.json"
P91_PRODUCT_NAME = "VX_hbm3e_banked_guarded_rs_span_service.sv"
P91_PRODUCT_MANIFEST = "banked-guarded-rs-span.json"
P91_PROD_ROLE, PROD_ROLE, SV_ROLE, CPP_ROLE = "p91-prod", "generated-prod", "generated-sv", "generated-cpp"
RUNNER = DV / ("run_" + TARGET + ".py")
PRODUCT_GENERATOR = Path("hw/scripts/derive_hbm3e_axi_banked_guarded_rs_span.py")
SV_GENERATOR = DV / "derive_p92_axi_banked_guarded_rs_span_sv.py"
CPP_GENERATOR = DV / "derive_p92_axi_banked_guarded_rs_span_cpp.py"
P91_PRODUCT_GENERATOR = Path("hw/scripts/derive_hbm3e_banked_guarded_rs_span.py")
P91_SV_GENERATOR = DV / "derive_p91_banked_guarded_rs_span_sv.py"
P91_CPP_GENERATOR = DV / "derive_p91_banked_guarded_rs_span_cpp.py"
P90_PRODUCT = HBM / "VX_hbm3e_axi_banked_guarded_rs_patrol_top.sv"
P90_SV_GENERATOR = DV / "derive_p90_axi_banked_guarded_rs_patrol_sv.py"
P90_CPP_GENERATOR = DV / "derive_p90_axi_banked_guarded_rs_patrol_cpp.py"
P80_PRODUCT = HBM / "VX_hbm3e_banked_guarded_secded_span_service.sv"
P80_BOARD = DV / "tb_hbm3e_banked_guarded_secded_span_service_top.sv"
P80_DRIVER = DV / "tb_hbm3e_banked_guarded_secded_span_service.cpp"
P82_DRIVER = DV / "tb_hbm3e_banked_guarded_rs_patrol_service.cpp"
P83_BOARD = DV / "tb_hbm3e_axi_banked_guarded_secded_patrol_top.sv"
P83_DRIVER = DV / "tb_hbm3e_axi_banked_guarded_secded_patrol_top.cpp"
RS_PATROL = HBM / "VX_hbm3e_banked_guarded_rs_patrol_service.sv"
RS_CODEWORD = HBM / "VX_hbm3e_banked_guarded_rs_codeword_top.sv"
SCRUB_PATROL = HBM / "VX_hbm3e_guarded_scrub_patrol.sv"
RTL = tuple(HBM / f"VX_hbm3e_{name}.sv" for name in (
    "scheduler", "secded", "symbol_ecc", "codeword_port", "codeword_channel", "beat_guard", "channel_guard_router",
    "guarded_scrub_port", "guarded_scrub_patrol", "banked_guarded_rs_codeword_top", "banked_guarded_rs_patrol_service",
    "axi", "axi_guarded", "axi_guarded_read_ahead",
))
FROZEN_PINS = {
    'hw/dv/hbm_de/derive_p90_axi_banked_guarded_rs_patrol_cpp.py': '9d3625389d311fb02221481ae369c95035e15f1acc7c9dfb2a107ef7fcc3d027',
    'hw/dv/hbm_de/derive_p90_axi_banked_guarded_rs_patrol_sv.py': '2e858815dfe9e4606b50449d2256ccde01c72f5659334d93a6ac465c95bbb7ee',
    'hw/dv/hbm_de/derive_p91_banked_guarded_rs_span_cpp.py': '40f079099b9cfb5433dd4afd3b539020c477d3ebb019e876eee9cf03968f2d45',
    'hw/dv/hbm_de/derive_p91_banked_guarded_rs_span_sv.py': 'ba93deb37903a9519a9474e9b5dffe2e591a759318c42d21a57bc067d488b211',
    'hw/dv/hbm_de/tb_hbm3e_axi_banked_guarded_secded_patrol_top.cpp': 'b48d1954bf426be058a44c269e4e250defc4fbdd8ddb5aacee2ad1659b42199d',
    'hw/dv/hbm_de/tb_hbm3e_axi_banked_guarded_secded_patrol_top.sv': 'a3f0fd9dc784172b19e56d2959b6ed8b8372622f0dee71389b09e9c165256cfd',
    'hw/dv/hbm_de/tb_hbm3e_banked_guarded_rs_patrol_service.cpp': '1ae57b050e0014cac80cd60a7daa251d5e5d65eaff4bccda9f26a18c143ff4b0',
    'hw/dv/hbm_de/tb_hbm3e_banked_guarded_secded_span_service.cpp': 'd7ae47adead052a9a2ccfc4be2bbea1b0e3df051a51cd71fad0c134017b04537',
    'hw/dv/hbm_de/tb_hbm3e_banked_guarded_secded_span_service_top.sv': '49e3284864a87ebd16bd5eaf0eb2f818b11197dbeb5eacb89017dd2e51ff1cc0',
    'hw/rtl/hbm3e/VX_hbm3e_axi.sv': '32719b8d9a1e4f7a5ca25e8d544a04fb395edd0c716580b971da5f2a89480626',
    'hw/rtl/hbm3e/VX_hbm3e_axi_banked_guarded_rs_patrol_top.sv': '160114a990180f7ad8625a84f5b493a11b0c22c8cb53e0a599bb2d2ccc44e0d4',
    'hw/rtl/hbm3e/VX_hbm3e_axi_guarded.sv': 'd27524b37f042db21f6200e520277b6cd9f140629866c682c0c39aefdfedfab2',
    'hw/rtl/hbm3e/VX_hbm3e_axi_guarded_read_ahead.sv': '553c5e32b9c412072fbb622939002853fae553852dd1a54d0a8899d9669c8ce5',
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
    'hw/scripts/derive_hbm3e_banked_guarded_rs_span.py': 'a2a7a564eda007a968ac600b0338074466d3f417a21120c9addb3245d38348e3',
}
NEW_PINS = {
    'hw/dv/hbm_de/derive_p92_axi_banked_guarded_rs_span_cpp.py': '88f910bc346e086d83d3ccd581dc3a69a0d48bf058a5841dcf52fa514c98d45f',
    'hw/dv/hbm_de/derive_p92_axi_banked_guarded_rs_span_sv.py': '2ad83185f87f3f29164bcc8f7210ce26ee402a8d109c8dd52bfbb7b1d7876758',
    'hw/scripts/derive_hbm3e_axi_banked_guarded_rs_span.py': '05c661c8aa3652518180e999950e2eece0a72355fb11a3b1a93ae1462da50af2',
}
FROZEN_SHA256 = 'd2e8df078fd159869e644c7bc2ff5a9a1db610ca415cef4d741a31ae0951a639'
SOURCE_LEDGER_SHA256 = '3e24c64685d3e5e8d4e219b3ce7bccfb8c12eeea31ccdf1500b9d94f79c32d7f'
OPENED_LEDGER_SHA256 = '223456215d393620cf9d43ebeb31907fbd9c139752ba8aa31b51457585986826'
P91_PRODUCT_SHA256 = '374f1286db5e3ad4781e1307fbaa042c05be9ea11012ea7f44b73a8c30c88095'
P91_PRODUCT_INVERSE_SHA256 = '75387a253921deb8c320b8096da3f03b35d657840fe9dce9903bfe3746618878'
PRODUCT_SHA256 = '944d3223047183d14339ef1be495663d06577014b1fb952c69274e465c3f966c'
PRODUCT_INVERSE_SHA256 = '44cf96cf8c996dfeb9bc15d83d4bbe92f79af9356e88e9fda573883f601c37a4'
# Each independent recipe binds the exact output basename, content and stdout.
FIXTURE_PROJECTIONS = {
    'p90_sv': ('tb_hbm3e_axi_banked_guarded_rs_patrol_top.sv', '4fc3a723d983d5a17a2797ab97f8f722cc8b42d56d010b28712e618c55e5b5de', '910005789d778b984cff9ee01bab4a9088abf5d99c289763528a77453730922e'),
    'p90_cpp': ('tb_hbm3e_axi_banked_guarded_rs_patrol_top.cpp', '6d26b59d63c4cf82219fabb1f9683f1e40d99e65be35746e9a252db723d85522', 'e3ac23cac80d50b675151f1c8044cee58d3c55a299eca06739d8a2d605e79c62'),
    'p91_sv': ('tb_hbm3e_banked_guarded_rs_span_service_top.sv', '57ec5e6388698eba4b65b6cfdf65c9e5776ba6ab13174461cefbae21e83b16e9', '5d11e1a5eda0bd311b25456f08719d564e5391a5b4d3deb7f6f4ba3da5640c79'),
    'p91_cpp': ('tb_hbm3e_banked_guarded_rs_span_service.cpp', 'f61d54a1e187fbb6517fac2a1b1bcceddd2f30f90e4fc82ecc7ad1b1784c7814', '4ffc9e00b8d99ae94ad7d668337815e381a5c7eaded5cd69a56d70b592fa4247'),
    'p92_sv': ('tb_hbm3e_axi_banked_guarded_rs_span_top.sv', 'd1d44cb2af55de689fd60742cf9f397e48a0423b75b5005d7c1985290ed8ffea', '1c73a2b762217f1780d1e12343824171bec7ec55451039b0954e2d82d0093008'),
    'p92_cpp': ('tb_hbm3e_axi_banked_guarded_rs_span_top.cpp', 'd5c973bcd6d1742d92534af9d9cee0104f891e6e130647685953324788dd1ec5', '0f974bc356f4eaf429b625a85f8307af4f198689d357b8a935d23952827098e0'),
}
SV_SHA256 = FIXTURE_PROJECTIONS["p92_sv"][1]
CPP_SHA256 = FIXTURE_PROJECTIONS["p92_cpp"][1]
DIRECT_SOURCE = 'ae2aea539a9d3c5e0307435983c14540e085b7d3'
DIRECT_TREE = '20c61db9f708ab02ecd368a3d858b8a992a2bff0'
DIRECT_MODEL_SHA256 = '58274a7d94b951083370d9ae72bd8b0e0b171f0c54a0c9d65a20bbd7b17fdea8'
DIRECT_VERFILES_SHA256 = '098ad8f42780ffd27f92150a6eb3d93040b54bd9e93c70020842b226691d8f0c'
DIRECT_DRIVER_SHA256 = '00bfdbe392f53c6d4526e2738795ab42705ac16b04e936893e7d6c758ff7006a'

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
MODE_PREFIX = {mode: "PASS hbm3e_axi_banked_guarded_rs_span_" + mode for mode in MODE_ORDER}
RESULTS = {
    'mounted': {
        'checks': 12971,
        'cycles': 712,
        'format_accepts': 1,
        'aw': 1,
        'w': 1,
        'b': 1,
        'ar': 2,
        'r': 4,
        'lane_admits': 8,
        'native_returns': 10,
        'phy_reads': 8,
        'phy_writes': 2,
        'phy_returns': 10,
        'span_takes': 1,
        'span_results': 1,
        'span_launch': 14,
        'span_receipt': 14,
        'child_launches': 3,
        'child_results': 3,
        'scrub_escrows': 3,
        'scrub_returns': 3,
        'younger_before_repair': 1,
        'b_before_repair': 1,
        'accepted_same_beat_wait': 239,
        'full_credit_hold': 176,
        'head_hold': 11,
        'next_ar_hold': 234,
        'masked_wr_hold': 9,
        'early_w_hold': 6,
        'rmw_corrected_pulses': 1,
        'ue_r': 1,
        'ue_read_cas_hold': 150,
        'join_hold': 12,
        'span_hold': 293,
        'new_ar_during_span_hold': 1,
        'r_during_span_hold': 4,
        'peer0_ref': 5,
        'peer2_ref': 5,
        'peer3_ref': 5,
    },
    'wrong_first': {
        'checks': 1314,
        'cycles': 58,
        'format_accepts': 1,
        'format_fault': 1,
        'aw': 0,
        'w': 0,
        'ar': 0,
        'b': 0,
        'r': 0,
        'span_takes': 0,
        'span_results': 0,
        'held_malformed': 58,
        'lane_admits': 0,
        'phy_reads': 0,
        'phy_writes': 0,
        'closed_ref0': 1,
        'closed_ref1': 1,
        'closed_ref2': 1,
        'closed_ref3': 1,
    },
}
NATIVE_STDOUT_SHA256 = {
    'mounted': '43814b3ebec25eca61d9ed9e443c4aab597781dc16f6b00aa7b028ababddf348',
    'wrong_first': 'f8165e3f7346899540bd683a277dfa01ca10cc3489452cd7ab2eb88e245f98ba',
}


def counters(mode, text):
    baseline = RESULTS[mode]
    pattern = re.escape(MODE_PREFIX[mode]) + "".join(f" {k}=(0|[1-9][0-9]*)" for k in baseline) + r"\n"
    match = re.fullmatch(pattern, text)
    if match is None:
        raise GateError("invalid_result_record", f"{mode}: expected one ordered banked RS1 AXI/span result")
    v = dict(zip(baseline, map(int, match.groups())))
    if v != baseline or hash_text(text) != NATIVE_STDOUT_SHA256[mode] or not (v["checks"] > 0 and 0 < v["cycles"] < 5000):
        raise GateError("changed_trajectory", f"{mode}: exact native AXI, span, repair or format behavior differs")
    if mode == "mounted":
        valid = (
            len(v) == 39 and (v["aw"], v["w"], v["b"], v["ar"], v["r"]) == (1, 1, 1, 2, 4)
            and v["lane_admits"] == 8 and (v["phy_reads"], v["phy_writes"]) == (8, 2)
            and v["native_returns"] == v["phy_returns"] == v["phy_reads"] + v["phy_writes"] == 10
            and v["span_takes"] == v["span_results"] == 1 and v["span_launch"] == v["span_receipt"] == 14
            and v["child_launches"] == v["child_results"] == v["scrub_escrows"] == v["scrub_returns"] == 3
            and v["younger_before_repair"] == v["b_before_repair"] == v["rmw_corrected_pulses"] == v["ue_r"] == 1
            and min(v[k] for k in ("accepted_same_beat_wait", "full_credit_hold", "head_hold", "next_ar_hold",
                                   "masked_wr_hold", "ue_read_cas_hold", "join_hold", "span_hold")) >= 9
            and v["early_w_hold"] == 6 and min(v[k] for k in ("peer0_ref", "peer2_ref", "peer3_ref")) > 0
            and v["new_ar_during_span_hold"] == 1 and v["r_during_span_hold"] == v["r"]
        )
    else:
        valid = (
            len(v) == 19 and v["format_fault"] == 1 and v["held_malformed"] >= 8
            and not any(v[k] for k in ("aw", "w", "ar", "b", "r", "span_takes", "span_results",
                                       "lane_admits", "phy_reads", "phy_writes"))
            and all(v["closed_ref"+str(lane)] > 0 for lane in range(4))
        )
    if not valid or v["format_accepts"] != 1:
        raise GateError("incomplete_evidence", f"{mode}: shared guarded media, AXI result or span ownership did not reconcile")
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
        cases["aliased_span_mask"] = text.replace(f" span_receipt={RESULTS[mode]['span_receipt']}", " span_receipt=7", 1)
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


def commands(span_product, product, board, cpp):
    parts = (*(ROOT / role for role in RTL), span_product, product, board)
    for path in (*parts, cpp):
        if re.fullmatch(r"/[A-Za-z0-9_./\-]+", str(path)) is None:
            raise GateError("ambiguous_tool_path", "source path cannot be represented by the exact Verilator command ledger")
    shaped = (*COMMON, "--top-module", TOP, *parts)
    return (
        (*shaped, "--lint-only", "--Mdir", "lint.obj"),
        ("--cc", "--exe", "--output-split", "0", *shaped, "--Mdir", "obj", "-CFLAGS", "-std=c++17", cpp),
    )


def model_ledger(text, command, source_pins, span_product, product, board, bound_tools):
    recorded = [line for line in text.splitlines() if re.match(r"^C\b", line)]
    expected_command = 'C "' + " ".join(map(str, command)) + '"'
    if recorded != [expected_command]:
        raise GateError("unbound_translation", "parameters, top, driver or ordered HDL inputs differ")
    expected = {"repository/" + role.as_posix(): source_pins[role.as_posix()] for role in RTL}
    expected[P91_PROD_ROLE + "/" + P91_PRODUCT_NAME] = P91_PRODUCT_SHA256
    expected[PROD_ROLE + "/" + PRODUCT_NAME] = PRODUCT_SHA256
    expected[SV_ROLE + "/" + SV_NAME] = SV_SHA256
    expected.update({"verilator/" + role: sha for role, sha in VERILATOR_OPENED.items()})
    paths = {ROOT / role: "repository/" + role.as_posix() for role in RTL}
    paths[span_product] = P91_PROD_ROLE + "/" + P91_PRODUCT_NAME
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
    if (len(opened) != 20 or len(paths) != 20 or manifest_sha(expected) != OPENED_LEDGER_SHA256
            or fingerprints(opened) != expected):
        raise GateError("model_inputs_changed", "expected exact checkout HDL, both generated product roles, board and Verilator inputs")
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
        "wrong_generated_span": text.replace(command, command.replace(P91_PRODUCT_NAME, "other_span.sv", 1), 1),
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

    def step(scope, steps, name, argv, cwd=None, timeout=SHORT_SECONDS, exact_stdout=None):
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
        if exact_stdout is None:
            no_diagnostics(text)
        elif hash_text(text) != exact_stdout:
            raise GateError("projection_receipt_drift", f"{phase[0]} differs from measured artifact or receipt bytes")
        return text

    phase[0] = "source_and_tools"
    pins = {**FROZEN_PINS, **NEW_PINS}
    upstream = (P80_PRODUCT, P80_BOARD, P80_DRIVER, P82_DRIVER, P83_BOARD, P83_DRIVER, P90_PRODUCT,
                P90_SV_GENERATOR, P90_CPP_GENERATOR, P91_PRODUCT_GENERATOR, P91_SV_GENERATOR, P91_CPP_GENERATOR)
    if (len(FROZEN_PINS) != 26 or len(NEW_PINS) != 3 or len(pins) != 29 or len(RTL) != 14
            or set(FROZEN_PINS) & set(NEW_PINS)
            or set(FROZEN_PINS) != {p.as_posix() for p in (*RTL, *upstream)}
            or set(NEW_PINS) != {p.as_posix() for p in (PRODUCT_GENERATOR, SV_GENERATOR, CPP_GENERATOR)}
            or not {p.as_posix() for p in (RS_PATROL, RS_CODEWORD, SCRUB_PATROL)}.issubset(FROZEN_PINS)
            or tuple(FIXTURE_PROJECTIONS) != ("p90_sv", "p90_cpp", "p91_sv", "p91_cpp", "p92_sv", "p92_cpp")
            or manifest_sha(FROZEN_PINS) != FROZEN_SHA256 or manifest_sha(pins) != SOURCE_LEDGER_SHA256
            or tuple(RESULTS) != MODE_ORDER or tuple(NATIVE_STDOUT_SHA256) != MODE_ORDER):
        raise GateError("invalid_source_scope", "runner differs from the measured same-domain AXI and RS span closure")
    source_paths = {role: ROOT / role for role in (*pins, RUNNER.as_posix())}
    if any(path.resolve(strict=True) != path or not path.is_file() for path in source_paths.values()):
        raise GateError("unsealed_input", "expected direct checkout files")
    sources = fingerprints(source_paths)
    if len(sources) != 30 or any(sources[role] != sha for role, sha in pins.items()):
        raise GateError("changed_input", "native same-domain AXI and RS span source differs from sealed bytes")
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
    projections = {}

    def derive_fixture(role, generator, inputs, directory):
        name, file_sha, log_sha = FIXTURE_PROJECTIONS[role]
        step(out, steps, "derive_" + role, [python, "-B", ROOT / generator, *inputs, directory],
             exact_stdout=log_sha)
        output_pins = {name: file_sha}
        projections[directory] = output_pins
        return checked_projection(directory, output_pins)[name]

    p91_dir, product_dir = out / P91_PROD_ROLE, out / PROD_ROLE
    p91_pins = {P91_PRODUCT_NAME: P91_PRODUCT_SHA256, P91_PRODUCT_MANIFEST: P91_PRODUCT_INVERSE_SHA256}
    p91_log = step(out, steps, "derive_p91_product", [python, "-B", ROOT / P91_PRODUCT_GENERATOR,
                   "--source", ROOT / P80_PRODUCT, "--rs-patrol", ROOT / RS_PATROL,
                   "--rs-codeword", ROOT / RS_CODEWORD, "--scrub-patrol", ROOT / SCRUB_PATROL,
                   "--out-dir", p91_dir], exact_stdout=P91_PRODUCT_INVERSE_SHA256)
    span_files = checked_projection(p91_dir, p91_pins)
    span_product = span_files[P91_PRODUCT_NAME]
    projections[p91_dir] = p91_pins
    expected_p91_manifest = {
        "artifact": {"filename": P91_PRODUCT_NAME, "sha256": P91_PRODUCT_SHA256},
        "format_version": 1, "inverse_verified": True, "recipe": "banked-rs-span-v1",
        "sources": {p.name: sources[p.as_posix()] for p in (P80_PRODUCT, RS_PATROL, RS_CODEWORD, SCRUB_PATROL)},
    }
    if (p91_log.encode() != span_files[P91_PRODUCT_MANIFEST].read_bytes()
            or json.loads(p91_log) != expected_p91_manifest):
        raise GateError("p91_inverse_drift", "the exact base span inverse receipt changed")

    p90_sv = derive_fixture("p90_sv", P90_SV_GENERATOR, [ROOT / P83_BOARD], out / "p90-board")
    p90_cpp = derive_fixture("p90_cpp", P90_CPP_GENERATOR, [ROOT / P83_DRIVER, ROOT / P82_DRIVER], out / "p90-cpp")
    p91_sv = derive_fixture("p91_sv", P91_SV_GENERATOR, [ROOT / P80_BOARD], out / "p91-board")
    p91_cpp = derive_fixture("p91_cpp", P91_CPP_GENERATOR, [ROOT / P80_DRIVER, ROOT / P82_DRIVER], out / "p91-cpp")
    board = derive_fixture("p92_sv", SV_GENERATOR, [p90_sv, p91_sv], out / SV_ROLE)
    cpp = derive_fixture("p92_cpp", CPP_GENERATOR, [p90_cpp, p91_cpp], out / CPP_ROLE)

    product_argv = [python, "-B", ROOT / PRODUCT_GENERATOR,
                    "--source", ROOT / P90_PRODUCT, "--rs-span", span_product]
    # The generated SV itself is stdout, not a diagnostic log. Only a
    # byte-exact output and the corresponding independent manifest are admitted.
    sv_text = step(out, steps, "derive_product", product_argv, exact_stdout=PRODUCT_SHA256)
    product_log = step(out, steps, "derive_product_manifest", [*product_argv, "--manifest"],
                       exact_stdout=PRODUCT_INVERSE_SHA256)
    expected_product_manifest = {
        "artifact": {"filename": PRODUCT_NAME, "sha256": PRODUCT_SHA256},
        "format_version": 1, "inverse_verified": True, "recipe": "axi-banked-rs-span-v1",
        "sources": {P90_PRODUCT.name: sources[P90_PRODUCT.as_posix()], P91_PRODUCT_NAME: P91_PRODUCT_SHA256},
    }
    if json.loads(product_log) != expected_product_manifest:
        raise GateError("product_inverse_drift", "generated AXI/span composition did not report its exact owned inverse")
    product_dir.mkdir()
    (product_dir / PRODUCT_NAME).write_bytes(sv_text.encode())
    (product_dir / PRODUCT_MANIFEST).write_bytes(product_log.encode())
    product_pins = {PRODUCT_NAME: PRODUCT_SHA256, PRODUCT_MANIFEST: PRODUCT_INVERSE_SHA256}
    product = checked_projection(product_dir, product_pins)[PRODUCT_NAME]
    projections[product_dir] = product_pins

    receipt["generated_product_sha256"] = {
        **{P91_PROD_ROLE + "/" + k: h for k,h in p91_pins.items()},
        **{PROD_ROLE + "/" + k: h for k,h in product_pins.items()},
    }
    receipt["generated_fixture_sha256"] = {SV_ROLE + "/" + SV_NAME: SV_SHA256, CPP_ROLE + "/" + CPP_NAME: CPP_SHA256}
    receipt["fixture_derivation_sha256"] = {
        role: {"file": name, "sha256": h, "stdout_sha256": log} for role, (name,h,log) in FIXTURE_PROJECTIONS.items()
    }
    lint_cmd, translate_cmd = commands(span_product, product, board, cpp)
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
    bind_model = lambda text: model_ledger(text, translate_cmd, pins, span_product, product, board, tool_paths)
    opened, opened_hashes = bind_model(transcript)
    receipt.update(verilator_input_sha256=opened_hashes, opened_input_ledger_sha256=OPENED_LEDGER_SHA256,
                   class_manifest_sha256=model_hashes["classes"], model_makefile_sha256=model_hashes["makefile"],
                   verfiles_sha256=model_hashes["manifest"],
                   rejected_manifest_controls=manifest_controls(bind_model, transcript),
                   verilator_command_binding={"hdl_top": TOP, "cpp": CPP_ROLE + "/" + CPP_NAME,
                                               "cpp_sha256": CPP_SHA256,
                                               "ordered_hdl": [p.as_posix() for p in RTL] +
                                                              [P91_PROD_ROLE + "/" + P91_PRODUCT_NAME, PROD_ROLE + "/" + PRODUCT_NAME,
                                                               SV_ROLE + "/" + SV_NAME]})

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
    for directory, output_pins in projections.items():
        checked_projection(directory, output_pins)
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
        "scope": "Two separately reset runs of one opt-in AXI and span composition sharing the same four modeled "
                 "guarded RS1 lanes. Mounted: a real span repair holds the accepted same-beat AXI head while the "
                 "younger physical READ, masked B and unrelated refresh progress. A separate uncorrectable path "
                 "is genuine; actual ordered R and a new AR continue while the joined span receipt is held. "
                 "Wrong first format: later correct format, AXI and malformed span offers stay unaccepted, with "
                 "four live REF lanes and no data or fabricated response. Aligned unlocked 64-byte INCR case; "
                 "no general AXI, independent outstanding ARs, default integration, global ordering or physical HBM.",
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
    print(f"AXI banked HBM RS1 global span {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
