#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify two-beat gzip commit authority and actual stock rank-five tensor delivery."""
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
import types


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DV = Path("hw/dv/hbm_de")
RTL = Path("hw/rtl")
DXA = RTL / "dxa/v2"
TARGET = "dxa_v2_gzip_readahead_tensor_import_128"
TOP = "tb_" + TARGET + "_top"
CPP = "tb_" + TARGET + ".cpp"
TOP_FILE = TOP + ".sv"
FIXTURE = "fixture"
GENERATOR = DV / "derive_p76_gzip_readahead_tensor_import_128_dv.py"
P51_CPP = DV / "tb_dxa_v2_gzip_readahead_tensor_import.cpp"
P51_SV = DV / "tb_dxa_v2_gzip_readahead_tensor_import_top.sv"
RUNNER = DV / ("run_" + TARGET + ".py")
HELPER = DV / "test_dxa_v2_cta_lmem_bridge.py"
SERVICE = DXA / "VX_dxa_v2_guarded_cta_service.sv"
FETCH = DXA / "VX_dxa_v2_guarded_descriptor_fetch.sv"
IMPORT = DXA / "VX_dxa_v2_gzip_readahead_tensor_import.sv"
PARTS = (
    *(RTL / name for name in ("VX_gpu_pkg.sv", "mem/VX_mem_bus_if.sv", "mem/VX_lsu_mem_if.sv",
                              "mem/VX_lmem_engine.sv", "mem/VX_lmem_unit.sv")),
    *(DXA / f"VX_dxa_v2_{name}.sv" for name in
      ("tensor_map", "de_feed", "engine", "lmem_store", "top", "hbm_read", "hbm", "hbm_two_slot_read",
       "hbm_two_slot_frame_feed", "cta_lmem_bridge",
       "completion_receiver", "cta_completion_dispatch")),
    SERVICE, FETCH, IMPORT,
    *(RTL / f"de/VX_de_{name}.sv" for name in ("lz_parser", "deflate_parser", "top", "gzip", "gzip_readahead_record", "gzip_readahead_store")),
    *(RTL / f"hbm3e/VX_hbm3e_{name}.sv" for name in ("scheduler", "secded", "controller", "beat_guard", "guarded_top")),
)
INCLUDES = (RTL, RTL / "mem", RTL / "libs")
CONFIGURE_ARGS = ("--xlen=64", "--profile=aigpu-b2-tile", "--osversion=ubuntu/focal")
ASSERTION_ARGS = ("--assert", "-DASSERTIONS")
VERSION = "5.050"
FLOOR = 10 << 30
START = FLOOR + (256 << 20)
ABORT = FLOOR + (128 << 20)
CAP = 128 << 20
POLL_SECONDS = 0.2
STEP_SECONDS = 95
COMPILE_SECONDS = 200
SIM_SECONDS = 60
MAX_CYCLES = 12000

