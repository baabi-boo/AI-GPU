#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify guarded zlib A import through actual MXFP4 publisher and reducer.

Match the true p7/p8 source/write completion, 64-byte A staging, the
real joined launch/release, and the existing shared guard's p5/p6 B/A
traffic before comparing actual group and final outputs to host values.
The modeled media does not establish default/physical/rollback claims.
"""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shlex
import subprocess
import sys
import time

sys.dont_write_bytecode = True
from run_dxa_v2_completion_receiver import (
    ABORT, CAP, FLOOR, POLL_SECONDS, ROOT, START,
    digest, disk_sample, executable, group_signal, stop_group,
)


RTL_DIR = Path("hw/rtl")
DXA, DE, HBM, TCU = (RTL_DIR / name for name in ("dxa/v2", "de", "hbm3e", "tcu/v2"))
DV = Path("hw/dv/hbm_de")
TCU_DV = Path("hw/dv/tcu_v2/sim")
FP4 = Path("sw/libs/aigpu_quant/fp4_sparse")
TARGET = "de_fp4_b_guarded_mask_k_reduce_zlib_a"
TOP = f"tb_{TARGET}_top"
MASKED = TCU / "VX_tcu_v2_mxfp4_masked_tile_execute.sv"
A_SOURCE = TCU / "VX_tcu_v2_mxfp4_guarded_a_source.sv"
COMBINED = TCU / "VX_tcu_v2_mxfp4_guarded_mask_k_reduce.sv"
IMPORTER = DE / "VX_de_zlib_mxfp4_a_import.sv"
WRAPPER = DV / f"{TOP}.sv"
BENCH = DV / f"tb_{TARGET}.cpp"
HELPER = DV / "run_dxa_v2_completion_receiver.py"
FROZEN_RTL = (
    TCU / "VX_tcu_v2_pkg.sv",
    *(TCU / "arith" / f"VX_tcu_v2_{name}.sv" for name in (
        "fp4_unpack", "fp6_e2m3_unpack", "fp6_e3m2_unpack", "mx_scale_decode", "mx_block_align",
        "fp4_mul_lane", "fp6_mul_lane", "mx_lane_select", "mx_fedp_align", "mx_csa_tree",
        "mx_lza_norm", "mx_fp32_round", "fp4_fp6_fedp_unit",
    )),
    TCU / "ctrl/VX_tcu_v2_tile_prefetch_ctrl.sv",
    TCU / "VX_tcu_v2_mxfp4_operand_groups.sv",
    TCU / "VX_tcu_v2_mxfp4_serial_accum.sv",
    *(DXA / f"VX_dxa_v2_{name}.sv" for name in ("de_feed", "hbm_read")),
    *(DE / f"VX_de_fp4_{name}.sv" for name in ("sparse", "plane_store", "native_stage", "b_publish", "b_tile_reader")),
    *(HBM / f"VX_hbm3e_{name}.sv" for name in ("scheduler", "secded", "controller", "beat_guard", "guarded_top")),
    MASKED,
    A_SOURCE, COMBINED,
    *(DE / f"VX_de_{name}.sv" for name in ("lz_parser", "deflate_parser", "top", "zlib",
                                             "zlib_guarded_source", "zlib_guarded_record_commit")),
)
RTL = (*FROZEN_RTL, IMPORTER, WRAPPER)
RTL_HEADERS = (RTL_DIR / "VX_platform.vh", RTL_DIR / "VX_scope.vh")
HOST = (FP4 / "af4s.cpp", FP4 / "tcu_layout/mxfp4_b_layout.cpp", TCU_DV / "tcu_v2_golden_ref.cpp")
CPP = (BENCH, *HOST)
HOST_HEADERS = (FP4 / "af4s.hpp", FP4 / "tcu_layout/mxfp4_b_layout.hpp", TCU_DV / "tcu_v2_golden_ref.h")
FROZEN_INPUTS = (*FROZEN_RTL, *RTL_HEADERS, *HOST, *HOST_HEADERS, HELPER)
NEW_INPUTS = (IMPORTER, WRAPPER, BENCH, DV / Path(__file__).name)
INPUTS = (*FROZEN_INPUTS, *NEW_INPUTS)
MAX_SECONDS, SIM_SECONDS, MAX_CYCLES = 150, 60, 60000

# Frozen union of existing guarded compute and accepted zlib writer sources.
# No replaced stock path or substituted old fixture.
# Row encoding: lexical checkout-relative path, TAB, SHA-256, LF.
FROZEN_SHA256 = "31af096a1ffa4bb8e369f4c9773e5ff633300539cf8bdce625dce20f34fe1b42"
FROZEN_PINS = {
    "hw/dv/hbm_de/run_dxa_v2_completion_receiver.py": "ce67a26ca7eb4724879937d30b170a4d4775c08af7caa3ea5b6dadd257667a86",
    "hw/dv/tcu_v2/sim/tcu_v2_golden_ref.cpp": "94205fe0905fabc2af36597d3ab45f61bc5eeedda654e076a72958bcd614eb79",
    "hw/dv/tcu_v2/sim/tcu_v2_golden_ref.h": "63c338b638cda5780569103f240ebe93492e12e243589dcc6ba3912d00bff486",
    "hw/rtl/VX_platform.vh": "0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e",
    "hw/rtl/VX_scope.vh": "14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008",
    "hw/rtl/de/VX_de_fp4_b_publish.sv": "14facadce105296d577e1269371fd9f3fa35a9e3639af753fd7c8cab56c3fcc4",
    "hw/rtl/de/VX_de_fp4_b_tile_reader.sv": "64959800efe80e01a0e02db7a028f141031223954a8d4263c36e4ba97bbd4eab",
    "hw/rtl/de/VX_de_fp4_native_stage.sv": "3a952b861a3925377e637548c29672136a9429bb29a5ff7f75d2c53c25458b50",
    "hw/rtl/de/VX_de_fp4_plane_store.sv": "6ac02a8e3a2f578a53c10390c474e7893541cd3b8e5aad8d7c03c852e11681dc",
    "hw/rtl/de/VX_de_fp4_sparse.sv": "11a4fc90b000bdf95d4381b618a48d5cbf90cf6ca987a0cbe239bfddd936feab",
    "hw/rtl/dxa/v2/VX_dxa_v2_de_feed.sv": "6e0064684163ac0db96db365c7dd56f3bc03a8dd7bd21e8b9db10f6699ca178a",
    "hw/rtl/dxa/v2/VX_dxa_v2_hbm_read.sv": "f8c2e83212fbce1f26ef3c9825afe9ce5dd5d94177405e5a56a5444286d77b56",
    "hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv": "696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e",
    "hw/rtl/hbm3e/VX_hbm3e_controller.sv": "3362bed3e9e1364df63906ff096e109022154f2568e9af580cbcb8255575409b",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv": "e32ab05d3e89b1b08c6190ca743fdc8f64ff43b4384ed2bc73801299f5af4226",
    "hw/rtl/hbm3e/VX_hbm3e_scheduler.sv": "3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68",
    "hw/rtl/hbm3e/VX_hbm3e_secded.sv": "fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024",
    "hw/rtl/tcu/v2/VX_tcu_v2_mxfp4_guarded_a_source.sv": "c255b9a17384f9473e95e8f0ab5d5d61b2f87be3867fc6a7d06a07e6c8f0e871",
    "hw/rtl/tcu/v2/VX_tcu_v2_mxfp4_masked_tile_execute.sv": "22566a35dcf7fb3a9b54b6073f6c7b3a56ae4207ef14c50ebacfe6f43c5ea849",
    "hw/rtl/tcu/v2/VX_tcu_v2_mxfp4_operand_groups.sv": "c639adbc1509d4a332a6973ca88983c32cda672c16b3ba6b7b6836b799f42f25",
    "hw/rtl/tcu/v2/VX_tcu_v2_mxfp4_serial_accum.sv": "e17eb94dfa7c9626ebda51f81129d6b4eeecf8ee30a5b2a1705284e76a808da2",
    "hw/rtl/tcu/v2/VX_tcu_v2_pkg.sv": "d7365e7d0443f26dd3796a0a76db3648d015399d80c14f0e541fbef858fc568a",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp4_fp6_fedp_unit.sv": "fd46386aae004348ae64d325f0bc7e231753b06623971ed665803840106d7b64",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp4_mul_lane.sv": "47e958e614524163ff247eb8a297be40c9d99757979d994bc4e9c00babd14176",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp4_unpack.sv": "23164634118493d60ad22af4646de361e316f2f6691a6b163fa2455287e939fc",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp6_e2m3_unpack.sv": "af1323ab19cd068482b59ce57289c9a379c9bb00c161584112e238b8e2af3f87",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp6_e3m2_unpack.sv": "8d4c13427c5c3b0ea78cc95b546777b7995f0410245b39d1ffe8212ab2eb8d4d",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_fp6_mul_lane.sv": "101a58f188d78c6b799db952bbaaee686aa2052367ca97f8ac9ca1c860ebbc89",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_block_align.sv": "db7576d003f5be64765e0998eee3c78e197afdde6dca5b4b6d1cadb63afe4a0b",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_csa_tree.sv": "223c93088a3e6a75f1ac2e1cb66deabeb8253048781f47b867a59aac938b1acd",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_fedp_align.sv": "95d2b3874b84e99ac6d02444ee1d8f177b234dfb2d3cea88d09a39d16280ea6b",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_fp32_round.sv": "34fd53b112fe67897118244c3a561014fbea793062a153d9e1b7a32972ac5b4c",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_lane_select.sv": "722173f3cdddc6a47e4e361e23f10233382d6e9e292d28f3954b39aa0ff40f5b",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_lza_norm.sv": "922d6e2c047bf7b1fc75c912d88e246392d359533883c666f019bc4dc8f8d3a8",
    "hw/rtl/tcu/v2/arith/VX_tcu_v2_mx_scale_decode.sv": "989ac2d0c3ee89eaf9506f40071ea63dc44166a2248f671db3e96197cd79ef94",
    "hw/rtl/tcu/v2/ctrl/VX_tcu_v2_tile_prefetch_ctrl.sv": "ff3a01002d59b78e9343b99c0086ac9f458bb282fdb4811b88aef73ae7bebdf2",
    "sw/libs/aigpu_quant/fp4_sparse/af4s.cpp": "1481f58952b4500cf7048016a49b0df4ff67d21272605b65d3a826c755bc6995",
    "sw/libs/aigpu_quant/fp4_sparse/af4s.hpp": "2dbb1435cfb6a4dbc50acceb054e3ab1b32407103606458a72020ede473ba4ec",
    "sw/libs/aigpu_quant/fp4_sparse/tcu_layout/mxfp4_b_layout.cpp": "2b1622ae696d2bc8994c2acbf3d48e6d217ad6a18c13b288f4f4819fb717dfb6",
    "sw/libs/aigpu_quant/fp4_sparse/tcu_layout/mxfp4_b_layout.hpp": "ccf24ab1cfee0451f8742891342e60921f59a2169213bd576be2f3e7ba601e0f",
    "hw/rtl/tcu/v2/VX_tcu_v2_mxfp4_guarded_mask_k_reduce.sv": "1c147ad747258070f244b579f893ea08869045bdfc23d14ffc43a9f49f9abf91",
    "hw/rtl/de/VX_de_lz_parser.sv": "a4fa637435542e1b1516b28432d6a723c100d95d6d24fc9c4d16b12470285066",
    "hw/rtl/de/VX_de_deflate_parser.sv": "fb25c85c5e7c1f9c50a919cf47d001ffa728a61314389efb936d07a555b95803",
    "hw/rtl/de/VX_de_top.sv": "bb3efb060dd2549f401b7fb19e3fe155b5a8109cc15e2765e39fa6f117cca2f3",
    "hw/rtl/de/VX_de_zlib.sv": "61e46199ce57670b0bac80c3cfad08787c87d4bc8c715a3e09fe5c0aa3439032",
    "hw/rtl/de/VX_de_zlib_guarded_source.sv": "0aaea0f347902c07694a42fee4ef2a464e190c7d5f5c7701d53ffd9d0a76650a",
    "hw/rtl/de/VX_de_zlib_guarded_record_commit.sv": "70cb69817b661ef98115ddd90575b623113cc8b787afc220aa4dccb8bb09d66f",
}
# Filled only from the independently reviewed exact native stdout.
COUNTS = {
    "checks": 42393,
    "cycles": 4171,
    "af4s_bytes": 365,
    "imports": 4,
    "record_commands": 3,
    "record_results": 3,
    "source_results": 3,
    "staged_bytes": 192,
    "staged_lasts": 3,
    "prep_receipts": 4,
    "prep_hold": 24,
    "overlap": 1,
    "bad_adler": 1,
    "write_error": 1,
    "good": 1,
    "launches": 1,
    "publications": 1,
    "publication_hold": 8,
    "releases": 1,
    "release_hold": 413,
    "a_pulls": 2,
    "a_results": 2,
    "b_tiles": 2,
    "b_results": 2,
    "masked_commands": 2,
    "masked_results": 2,
    "prefetch_push": 2,
    "prefetch_pop": 2,
    "serial_issues": 6,
    "serial_results": 6,
    "fedp_issues": 24,
    "fedp_returns": 24,
    "reduce_in": 1,
    "reduce_out": 1,
    "vector_hold": 8,
    "tail_hold": 10,
    "write_hold": 14,
    "p0": 48,
    "p1": 32,
    "p2": 32,
    "p3": 4,
    "p4": 4,
    "p5": 18,
    "p6": 2,
    "p7": 36,
    "p8": 2,
    "native_requests": 246,
    "native_returns": 246,
    "phy": 246,
    "phy_returns": 246,
    "phy_errors": 1,
    "phy_writes": 70,
    "lane0": 151,
    "lane1": 95,
}
LITERAL_STDOUT_SHA256 = "0ef746a9c2eed0f28440aa950c575e8bf4be44968d1f1d59991da0828b399812"
NEW_SOURCE_PINS = {
    IMPORTER.as_posix(): "f5652616d32d2980d895a4875ff2ba0b1bbd3e1f6b3e4c05098a4b47f4546ae6",
    WRAPPER.as_posix(): "a83d18171a4a58ba79c9f2719333446c9c1905449f9c060147f66e9ff71b281d",
    BENCH.as_posix(): "4f0f9d037527c5a246cd589170a7eb912293445aef9bbecae864977630b7dbb2",
}
TOOL_ELABORATION = {
    "verilator_bin": "40a25f2221a514b53ccf4f1ca459f3b9f3060cb0bafd1d8b8f41016664c90586",
    "verilated_std.sv": "1872ad8e8a22c658b652850ef2557669a1b7909684089691d5447cbf4bbacf94",
    "verilated_std_waiver.vlt": "1f277392ff57efb247d3727265e162eed0459d068757bca49d743105916b7ce8",
}
FIELDS = tuple(COUNTS)
WITNESS = f"PASS {TARGET}"
RESULT = re.compile(re.escape(WITNESS) + "".join(f" {field}=(0|[1-9][0-9]*)" for field in FIELDS) + r"\n")
DIAGNOSTIC = re.compile(r"%(?:warning|error|fatal)\b|\b(?:warning|error|fatal(?: error)?)\s*:", re.IGNORECASE)


# Independently measured for the full seven-client guarded-mask K hierarchy.
# Match the complete inherited cohort and the pre/post frozen bytes.
WARNING_SHA256 = "297f6388d7c1ac7d83f536b0367ffea5e29ed930b772ae06358ed44e96fc723e"
WARNING_COUNTS = {
    (TCU / "arith/VX_tcu_v2_fp4_fp6_fedp_unit.sv").as_posix(): 330,
    (TCU / "arith/VX_tcu_v2_fp4_unpack.sv").as_posix(): 1,
    (TCU / "arith/VX_tcu_v2_fp6_e2m3_unpack.sv").as_posix(): 1,
    (TCU / "arith/VX_tcu_v2_fp6_e3m2_unpack.sv").as_posix(): 1,
    (TCU / "arith/VX_tcu_v2_fp4_mul_lane.sv").as_posix(): 3,
    (TCU / "arith/VX_tcu_v2_fp6_mul_lane.sv").as_posix(): 3,
    (TCU / "arith/VX_tcu_v2_mx_csa_tree.sv").as_posix(): 3,
}
WARNING_SOURCES = {path: FROZEN_PINS[path] for path in WARNING_COUNTS}
WARNING_LINE = re.compile(r"^%Warning-([A-Z0-9]+): (hw/rtl/tcu/v2/arith/[^:\n]+):([0-9]+):([0-9]+): ([^\n]+)$")
WARNING_CLASSES = frozenset(("UNUSEDSIGNAL", "UNUSEDPARAM"))


class GateError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def counters(transcript):
    match = RESULT.fullmatch(transcript)
    if match is None:
        raise GateError("invalid_result_record", "expected one complete, uncontradicted zlib A MXFP4 result")
    values = dict(zip(FIELDS, map(int, match.groups())))
    if not (values["checks"] > 0 and 0 < values["cycles"] <= MAX_CYCLES) or values != COUNTS:
        raise GateError("missing_exact_witness", "measured import, guard, compute or held handshake result changed")
    return values


def parser_controls():
    positive = WITNESS + "".join(f" {key}={value}" for key, value in COUNTS.items()) + "\n"
    counters(positive)
    negatives = (
        "", positive + positive, positive + "FAIL other\n", positive + "CHECKS_FAILED=1\n",
        positive + "SVA_FAILURES=1\n", positive + "Assertion failed\n", positive.rstrip("\n"),
        positive.replace(TARGET, TARGET + "_other", 1),
        positive.replace(f" cycles={COUNTS['cycles']}", f" cycles={MAX_CYCLES + 1}", 1),
        positive.replace(f" checks={COUNTS['checks']}", " checks=0", 1),
        *(positive.replace(f" {key}={value}", f" {key}={value + 1}", 1)
          for key, value in COUNTS.items()),
    )
    for record in negatives:
        try:
            counters(record)
        except GateError:
            continue
        raise GateError("parser_control_failed", "scoreboard parser accepted a negative control")
    return len(negatives)


def inherited_warnings(transcript, expected_counts=WARNING_COUNTS, expected_sha=WARNING_SHA256):
    rows = []
    # Use the exact checkout prefix, not a basename or a pattern that can
    # rewrite a diagnostic from a different source into an approved path.
    normalized = transcript.replace(ROOT.as_posix() + "/", "")
    for line in normalized.split("\n"):
        if line.startswith("%Warning-"):
            match = WARNING_LINE.fullmatch(line)
            if match is None or match[1] not in WARNING_CLASSES or match[2] not in expected_counts:
                raise GateError("unexpected_warning_header", "warning is not a permitted inherited FEDP record")
            rows.append(match.groups())
        elif DIAGNOSTIC.search(line):
            raise GateError("tool_diagnostic", "non-baseline warning, error or fatal diagnostic")
    counts = dict(Counter(row[1] for row in rows))
    if counts != expected_counts:
        raise GateError("warning_counts_changed", "inherited warning multiplicities differ")
    canonical = "".join("\t".join(row) + "\n" for row in sorted(rows))
    actual_sha = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    if actual_sha != expected_sha:
        raise GateError("warning_text_changed", "inherited warning class, location or text differs")
    return {"count": len(rows), "normalized_sha256": actual_sha, "counts_by_source": dict(sorted(counts.items()))}


def warning_controls():
    first_path = (TCU / "arith/VX_tcu_v2_fp4_unpack.sv").as_posix()
    second_path = (TCU / "arith/VX_tcu_v2_fp6_mul_lane.sv").as_posix()
    first = f"%Warning-UNUSEDSIGNAL: {ROOT.as_posix()}/{first_path}:17:8: Fixture warning for a signal\n"
    second = f"%Warning-UNUSEDPARAM: {second_path}:9:2: Fixture warning for a parameter\n"
    expected_counts = {first_path: 1, second_path: 1}
    expected_sha = "a6f977b413d0b6a6dc84ae07f96a332287bd1f1aab4fcde1bdce913d2b0774cc"
    positive = first + second
    inherited_warnings(positive, expected_counts, expected_sha)
    inherited_warnings(second + first, expected_counts, expected_sha)
    bad = {
        "added_record": (positive + first, "warning_counts_changed"),
        "removed_record": (second, "warning_counts_changed"),
        "changed_record": (positive.replace("for a signal", "for another signal"), "warning_text_changed"),
        "changed_location": (positive.replace(":17:8:", ":18:8:"), "warning_text_changed"),
        "wrong_class": (positive.replace("UNUSEDSIGNAL", "WIDTH"), "unexpected_warning_header"),
        "wrong_source": (positive.replace("VX_tcu_v2_fp4_unpack.sv", "VX_unapproved.sv"), "unexpected_warning_header"),
        "malformed_warning": (positive.replace(":17:8:", ":17:"), "unexpected_warning_header"),
        "ordinary_warning": (positive + "warning: not a Verilator warning record\n", "tool_diagnostic"),
        "error": (positive + "%Error: fixture error\n", "tool_diagnostic"),
        "fatal": (positive + "%Fatal: fixture fatal\n", "tool_diagnostic"),
    }
    for name, (transcript, code) in bad.items():
        try:
            inherited_warnings(transcript, expected_counts, expected_sha)
        except GateError as error:
            if error.code == code:
                continue
        raise GateError("warning_control_failed", f"warning policy accepted or misclassified {name}")
    return list(bad)


def fingerprint(paths):
    return {label: digest(path) for label, path in paths.items()}


def verify(args, out, receipt, state):
    storage = receipt["storage"]

    def sample(starting=False):
        free, used = disk_sample(out)
        if starting:
            storage["initial_available_bytes"] = free
        storage["minimum_sampled_available_bytes"] = min(storage.get("minimum_sampled_available_bytes", free), free)
        storage["peak_sampled_artifact_bytes"] = max(storage.get("peak_sampled_artifact_bytes", used), used)
        storage["last_sampled_available_bytes"] = free
        if free < (START if starting else ABORT) or used > CAP:
            raise GateError("storage_envelope_exceeded", f"{free} bytes available, {used} allocated")

    sample(starting=True)
    temp = out / "tmp"
    temp.mkdir()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", LC_ALL="C", TMPDIR=str(temp), CCACHE_DISABLE="1")
    for key in ("VERILATOR_BIN", "VERILATOR_ROOT", "MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES",
                "OBJCACHE", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH"):
        env.pop(key, None)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    def step(label, argv, *, cwd=out, limit=MAX_SECONDS, allow_inherited=False):
        state["phase"] = label
        sample()
        log = out / f"{label}.log"
        started = time.monotonic()
        child = None
        try:
            with log.open("wb") as stream:
                child = subprocess.Popen([str(arg) for arg in argv], cwd=cwd, env=env, stdout=stream,
                                         stderr=subprocess.STDOUT, start_new_session=True)
                try:
                    while child.poll() is None:
                        sample()
                        remaining = limit - (time.monotonic() - started)
                        if remaining <= 0:
                            raise GateError("tool_timeout", f"exceeded the {limit}s deadline")
                        try:
                            child.wait(timeout=min(remaining, POLL_SECONDS))
                        except subprocess.TimeoutExpired:
                            pass
                    if group_signal(child.pid, 0):
                        raise GateError("live_process_group", "tool children outlived their leader")
                finally:
                    if child.poll() is None or group_signal(child.pid, 0):
                        stop_group(child)
            sample()
            if time.monotonic() - started > limit:
                raise GateError("tool_timeout", f"exceeded the {limit}s deadline")
            if child.returncode:
                raise GateError("unexpected_exit", f"exit status {child.returncode}; see {log.name}")
        finally:
            if log.is_file():
                receipt["steps"][label] = {
                    "exit_code": child.returncode if child is not None else None, "log_sha256": digest(log),
                    "seconds": round(time.monotonic() - started, 3), "limit_seconds": limit,
                }
        transcript = log.read_bytes().decode("utf-8", errors="strict")
        if allow_inherited:
            receipt["steps"][label]["inherited_warnings"] = inherited_warnings(transcript)
        elif DIAGNOSTIC.search(transcript):
            raise GateError("tool_diagnostic", "unexpected tool diagnostic")
        return transcript

    state["phase"] = "inputs"
    source_paths = {path.as_posix(): ROOT / path for path in INPUTS}
    if any(path.resolve(strict=True) != path for path in source_paths.values()):
        raise GateError("unsealed_source_path", "verification inputs must be direct checkout paths")
    verilator, make, cxx = map(executable, (args.verilator, args.make, "c++"))
    tool_paths = {"verilator_launcher": verilator, "make": make, "cxx": cxx}
    sources, tools = fingerprint(source_paths), fingerprint(tool_paths)
    expected_frozen = {path.as_posix() for path in FROZEN_INPUTS}
    expected_new = {path.as_posix() for path in NEW_INPUTS}
    if (len(sources) != 51 or len(expected_frozen) != 47 or len(expected_new) != 4
            or expected_frozen != set(FROZEN_PINS) or expected_frozen & expected_new):
        raise GateError("incorrect_manifest_scope", "expected 47 unchanged dependencies and 4 new source inputs")
    new_files = {p.as_posix() for p in (IMPORTER, WRAPPER, BENCH)}
    if set(NEW_SOURCE_PINS) != new_files or any(sources[p] != NEW_SOURCE_PINS[p] for p in new_files):
        raise GateError("exact_fixture_changed", "new importer or scoreboards differ from measured inputs")
    if any(sources[path] != FROZEN_PINS[path] for path in expected_frozen):
        raise GateError("frozen_source_changed", "an inherited dependency differs from its published bytes")
    frozen_rows = "".join(f"{path}\t{sources[path]}\n" for path in sorted(expected_frozen))
    if hashlib.sha256(frozen_rows.encode("ascii")).hexdigest() != FROZEN_SHA256:
        raise GateError("frozen_manifest_changed", "logical inherited dependency manifest does not match")
    receipt.update(
        source_sha256=sources, frozen_dependency_sha256=FROZEN_SHA256,
        tool_launcher_sha256=tools, rejected_parser_controls=parser_controls(),
        rejected_warning_controls=warning_controls(),
        inherited_warning_baseline={
            "normalized_sha256": WARNING_SHA256, "counts_by_source": WARNING_COUNTS,
            "source_sha256": WARNING_SOURCES, "steps": ["lint", "translate"],
        },
    )

    version = step("verilator.version", [verilator, "--version"], limit=10)
    if re.match(r"^Verilator 5\.050(?=\s|$)", version) is None:
        raise GateError("wrong_tool_version", "requires the project-pinned Verilator 5.050")
    receipt["verilator_version"] = "5.050"
    common = [verilator, "--top-module", TOP, "-Wall", "--assert", "-DASSERTIONS", f"-I{ROOT / RTL_DIR}"]
    rtl = [ROOT / path for path in RTL]
    # Only lint and translation transport this measured inherited cohort.
    # The C++ compiler and simulator remain diagnostic-free.
    step("lint", [*common, "-Wno-fatal", "--lint-only", "--Mdir", out / "lint.obj", *rtl],
         allow_inherited=True)
    obj = out / "mxfp4_zlib_a.obj"
    include_flags = " ".join("-I" + shlex.quote(str(ROOT / directory)) for directory in (FP4, TCU_DV))
    step("translate", [*common, "-Wno-fatal", "--cc", "--exe", "--output-split", "0", "--Mdir", obj,
                       "-CFLAGS", f"-std=c++20 {include_flags}", *rtl, *(ROOT / path for path in CPP)],
         allow_inherited=True)
    state["phase"] = "elaboration_inputs"
    classes = obj / f"V{TOP}_classes.mk"
    if re.search(r"^VM_PARALLEL_BUILDS = 0$", classes.read_text(encoding="utf-8"), re.MULTILINE) is None:
        raise GateError("unexpected_parallel_build", "generated build did not disable split/PCH compilation")
    manifest = obj / f"V{TOP}__verFiles.dat"
    rows = manifest.read_text(encoding="utf-8", errors="strict").splitlines()
    commands = [shlex.split(line) for line in rows if line.startswith("C ")]
    if len(commands) != 1 or len(commands[0]) != 2 or commands[0][0] != "C":
        raise GateError("wrong_translation", "expected the single actual Verilator command")
    argv = shlex.split(commands[0][1])
    top_flags = [i for i, a in enumerate(argv) if a.split("=", 1)[0] in ("--top-module", "-top-module")]
    if (len(top_flags) != 1 or argv[top_flags[0]:top_flags[0] + 2] != ["--top-module", TOP]
            or any(a.split("=", 1)[0] in ("--prefix","-prefix") for a in argv)
            or argv.count("--assert") != 1 or argv.count("-DASSERTIONS") != 1
            or [(out / a).resolve(strict=True) for a in argv if a.endswith(".cpp")] != [ROOT / f for f in CPP]):
        raise GateError("wrong_translation", "actual top, assertion flags or host inputs did not match")
    found_paths = [(out / shlex.split(line)[-1]).resolve(strict=True) for line in rows if line.startswith("S ")]
    loaded = set(found_paths)
    if len(loaded) != len(found_paths):
        raise GateError("duplicate_elaboration_input", "actual elaboration listed a duplicate record")
    checked = {p for p in loaded if p.is_relative_to(ROOT)}
    external = loaded - checked
    expected = set(rtl) | {ROOT / path for path in RTL_HEADERS}
    if checked != expected or len(expected) != 42 or len(external) != 3:
        raise GateError("unexpected_elaboration_inputs", "expected 40 RTL, two included headers and three tool inputs")
    loaded_seals = {path: digest(path) for path in loaded}
    if {path.name: loaded_seals[path] for path in external} != TOOL_ELABORATION:
        raise GateError("unexpected_tool_input", "actual Verilator runtime inputs do not match")
    receipt["verilator_command_binding"] = {
        "hdl_top": TOP, "cpp_fixture_inputs": [f.as_posix() for f in CPP], "explicit_prefix": False,
    }
    manifest_sha, class_sha = digest(manifest), digest(classes)
    receipt.update(
        verilator_checkout_inputs=sorted(path.relative_to(ROOT).as_posix() for path in checked
                                         if path in source_paths.values()),
        verilator_external_inputs=[{"label": label, "sha256": sha}
                                    for label, sha in sorted((path.name, loaded_seals[path]) for path in loaded - checked)],
        verilator_manifest_sha256=manifest_sha, classes_sha256=class_sha,
    )

    command = shlex.quote(str(cxx))
    step("compile", [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                     f"CXX={command}", f"LINK={command}"], cwd=obj)
    if any(path.suffix in (".gch", ".pch") for path in out.rglob("*")):
        raise GateError("unexpected_pch", "compiled PCH artifact is not permitted")
    binary = obj / f"V{TOP}"
    binary_sha = digest(binary)
    verified = counters(step("simulate", [binary], limit=SIM_SECONDS))
    if receipt["steps"]["simulate"]["log_sha256"] != LITERAL_STDOUT_SHA256:
        raise GateError("changed_native_transcript", "the measured literal native result changed")
    state["phase"] = "postflight"
    sample()
    if (fingerprint(source_paths) != sources or fingerprint(tool_paths) != tools
            or {path: digest(path) for path in loaded} != loaded_seals
            or manifest_sha != digest(manifest) or class_sha != digest(classes) or binary_sha != digest(binary)):
        raise GateError("verification_inputs_changed", "sealed source, model, manifest or tool changed during verification")
    receipt.update(counts=verified, binary_sha256=binary_sha, assertions_enabled=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="Fresh or empty evidence directory outside the checkout")
    parser.add_argument("--verilator", required=True, help="Project-pinned Verilator 5.050")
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
        "scope": "guarded validated A import, fixed N16/K64 real B publication and actual masked MXFP4 compute, modeled dual PHY; "
                 "no default/stock, unrestricted modes, coherence, rollback or physical qualification",
        "client_count": 9,
        "a_import_source_client": 7,
        "a_import_write_client": 8,
        "a_source_client": 6,
        "b_reader_client": 5,
        "comparison_scope": "live A/B operand and sparse-mask ordered group and final columns versus independent host data",
        "failure_scope": "preflight overlap, readable A checksum error, and actual A write ACK error block joint launch",
        "assertion_flags": ["--assert", "-DASSERTIONS"],
        "storage": {
            "free_floor_bytes": FLOOR, "required_initial_free_bytes": START, "sampled_abort_bytes": ABORT,
            "artifact_cap_bytes": CAP, "sample_interval_seconds": POLL_SECONDS,
        },
        "steps": {},
    }
    state = {"phase": "preflight"}
    try:
        verify(args, out, receipt, state)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure={
            "phase": state["phase"], "code": error.code if isinstance(error, GateError) else "io_or_tool_setup_failure",
        })
        print(f"{state['phase']}: {error}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"AF4S B guarded-mask K reduce {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