# Pins independent of transient checkout and generated-output paths.
FROZEN_PINS = {
    'VERSION': '018ec3baa6903a49e5fee8cd88e3a235e50f36e6b40a54c0540e1f4339c675fe',
    'VX_config.toml': 'a1c49de52a0373b5f74706528d46bea1181c54f7769dd03994e033c7ddd710bf',
    'VX_types.toml': 'f8eb0b3343f66ebe0a3c9030c8c9150c13638e7c23744b00b2fcf8ce005d5f23',
    'ci/gen_config.py': 'b710a1b80c89d327adf079e61aec9f5d4f950d89342b633b6b00871e50abe165',
    'configure': '645cdad95c31a959a36c795c37b2b7e4c0202f19c53093aa9067cda3ef23a0be',
    'hw/dv/hbm_de/test_dxa_v2_cta_lmem_bridge.py': '0075a96845651586c0a7be245f5fd49451d2407db8de33cc0d68e1c22d2a1e52',
    'hw/rtl/VX_define.vh': '15b07896d0efee1253a969efa4444cd9d2159b107cc4149258ce37a08c39e0bd',
    'hw/rtl/VX_gpu_pkg.sv': 'b6e26da12236279ca4c3a3b158df149045ad3b4cb93ea5facb21f1a4e019d202',
    'hw/rtl/VX_platform.vh': '0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e',
    'hw/rtl/VX_scope.vh': '14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008',
    'hw/rtl/de/VX_de_deflate_parser.sv': 'fb25c85c5e7c1f9c50a919cf47d001ffa728a61314389efb936d07a555b95803',
    'hw/rtl/de/VX_de_gzip.sv': '9fef3505990934a0e34f661be1f5b92356eaa47e5b226e928925a564e0c1cffe',
    'hw/rtl/de/VX_de_gzip_readahead_record.sv': '903b7365ae2c1fce8cf909de29519e157f3a7099acac33e6911c28b3194356f3',
    'hw/rtl/de/VX_de_gzip_readahead_store.sv': '37428e36d2ba8e365a8ad769d483358542ad09ab5c8765aa68190387f229ad21',
    'hw/rtl/de/VX_de_lz_parser.sv': 'a4fa637435542e1b1516b28432d6a723c100d95d6d24fc9c4d16b12470285066',
    'hw/rtl/de/VX_de_top.sv': 'bb3efb060dd2549f401b7fb19e3fe155b5a8109cc15e2765e39fa6f117cca2f3',
    'hw/rtl/dxa/v2/VX_dxa_v2_completion_receiver.sv': '3ecccad7d72e4629605348a79affdfddc56bf0221ec1e3f9767c243ecf5c119b',
    'hw/rtl/dxa/v2/VX_dxa_v2_cta_completion_dispatch.sv': '0a4cfa7f03313af8c7e8c2ac63859a02c83112ac4ea821f2eb06a7df0a6aa0a1',
    'hw/rtl/dxa/v2/VX_dxa_v2_cta_lmem_bridge.sv': '5b1fee0925cae4408016b1a0fda795a1856d3642a2291d113c8c2f72ed77cf62',
    'hw/rtl/dxa/v2/VX_dxa_v2_de_feed.sv': '6e0064684163ac0db96db365c7dd56f3bc03a8dd7bd21e8b9db10f6699ca178a',
    'hw/rtl/dxa/v2/VX_dxa_v2_engine.sv': '27c7efb6fd9bbe9d25b6b6dd95ec72fdb62fa02ad25e369918f1157bc69f9c59',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_cta_service.sv': '89fb1b5fea4a79da728e137db7210f72162e27a507224b62076d889e49e8cb5a',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_fetch.sv': '307da177338e72a2e75bf2a88fcad8731379538c7ee56b2221cd1cd42e3e7bd3',
    'hw/rtl/dxa/v2/VX_dxa_v2_hbm.sv': 'cc21e157c0c99894977e0e04f958e1c66e1492e68bc84eaf67524167c31ca457',
    'hw/rtl/dxa/v2/VX_dxa_v2_hbm_read.sv': 'f8c2e83212fbce1f26ef3c9825afe9ce5dd5d94177405e5a56a5444286d77b56',
    'hw/rtl/dxa/v2/VX_dxa_v2_hbm_two_slot_frame_feed.sv': 'd6031f333edf2fbc848644d81ec8b86e97144cb7945064b9bdbe8777d73bb372',
    'hw/rtl/dxa/v2/VX_dxa_v2_hbm_two_slot_read.sv': 'f629f2c3aac39fc25d62b13824e994820204e00aa59186418095bab8a8087380',
    'hw/rtl/dxa/v2/VX_dxa_v2_lmem_store.sv': 'b50fa7afce2d1d033f7cb0e86efd390fc011272158467e20e715733ecb96afb8',
    'hw/rtl/dxa/v2/VX_dxa_v2_tensor_map.sv': 'ca3f2ec0936c87f0fdee83e84446b1777fa1e3cf0704eb5a1a7e1dff43cf4b5a',
    'hw/rtl/dxa/v2/VX_dxa_v2_top.sv': 'f2a2929b79a3c500653e96c25841783cbfa39201690ea9e601b64a0bd0333f05',
    'hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv': '696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e',
    'hw/rtl/hbm3e/VX_hbm3e_controller.sv': '3362bed3e9e1364df63906ff096e109022154f2568e9af580cbcb8255575409b',
    'hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv': 'e32ab05d3e89b1b08c6190ca743fdc8f64ff43b4384ed2bc73801299f5af4226',
    'hw/rtl/hbm3e/VX_hbm3e_scheduler.sv': '3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68',
    'hw/rtl/hbm3e/VX_hbm3e_secded.sv': 'fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024',
    'hw/rtl/libs/VX_1rw1r_ram.sv': '304cae4d615e6c736cad6f55628271d2a9ab199493022b621d8e1951d4ad8165',
    'hw/rtl/libs/VX_cyclic_arbiter.sv': '65f73270fe159b03cf9b2b55f2726f56d604347bf390788c189b4ce58f8ca447',
    'hw/rtl/libs/VX_demux.sv': '49a5e32d4b422d5b44dd9138394a850d9e2da05ae5eeb88b827345ba283cf8fc',
    'hw/rtl/libs/VX_dp_ram.sv': '2708a65f9788390a1d6d52f14f5c80e5c12e24d6c2da0d5024df810b136e7c31',
    'hw/rtl/libs/VX_elastic_buffer.sv': '2ad0357a2a819f99b17aad1fbd824f6007bf23dc97590d3920b150c8d392a96f',
    'hw/rtl/libs/VX_fifo_queue.sv': '40e572041434d04acefc5a4280d3a120d616d9ff13a6444bf0302807469bb217',
    'hw/rtl/libs/VX_find_first.sv': '148dbbfbc0eba6b9bb53a3a6ef656556a90fb71b5630329b206bfbd132cdee90',
    'hw/rtl/libs/VX_generic_arbiter.sv': '4b748f23f05b10a3393ae209d4218575f9835c01195bf9e396e01444c2661d0b',
    'hw/rtl/libs/VX_gto_arbiter.sv': '0644a5198aa89edbbea18775b821fb0531d2e4f18ccbf2992d5ac653a061cedd',
    'hw/rtl/libs/VX_lzc.sv': 'a25a05951796e2877886d5ade96304a71d130539fba125376cc14594d1f9eed8',
    'hw/rtl/libs/VX_matrix_arbiter.sv': 'd843cc7a45de3799f318f51a4e2aba0b10de8807242e68797b5fb490cd8f7966',
    'hw/rtl/libs/VX_onehot_encoder.sv': '0a6126e4509848399439ce33e06c04ed9ca3a971b9a941a522e2056d4a7ecada',
    'hw/rtl/libs/VX_onehot_mux.sv': 'd770e18f95bc6c87c99eba755ab49750ec439a2fc9d2e047daeb2ab5e91b7a97',
    'hw/rtl/libs/VX_pending_size.sv': '9b39947b0b624bf6cb400ef45f421b50d5d7631aa73acd121c86afc9f164e143',
    'hw/rtl/libs/VX_pipe_buffer.sv': '177aea5199922fd0d8254ab61bdbbfc0e88306055d3194b19af2aaee71194fe6',
    'hw/rtl/libs/VX_pipe_register.sv': '5fbb98c7dec6f3a9907cf83cc31e510380286fc34591a052786a0a103bd65cd3',
    'hw/rtl/libs/VX_popcount.sv': '4f9de6af2cfc56820889a5562a9060a5c9373c5b61eddcff375fdf392da8bc1c',
    'hw/rtl/libs/VX_priority_arbiter.sv': 'b6355a7d82606380f61bcb95c29b6eb72c700cfff24f15e1c0efc2a2cbd23c54',
    'hw/rtl/libs/VX_priority_encoder.sv': 'f8bd9d4a4cb3b3ffaa39fe058d9ee083c50b80c38d607f64fc842977e53a576a',
    'hw/rtl/libs/VX_rr_arbiter.sv': 'f201d241be65f955bc565d28d6a2af588a2542f504031805ad0703b9ccd24c0f',
    'hw/rtl/libs/VX_scan.sv': '1bf0cc6d47c1053b829611be58d3f8eaadcd0622c701e2fae6cd4ae8d2770443',
    'hw/rtl/libs/VX_sp_ram.sv': '2933fcb239d5379d20ab970f601497e27edc92dee375b822346a376d8fd411ad',
    'hw/rtl/libs/VX_stream_buffer.sv': 'b95c8552d2e712edf377daf63d59ea4838486cc7f655b7b765aa04c43b437203',
    'hw/rtl/mem/VX_lmem_engine.sv': '1e9e052b87b67e851be5c23723b6c129dcd63bcae8686ae929b791705dacf8a5',
    'hw/rtl/mem/VX_lmem_unit.sv': '82dcc9004f3633502e376bd5878edaf3d8672a46eb9878f5426dfd15b99f08b8',
    'hw/rtl/mem/VX_lsu_mem_if.sv': '01eaa6e81585645921ba88317e905abe3a79bd2b8028ef577fecfe8f66c5b8c8',
    'hw/rtl/mem/VX_mem_bus_if.sv': '5e35f819dc4aa57a4d5ed706527a3b6b0f3380bf6e2ee14e438f88a5786bbd89',
    'profiles/aigpu-b2-tile.json': '26cd420d56486808e8a62685e7533387103275beda82ba5b30296ac58c45d270',
    'vortex_opae.toml': '4940aa87da6b9636e684462aba1d3393d405fe0b4ac02d1d5797d13ff544cd42',
    P51_CPP.as_posix(): "dc9b8b5118c909fcc927205b161faec29a01b9e88cef8168cde7ed950f4b4015",
    P51_SV.as_posix(): "5fb46e02ee96f3bdba144870b578a83adcfd1aa5d7fd3a614863af1a2cbc6cf6",
}
NEW_PINS = {
    IMPORT.as_posix(): "fdfa878eed218d3318b1f0557d9491142bcfc1a98deb1d96e55a6b297f2b63a5",
    GENERATOR.as_posix(): "e5ce67632ef4a5539a2fddce9aa13419a7f51cf35adabf0fc8e1ffa3757ee137",
}
EXACT_FIXTURE = {
    TOP_FILE: "99208974c878dc483a39551addaf0c45d42154bc6c4eccc50ccbd093a6645c1a",
    CPP: "dedff810d62ce5c337ab236f2dc53fc08e4e6d20268f35fe2453cf330ba798b5",
}
PROJECTION_STDOUT_SHA256 = "3a24c92af88889e7d3cd477faf46abf65eae0080858e797f1335fd26bac62efe"
FROZEN_SHA256 = "4cdef209c0a6a8a11c097147f9ac9e992f64d70c2179e44ab0a6cdefd6346d6b"
SOURCE_LEDGER_SHA256 = "19278891a20b4083725fa4b7d6b1ec7c2f08a68230979a50383b15d30be7e526"
RTL_SHA256 = "b2b644a118ea917c3fe34cb1ad43760830dc997ac2a32ddcaedecf30c306f78e"
OPENED_SHA256 = "93a962a0fd23e1ce6dbf5e0b3959192c434e2d0ccb2dee51375a466b62c043d7"
CONFIGURED_HEADER_SHA256 = {
    'VX_config.vh': 'd9a123de82f2fce0a7f5df526be6498c899e379cc0e63613c1534711e5566508',
    'VX_types.vh': '1896f4b7c3872b40bd0f953e0f200ffa143da631f49150399ca098cc7f5cb120',
}
TOOL_MANIFEST_SHA256 = {
    'tool/verilator/bin/verilator_bin': '40a25f2221a514b53ccf4f1ca459f3b9f3060cb0bafd1d8b8f41016664c90586',
    'tool/verilator/share/verilator/include/verilated_std.sv': '1872ad8e8a22c658b652850ef2557669a1b7909684089691d5447cbf4bbacf94',
    'tool/verilator/share/verilator/include/verilated_std_waiver.vlt': '1f277392ff57efb247d3727265e162eed0459d068757bca49d743105916b7ce8',
}
SUPPORT_TOOLS = {
    "tool/verilator/bin/verilator": "fb2cc573b1055cf096c90e1efc9966fe56bdb4b265c83590cf2a49f7a0defcdf",
    "tool/verilator/share/verilator/bin/verilator_includer": "c563ccfa0a90a76d48a05551aaad8ff81875446c41b44bf4f288515accb2ed40",
    "tool/verilator/share/verilator/include/verilated.cpp": "689d3f48fe0da03ec085c26b197e8a3f11cc88baa55c6d836845570511e7ab0f",
    "tool/verilator/share/verilator/include/verilated_threads.cpp": "fa179d4c223c110f6566837a55a522e7842b4ed68a33fd0bb910fc5be1df2ce3",
    "tool/verilator/share/verilator/include/verilated.h": "c0432fe7bbb2d4100583048a2ec52ec346441ca2cba5dde41f28d952d2b6d7c5",
    "tool/verilator/share/verilator/include/verilated_types.h": "fa362d371573a489e199eb2ba90775c2e6a03e08e92f9f484ca48ccd55d3299e",
}
HOST_TOOLS = {
    "make": "8a229baf64671988cfb5af43ba3070c6ce7214cf32bcf96155115559d1466fa7",
    "cxx": "6b3696e4dcb85e1c949c732a02befa50e3983ecf94ce7e8e58d9d503b954b79d",
}
STOCK_SOURCE_LOG_SHA256 = 'b359bba72ff210db53a2804381da32c770139a3c96a4b419c6c9328a7bb28fe9'
RESULT = {
    "checks": 51270,
    "cycles": 3513,
    "commands": 3,
    "receipts": 3,
    "media_rejected": 1,
    "failure_prefix": 64,
    "span_rejected": 1,
    "success": 1,
    "verified_records": 3,
    "store_starts": 3,
    "store_results": 3,
    "fetch_starts": 2,
    "fetch_results": 2,
    "cta_starts": 1,
    "agg_results": 1,
    "cta_events": 2,
    "bank_writes": 64,
    "commits": 64,
    "stock_seeds": 18,
    "stock_reads": 58,
    "causal_stock_reads": 4,
    "source_reads": 63,
    "source_returns": 63,
    "payload_reads": 32,
    "payload_returns": 32,
    "payload_half0": 16,
    "payload_half1": 16,
    "p0": 32,
    "p1": 31,
    "p2": 6,
    "p3": 4,
    "p4": 32,
    "native_reads": 99,
    "native_writes": 6,
    "native_returns": 105,
    "phy_reads": 99,
    "phy_writes": 6,
    "phy_returns": 105,
    "lane0": 48,
    "lane1": 57,
    "modeled_writes": 5,
    "phy_write_failures": 1,
    "held_footer": 27,
    "held_lo": 27,
    "held_hi": 27,
    "held_meta": 10,
    "held_payload": 38,
    "held_fetch_after_agg": 9,
    "held_agg": 135,
    "held_cta": 10,
    "held_outer": 153,
    "held_next": 9,
}
SEALED_DIRECT_SOURCE = "ac7838ab6226282f3a73d8a30b81e825de6ee650"
SEALED_DIRECT_TREE = "7521f7d52a5da644c27c26a3b7811a245887fedc"
SEALED_STDOUT_SHA256 = "e38d42392d98bb2b931cce1ad06239f7afcebc8b4f433399a4c9ff6bab32b343"
DIRECT_MODEL_SHA256 = "6b1e9ef2cbade0ffdc86faa9734c144d10c17b27c8ad1973abec253069f0b808"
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


def stock_checker(path, sha):
    # Execute exactly the checked-in helper bytes, not a search-path import or .pyc.
    body = path.read_bytes()
    if hashlib.sha256(body).hexdigest() != sha:
        raise GateError("changed_stock_helper", "published stock diagnostic classifier changed")
    module = types.ModuleType("stock_diagnostic_helper")
    module.__file__ = str(path)
    exec(compile(body, str(path), "exec", dont_inherit=True), module.__dict__)
    if module.STRICT_STOCK_LOG_SHA256 != STOCK_SOURCE_LOG_SHA256 or len(module.STOCK_WARNINGS) != 5:
        raise GateError("changed_stock_policy", "expected five exact stock diagnostics")
    return module


def reject_stock_controls(check, transcript):
    lines = transcript.splitlines(keepends=True)
    first = next(index for index, line in enumerate(lines) if line.startswith("%Warning-"))
    original = lines[first]
    text_changed = original.rstrip("\n") + " changed diagnostic text\n"
    negatives = {
        "extra_stock_record": transcript + original,
        "missing_stock_record": "".join(lines[:first] + lines[first + 1:]),
        "changed_stock_record": "".join(lines[:first] + [text_changed] + lines[first + 1:]),
        "unlisted_diagnostic": transcript + "%Warning-WIDTH: foreign.sv:9:1: not an inherited diagnostic\n",
        "compiler_warning": transcript + "unmatched.cpp:1:1: warning: additional diagnostic\n",
        "verilator_error": transcript + "%Error: additional diagnostic\n",
        "verilator_fatal": transcript + "%Fatal: additional diagnostic\n",
    }
    for title, candidate in negatives.items():
        try:
            check(candidate)
        except RuntimeError:
            continue
        raise GateError("stock_control_failed", f"stock diagnostic policy accepted {title}")
    return list(negatives)


def digest_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def counters(transcript):
    grammar = re.escape(f"PASS {TARGET}") + "".join(
        f" {key}=(0|[1-9][0-9]*)" for key in RESULT
    ) + r"\n"
    match = re.fullmatch(grammar, transcript)
    if not match:
        raise GateError("invalid_result_record", "expected one complete ordered 128-byte tensor-import result")
    actual = dict(zip(RESULT, map(int, match.groups())))
    if (actual != RESULT or digest_text(transcript) != SEALED_STDOUT_SHA256
            or not (actual["checks"] > 0 and 0 < actual["cycles"] < MAX_CYCLES)):
        raise GateError("trajectory_changed", "measured two-beat tensor-import trajectory changed")
    return actual


def reject_counter_controls():
    good = f"PASS {TARGET}" + "".join(f" {key}={value}" for key, value in RESULT.items()) + "\n"
    counters(good)
    bad = ["", good + good, good.rstrip("\n"), good + "FAIL after baseline\n",
           good + "CHECKS_FAILED=1\n", good + "SVA_FAILURES=1\n",
           good + "Assertion failed\n", good.replace(TARGET, TARGET + "_other", 1),
           good.replace("checks=", "unknown_check=", 1),
           good.replace("cycles=", "checks=", 1),
           good.replace(f" checks={RESULT['checks']} cycles={RESULT['cycles']}",
                        f" cycles={RESULT['cycles']} checks={RESULT['checks']}", 1),
           good.replace(" commands=3", " commands=03", 1),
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


def tool_bindings(args):
    v = executable(args.verilator).resolve(strict=True)
    suite = v.parent.parent
    if v != suite / "bin/verilator":
        raise GateError("unexpected_tool_layout", "expected the pinned Verilator launcher")
    host = {"make": executable(args.make), "cxx": executable("c++")}
    expected = {**TOOL_MANIFEST_SHA256, **SUPPORT_TOOLS, **HOST_TOOLS}
    tools = {**host, **{name: suite / name.removeprefix("tool/verilator/")
                       for name in (*TOOL_MANIFEST_SHA256, *SUPPORT_TOOLS)}}
    if (any(p.resolve(strict=True).is_relative_to(ROOT) or not p.is_file() for p in tools.values())
            or fingerprints(tools) != expected):
        raise GateError("unbound_tool_bytes", "measured launcher, compiler or support bytes differ")
    return (v, host["make"], host["cxx"]), tools, expected


def checked_fixture(fixture):
    files = {name: fixture / name for name in EXACT_FIXTURE}
    if (fixture.resolve(strict=True) != fixture or sorted(p.name for p in fixture.iterdir()) != sorted(files)
            or any(p.resolve(strict=True) != p or not p.is_file() for p in files.values())
            or fingerprints(files) != EXACT_FIXTURE):
        raise GateError("unbound_generated_fixture", "P51-derived dense tensor test changed")
    return files


def discover(text, cwd, header_paths, checkout_rtl, tool_paths, argv):
    # S enumerates opened Verilog inputs. Generated C++ comes from the actual C record.
    fixture = cwd / FIXTURE / TOP_FILE
    fixture_role = FIXTURE + "/" + TOP_FILE
    expected = {"repository/" + p.relative_to(ROOT).as_posix(): h for p, h in checkout_rtl.items()}
    expected.update({"configured/hw/" + name: sha for name, sha in CONFIGURED_HEADER_SHA256.items()})
    expected.update(TOOL_MANIFEST_SHA256)
    expected[fixture_role] = EXACT_FIXTURE[TOP_FILE]
    roles = {p: "repository/" + p.relative_to(ROOT).as_posix() for p in checkout_rtl}
    roles.update({p: "configured/hw/" + name for name, p in header_paths.items()})
    roles.update({tool_paths[name].resolve(strict=True): name for name in TOOL_MANIFEST_SHA256})
    roles[fixture] = fixture_role
    loaded = {}
    for line in text.splitlines():
        if not line.startswith("S "):
            continue
        words = shlex.split(line)
        if len(words) != 9 or words[0] != "S" or not words[1].isdecimal():
            raise GateError("invalid_verilator_manifest", "malformed actual source-open record")
        p = (cwd / words[-1]).resolve(strict=True)
        role = roles.get(p)
        if not p.is_file() or not role or role in loaded or p.stat().st_size != int(words[1]):
            raise GateError("unbound_verilator_input", "extra, duplicate or changed actual opened dependency")
        loaded[role] = p
    if len(expected) != 63 or manifest_sha(expected) != OPENED_SHA256 or fingerprints(loaded) != expected:
        raise GateError("verilator_input_drift", "expected 57 repository, one generated SV, two headers and three Verilator opens")

    commands = [line for line in text.splitlines() if line.startswith("C ")]
    if len(commands) != 1:
        raise GateError("unbound_verilator_command", "expected one recorded translation command")
    outer = shlex.split(commands[0])
    if len(outer) != 2 or outer[0] != "C" or shlex.split(outer[1]) != list(map(str, argv)):
        raise GateError("unbound_verilator_command", "exact model, flags, ordered HDL or generated C++ changed")
    return loaded, expected


def reject_manifest_controls(check, text):
    cmd = next(line for line in text.splitlines() if line.startswith("C "))
    src = next(line for line in text.splitlines() if line.startswith("S "))
    a, b = (p.name for p in PARTS[:2])
    ordered = cmd.replace(a, "placeholder_hdl").replace(b, a).replace("placeholder_hdl", b)
    alternatives = {
        "wrong_top": text.replace(cmd, cmd.replace(TOP, TOP + "_other", 1), 1),
        "wrong_cpp": text.replace(cmd, cmd.replace(CPP, "other.cpp", 1), 1),
        "changed_hdl_order": text.replace(cmd, ordered, 1),
        "duplicate_command": text + cmd + "\n",
        "duplicate_open": text + src + "\n",
        "missing_open": text.replace(src + "\n", "", 1),
    }
    for case, alternate in alternatives.items():
        try:
            check(alternate)
        except (GateError, ValueError):
            continue
        raise GateError("manifest_control_failed", f"accepted altered model evidence: {case}")
    return list(alternatives)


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
    env = dict(os.environ, TMPDIR=str(temporary), PYTHONDONTWRITEBYTECODE="1", LC_ALL="C", CCACHE_DISABLE="1")
    for name in ("VERILATOR_BIN", "VERILATOR_ROOT", "MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKEFILES",
                 "OBJCACHE", "CPPFLAGS", "CXXFLAGS", "LDFLAGS", "LDLIBS", "CPATH", "CPLUS_INCLUDE_PATH",
                 "PYTHONPATH", "PYTHONHOME", "BASH_ENV", "ENV", "COMPILER_PATH",
                 "C_INCLUDE_PATH", "LIBRARY_PATH", "LD_LIBRARY_PATH", "LD_PRELOAD", "LD_AUDIT"):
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
    if (len(FROZEN_PINS) != 66 or len(NEW_PINS) != 2 or len(all_pins) != 68 or len(PARTS) != 31
            or set(FROZEN_PINS) & set(NEW_PINS) or set(NEW_PINS) != {IMPORT.as_posix(), GENERATOR.as_posix()}
            or manifest_sha(all_pins) != SOURCE_LEDGER_SHA256
            or not {str(p) for p in PARTS}.issubset(all_pins)
            or manifest_sha(FROZEN_PINS) != FROZEN_SHA256):
        raise GateError("invalid_source_scope", "invalid list of published or new service inputs")
    source_paths = {p: ROOT / p for p in (*all_pins, RUNNER.as_posix())}
    if any(p.resolve(strict=True) != p or not p.is_file() for p in source_paths.values()):
        raise GateError("unsealed_source_path", "inputs must be direct checkout files")
    sources = fingerprints(source_paths)
    if len(sources) != 69 or any(sources[p] != sha for p, sha in all_pins.items()):
        raise GateError("source_drift", "a published or released bench input differs from its sealed bytes")
    rtl_ledger = {name: sha for name, sha in all_pins.items()
                  if Path(name).suffix in (".sv", ".vh") and name != P51_SV.as_posix()}
    if len(rtl_ledger) != 57 or manifest_sha(rtl_ledger) != RTL_SHA256:
        raise GateError("invalid_rtl_scope", "checkout Verilator input projection differs")
    checkout_rtl = {ROOT / name: sha for name, sha in rtl_ledger.items()}
    policy = stock_checker(ROOT / HELPER, FROZEN_PINS[HELPER.as_posix()])
    if any(FROZEN_PINS.get(p) != sha for p, sha in policy.STOCK_FILES.items()):
        raise GateError("unbound_stock_warning_source", "stock classifier references unsealed source bytes")
    check_stock = policy.check_stock_diagnostics
    (verilator, make, cxx), tool_paths, tools = tool_bindings(args)
    controls = reject_counter_controls()
    receipt.update(
        source_sha256=sources, frozen_dependency_sha256=FROZEN_SHA256, checkout_hdl_sha256=RTL_SHA256,
        tool_sha256=tools, tool_launcher_sha256={k: tools[k] for k in ("tool/verilator/bin/verilator", "make", "cxx")},
        rejected_parser_controls=controls,
        strict_stock_warning_baseline_sha256=STOCK_SOURCE_LOG_SHA256,
        inherited_warning_baseline={"count": 5, "source_sha256": policy.STOCK_FILES, "steps": ["lint", "translate"]},
    )

    text = step("verilator.version", [verilator, "--version"], timeout=10)
    if text != "Verilator 5.050 2026-07-01 rev v5.050\n":
        raise GateError("verilator_version", "the configured gate requires pinned Verilator 5.050")
    receipt["verilator_version"] = VERSION
    step("configure", [ROOT / "configure", *CONFIGURE_ARGS], cwd=configured, timeout=60)
    config_paths = {name: configured / "hw" / name for name in CONFIGURED_HEADER_SHA256}
    if any(p.resolve(strict=True) != p for p in config_paths.values()) or fingerprints(config_paths) != CONFIGURED_HEADER_SHA256:
        raise GateError("configured_headers_changed", "isolated B2 XLEN64 generated headers do not match")
    receipt["configured_header_sha256"] = CONFIGURED_HEADER_SHA256
    fixture = out / FIXTURE
    projection = step("derive", [sys.executable, ROOT / GENERATOR, ROOT / DV, fixture], timeout=30)
    if digest_text(projection) != PROJECTION_STDOUT_SHA256:
        raise GateError("changed_projection_receipt", "exact source-bound generator receipt differs")
    generated = checked_fixture(fixture)
    receipt.update(generated_fixture_sha256=EXACT_FIXTURE,
                   frozen_p51_fixture_sha256={p.name: sources[p.as_posix()] for p in (P51_SV, P51_CPP)})
    common = ["--language", "1800-2012", "-DSIMULATION", "-DNDEBUG", "-DASSERTIONS",
              "-DVX_CFG_XLEN=64", "-DVX_CFG_XLEN_64", "--assert", "-Wall", "-Wno-fatal", "--top-module", TOP,
              *(f"-I{p}" for p in [configured / "hw", *(ROOT / p for p in INCLUDES)])]
    src_args = [*(ROOT / p for p in PARTS), generated[TOP_FILE]]
    lint = step("lint", [verilator, *common, "--lint-only", "--Mdir", "lint.obj", *src_args], accept_stock=True)
    receipt["rejected_warning_controls"] = reject_stock_controls(check_stock, lint)
    obj = out / "obj"
    argv = (*common, "--cc", "--exe", "--output-split", "0", "--Mdir", "obj",
            "-CFLAGS", "-std=c++17", *src_args, generated[CPP])
    step("translate", [verilator, *argv], accept_stock=True)
    phase[0] = "elaboration_manifest"
    classes = obj / f"V{TOP}_classes.mk"
    if re.search(rb"^VM_PARALLEL_BUILDS = 0$", classes.read_bytes(), re.MULTILINE) is None:
        raise GateError("parallel_or_pch_build", "generated build did not disable split/PCH compilation")
    manifest = obj / f"V{TOP}__verFiles.dat"
    manifest_text = manifest.read_bytes().decode("utf-8", errors="strict")
    bind = lambda text: discover(text, out, config_paths, checkout_rtl, tool_paths, argv)
    loaded, loaded_hashes = bind(manifest_text)
    receipt["rejected_manifest_controls"] = reject_manifest_controls(bind, manifest_text)
    receipt["verilator_command_binding"] = {
        "hdl_top": TOP, "cpp_fixture": FIXTURE + "/" + CPP, "cpp_sha256": EXACT_FIXTURE[CPP],
        "explicit_prefix": False, "ordered_hdl": [p.as_posix() for p in PARTS] + [FIXTURE + "/" + TOP_FILE],
    }
    manifests = (digest(manifest), digest(classes))
    receipt.update(verilator_input_sha256=loaded_hashes, opened_input_ledger_sha256=OPENED_SHA256,
                   manifest_sha256=manifests[0], classes_sha256=manifests[1])
    cxx_cmd = shlex.quote(str(cxx))
    step("compile", [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                     f"CXX={cxx_cmd}", f"LINK={cxx_cmd}"], cwd=obj, timeout=COMPILE_SECONDS)
    if any(p.suffix in (".gch", ".pch") for p in out.rglob("*")):
        raise GateError("unexpected_pch", "focused run generated a precompiled header")
    binary = obj / f"V{TOP}"
    binary_sha = digest(binary)
    result = counters(step("simulate", [binary], timeout=SIM_SECONDS))
    phase[0] = "postflight"
    sample()
    checked_fixture(fixture)
    if (fingerprints(source_paths) != sources or fingerprints(tool_paths) != tools
            or digest(out / "derive.log") != PROJECTION_STDOUT_SHA256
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
        "scope": "opt-in 128-byte stored gzip to two matched full writes, exact acknowledged payload grant, "
                 "physical transposed rank-five bank writes/readbacks and independently held P32/P9 terminals. "
                 "Measured stride68 rejection and matched upper WRITE error reporting prefix64 without fetch or child. "
                 "Modeled PHY, not default route, rollback, global exclusivity or hardware qualification.",
        "bound_direct_source": SEALED_DIRECT_SOURCE, "bound_direct_tree": SEALED_DIRECT_TREE,
        "bound_direct_stdout_sha256": SEALED_STDOUT_SHA256, "bound_direct_model_sha256": DIRECT_MODEL_SHA256,
        "record_bytes": 128,
        "profile": "aigpu-b2-tile", "xlen": 64, "osversion": "ubuntu/focal", "guard_clients": 5,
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
    print(f"DXA 128-byte gzip read-ahead tensor import {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
