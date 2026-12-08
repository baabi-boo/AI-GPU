#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify typed guarded transfer through unchanged stock local barrier modules."""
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
TARGET = "dxa_v2_guarded_cta_txbar_bridge"
TOP = "tb_" + TARGET + "_top"
CPP = DV / ("tb_" + TARGET + ".cpp")
RUNNER = DV / ("run_" + TARGET + ".py")
IMPORT = DXA / "VX_dxa_v2_guarded_cta_txbar_bridge.sv"
TOP_FILE = DV / (TOP + ".sv")
PARTS = (
    RTL / "VX_gpu_pkg.sv", RTL / "dxa/VX_dxa_pkg.sv", RTL / "VX_trace_pkg.sv",
    *(DXA / ("VX_dxa_v2_" + n + ".sv") for n in ("tensor_map", "de_feed", "engine", "lmem_store", "top", "hbm_read",
        "hbm", "cta_lmem_bridge", "completion_receiver", "cta_completion_dispatch", "guarded_cta_service",
        "guarded_descriptor_fetch", "guarded_descriptor_publish", "guarded_descriptor_service")),
    *(RTL / "de" / ("VX_de_" + n + ".sv") for n in ("lz_parser", "deflate_parser", "top")),
    *(RTL / "hbm3e" / ("VX_hbm3e_" + n + ".sv") for n in ("scheduler", "secded", "controller", "beat_guard", "guarded_top")),
    *(RTL / "mem" / ("VX_" + n + ".sv") for n in ("mem_bus_if", "lsu_mem_if", "gbar_bus_if", "lmem_engine", "lmem_unit")),
    *(RTL / "interfaces" / ("VX_" + n + ".sv") for n in ("execute_if", "result_if", "warp_ctl_if", "warp_shared_if", "txbar_bus_if")),
    *(RTL / "core" / ("VX_" + n + ".sv") for n in ("wctl_unit", "warp_shared_unit", "bar_unit")),
    IMPORT, TOP_FILE,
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
STEP_SECONDS = 180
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
    'hw/rtl/VX_trace_pkg.sv': '6db81aed749c9c65ddbc0fd3a50affa99dfabb53d6f23c955c88b34a2b64bab0',
    'hw/rtl/cache/VX_amo_alu.sv': '2da3e7b5ad77655f15c9a69f92888016e77cf0812a26c07285975e8d47e3097a',
    'hw/rtl/cache/VX_amo_unit.sv': '8f83bd1e76b2e5197a14eb745133368690e10fe87d005a401e5298a15baae3a4',
    'hw/rtl/cache/VX_cache_define.vh': '4caa71582e5b176c1c814d7392916e3cc9e0f4cc2dadaf553802853614436bc5',
    'hw/rtl/core/VX_bar_unit.sv': '1bdf82a33ed9703c03cf0da331f998f4f8b3bbc1ff8372b013f2d5f5fdb3ae96',
    'hw/rtl/core/VX_warp_shared_unit.sv': 'f3f4ed256fb4eff50f423c4df8f4e15e8312dd93d6bb5bf2ee182bba6d44d5dd',
    'hw/rtl/core/VX_wctl_unit.sv': 'da004ac2dc1f89c09c2651634f2a51da414a73e92ccbafced409d970b94712b4',
    'hw/rtl/de/VX_de_deflate_parser.sv': 'fb25c85c5e7c1f9c50a919cf47d001ffa728a61314389efb936d07a555b95803',
    'hw/rtl/de/VX_de_lz_parser.sv': 'a4fa637435542e1b1516b28432d6a723c100d95d6d24fc9c4d16b12470285066',
    'hw/rtl/de/VX_de_top.sv': 'bb3efb060dd2549f401b7fb19e3fe155b5a8109cc15e2765e39fa6f117cca2f3',
    'hw/rtl/dxa/VX_dxa_pkg.sv': '65b5cedf8779ce936ae9436e67f98a71bf441e26c9b5be5cd1e885ecab479134',
    'hw/rtl/dxa/v2/VX_dxa_v2_completion_receiver.sv': '3ecccad7d72e4629605348a79affdfddc56bf0221ec1e3f9767c243ecf5c119b',
    'hw/rtl/dxa/v2/VX_dxa_v2_cta_completion_dispatch.sv': '0a4cfa7f03313af8c7e8c2ac63859a02c83112ac4ea821f2eb06a7df0a6aa0a1',
    'hw/rtl/dxa/v2/VX_dxa_v2_cta_lmem_bridge.sv': '5b1fee0925cae4408016b1a0fda795a1856d3642a2291d113c8c2f72ed77cf62',
    'hw/rtl/dxa/v2/VX_dxa_v2_de_feed.sv': '6e0064684163ac0db96db365c7dd56f3bc03a8dd7bd21e8b9db10f6699ca178a',
    'hw/rtl/dxa/v2/VX_dxa_v2_engine.sv': '27c7efb6fd9bbe9d25b6b6dd95ec72fdb62fa02ad25e369918f1157bc69f9c59',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_cta_service.sv': '89fb1b5fea4a79da728e137db7210f72162e27a507224b62076d889e49e8cb5a',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_fetch.sv': '307da177338e72a2e75bf2a88fcad8731379538c7ee56b2221cd1cd42e3e7bd3',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_publish.sv': '8e855bd87c98fe1d05628635ccce4c7be417196e4a37f3a0809c43ddb13f6020',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_descriptor_service.sv': '38e33aa92f18be6cade6dd4cd452f86a217f6153abd4ca98203672807746275e',
    'hw/rtl/dxa/v2/VX_dxa_v2_hbm.sv': 'cc21e157c0c99894977e0e04f958e1c66e1492e68bc84eaf67524167c31ca457',
    'hw/rtl/dxa/v2/VX_dxa_v2_hbm_read.sv': 'f8c2e83212fbce1f26ef3c9825afe9ce5dd5d94177405e5a56a5444286d77b56',
    'hw/rtl/dxa/v2/VX_dxa_v2_lmem_store.sv': 'b50fa7afce2d1d033f7cb0e86efd390fc011272158467e20e715733ecb96afb8',
    'hw/rtl/dxa/v2/VX_dxa_v2_tensor_map.sv': 'ca3f2ec0936c87f0fdee83e84446b1777fa1e3cf0704eb5a1a7e1dff43cf4b5a',
    'hw/rtl/dxa/v2/VX_dxa_v2_top.sv': 'f2a2929b79a3c500653e96c25841783cbfa39201690ea9e601b64a0bd0333f05',
    'hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv': '696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e',
    'hw/rtl/hbm3e/VX_hbm3e_controller.sv': '3362bed3e9e1364df63906ff096e109022154f2568e9af580cbcb8255575409b',
    'hw/rtl/hbm3e/VX_hbm3e_guarded_top.sv': 'e32ab05d3e89b1b08c6190ca743fdc8f64ff43b4384ed2bc73801299f5af4226',
    'hw/rtl/hbm3e/VX_hbm3e_scheduler.sv': '3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68',
    'hw/rtl/hbm3e/VX_hbm3e_secded.sv': 'fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024',
    'hw/rtl/interfaces/VX_execute_if.sv': '5902b04e31dd787cebb400f6dbba4ac5dfbdfeeb25b6d493155d8fbfdade2084',
    'hw/rtl/interfaces/VX_result_if.sv': 'c0250e2df689dd8e1998c9bd2ebe6791ceeffa099e4bf46abc78937939a2e275',
    'hw/rtl/interfaces/VX_txbar_bus_if.sv': 'e98de56d5e3967b6c8fcd3ff73a733dbc04b639333b3d0294b384f1be3120730',
    'hw/rtl/interfaces/VX_warp_ctl_if.sv': 'd230776fea8f61f6230aba44a76e070164c2be459e7ad32e1e8d698c6a7e8f4e',
    'hw/rtl/interfaces/VX_warp_shared_if.sv': 'd97ae70015a73258032ea9c3e0221a1bf273dcd794218052aff8908a3154536d',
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
    'hw/rtl/libs/VX_stream_arb.sv': 'd3d2b68987de56185c40f691ed6d2ac6b5683684a229016016668750ca37abd4',
    'hw/rtl/libs/VX_stream_buffer.sv': 'b95c8552d2e712edf377daf63d59ea4838486cc7f655b7b765aa04c43b437203',
    'hw/rtl/mem/VX_gbar_bus_if.sv': 'd0959ddd955bf28103d6b2d9cd0da3164a19b99ace4d41416dbca68cb6020dd8',
    'hw/rtl/mem/VX_lmem_engine.sv': '1e9e052b87b67e851be5c23723b6c129dcd63bcae8686ae929b791705dacf8a5',
    'hw/rtl/mem/VX_lmem_unit.sv': '82dcc9004f3633502e376bd5878edaf3d8672a46eb9878f5426dfd15b99f08b8',
    'hw/rtl/mem/VX_lsu_mem_if.sv': '01eaa6e81585645921ba88317e905abe3a79bd2b8028ef577fecfe8f66c5b8c8',
    'hw/rtl/mem/VX_mem_bus_if.sv': '5e35f819dc4aa57a4d5ed706527a3b6b0f3380bf6e2ee14e438f88a5786bbd89',
}
NEW_PINS = {
    'hw/dv/hbm_de/tb_dxa_v2_guarded_cta_txbar_bridge.cpp': 'f72b10da1898e1dde416aac9c0177e1a667a32ee1f82c78e43c2256313edc95e',
    'hw/dv/hbm_de/tb_dxa_v2_guarded_cta_txbar_bridge_top.sv': 'da35a3ecd269ff5db8efe4d428783efd4c208b911bb099c7819e8f67a3f3a264',
    'hw/rtl/dxa/v2/VX_dxa_v2_guarded_cta_txbar_bridge.sv': '63895f0f3fc62fdde54a4648920be1e8336e49f1289a9141c077eb4f10a30b45',
}
FROZEN_SHA256 = "93381d77a0d56908b3475fc6926a42ea6cd7d40c8bcba1b0714184a728c5b0b9"
RTL_SHA256 = "5626ec7c66c5b714b7cd7b092a5d0505bf2eea7c816dc00d843d1ea0952f13d8"
CONFIGURED_HEADER_SHA256 = {
    'VX_config.vh': 'ae0d0729b61e6cdb1520cf3eb571329867f73b545f0b5920ae1813ff01a75ca5',
    'VX_types.vh': '1896f4b7c3872b40bd0f953e0f200ffa143da631f49150399ca098cc7f5cb120',
}
TOOL_MANIFEST_SHA256 = {
    'tool/verilator/bin/verilator_bin': '40a25f2221a514b53ccf4f1ca459f3b9f3060cb0bafd1d8b8f41016664c90586',
    'tool/verilator/share/verilator/include/verilated_std.sv': '1872ad8e8a22c658b652850ef2557669a1b7909684089691d5447cbf4bbacf94',
    'tool/verilator/share/verilator/include/verilated_std_waiver.vlt': '1f277392ff57efb247d3727265e162eed0459d068757bca49d743105916b7ce8',
}
STOCK_RECORDS = [{'path': 'hw/rtl/libs/VX_popcount.sv', 'code': 'DECLFILENAME', 'line': 17, 'column': 8, 'message': "Filename 'VX_popcount' does not match MODULE name: 'VX_popcount63'", 'source_sha256': '4f9de6af2cfc56820889a5562a9060a5c9373c5b61eddcff375fdf392da8bc1c'}, {'path': 'hw/rtl/libs/VX_dp_ram.sv', 'code': 'REDEFMACRO', 'line': 47, 'column': 28, 'message': "Redefining existing define: 'RAM_WRITE_ALL', with different value: '`RAM_RESET_BLOCK \\", 'source_sha256': '2708a65f9788390a1d6d52f14f5c80e5c12e24d6c2da0d5024df810b136e7c31'}, {'path': 'hw/rtl/libs/VX_sp_ram.sv', 'code': 'REDEFMACRO', 'line': 47, 'column': 28, 'message': "Redefining existing define: 'RAM_WRITE_ALL', with different value: '`RAM_RESET_BLOCK \\", 'source_sha256': '2933fcb239d5379d20ab970f601497e27edc92dee375b822346a376d8fd411ad'}, {'path': 'hw/rtl/libs/VX_dp_ram.sv', 'code': 'REDEFMACRO', 'line': 68, 'column': 32, 'message': "Redefining existing define: 'RAM_WRITE_WREN', with different value: '`RAM_RESET_BLOCK \\", 'source_sha256': '2708a65f9788390a1d6d52f14f5c80e5c12e24d6c2da0d5024df810b136e7c31'}, {'path': 'hw/rtl/libs/VX_sp_ram.sv', 'code': 'REDEFMACRO', 'line': 68, 'column': 32, 'message': "Redefining existing define: 'RAM_WRITE_WREN', with different value: '`RAM_RESET_BLOCK \\", 'source_sha256': '2933fcb239d5379d20ab970f601497e27edc92dee375b822346a376d8fd411ad'}, {'path': 'hw/rtl/dxa/VX_dxa_pkg.sv', 'code': 'UNUSEDPARAM', 'line': 24, 'column': 16, 'message': "Parameter is not used: 'DXA_LMEM_WORD_SIZE'", 'source_sha256': '65b5cedf8779ce936ae9436e67f98a71bf441e26c9b5be5cd1e885ecab479134'}, {'path': 'hw/rtl/dxa/VX_dxa_pkg.sv', 'code': 'UNUSEDPARAM', 'line': 25, 'column': 16, 'message': "Parameter is not used: 'DXA_LMEM_ADDR_W'", 'source_sha256': '65b5cedf8779ce936ae9436e67f98a71bf441e26c9b5be5cd1e885ecab479134'}, {'path': 'hw/rtl/dxa/VX_dxa_pkg.sv', 'code': 'UNUSEDPARAM', 'line': 32, 'column': 16, 'message': "Parameter is not used: 'DXA_DESC_SLOT_W'", 'source_sha256': '65b5cedf8779ce936ae9436e67f98a71bf441e26c9b5be5cd1e885ecab479134'}, {'path': 'hw/rtl/dxa/VX_dxa_pkg.sv', 'code': 'UNUSEDPARAM', 'line': 50, 'column': 16, 'message': "Parameter is not used: 'DXA_DESC_META_TOTAL_BITS'", 'source_sha256': '65b5cedf8779ce936ae9436e67f98a71bf441e26c9b5be5cd1e885ecab479134'}, {'path': 'hw/rtl/dxa/VX_dxa_pkg.sv', 'code': 'UNUSEDPARAM', 'line': 86, 'column': 16, 'message': "Parameter is not used: 'DXA_DEST_ROWMAJOR'", 'source_sha256': '65b5cedf8779ce936ae9436e67f98a71bf441e26c9b5be5cd1e885ecab479134'}, {'path': 'hw/rtl/dxa/VX_dxa_pkg.sv', 'code': 'UNUSEDPARAM', 'line': 87, 'column': 16, 'message': "Parameter is not used: 'DXA_DEST_KMAJOR'", 'source_sha256': '65b5cedf8779ce936ae9436e67f98a71bf441e26c9b5be5cd1e885ecab479134'}, {'path': 'hw/rtl/dxa/VX_dxa_pkg.sv', 'code': 'UNUSEDPARAM', 'line': 89, 'column': 16, 'message': "Parameter is not used: 'DXA_DEST_BLOCKMAJOR'", 'source_sha256': '65b5cedf8779ce936ae9436e67f98a71bf441e26c9b5be5cd1e885ecab479134'}]
RESULT = {'checks': 5111, 'cycles': 921, 'epochs': 4, 'guard': 24, 'phy': 24, 'media_failures': 1, 'source': 8, 'bank_writes': 7, 'readbacks': 6, 'cta': 4, 'terminals': 4, 'typed_errors': 1, 'expect': 4, 'arrive': 4, 'waits': 3, 'txbar': 3, 'warp_wakes': 3, 'releases': 3, 'reject_probes': 6, 'wctl_returns': 38, 'held_media': 36, 'prearrive': 24, 'held_typed': 42, 'held_waiter': 16, 'held_txbar': 24, 'held_owner': 24, 'quarantine': 16}
SEALED_DIRECT_SOURCE = 'c70b91a4fd487be1dea0666de0504e6b71c09602'
SEALED_STDOUT_SHA256 = '7ee66c72f32a57a29bbe24f1e8421aa6fc37b5485f8cf808df1ddbc70d919262'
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
        raise GateError("invalid_result_record", "expected one complete typed RV64 mailbox result")
    actual = dict(zip(RESULT, map(int, match.groups())))
    if (actual != RESULT or digest_text(transcript) != SEALED_STDOUT_SHA256
            or not (actual["checks"] > 0 and 0 < actual["cycles"] < MAX_CYCLES)):
        raise GateError("trajectory_changed", "directed typed RV64 mailbox result changed")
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
    if len(expected) != 75 or fingerprints(loaded) != expected:
        raise GateError("verilator_input_drift", "not exactly the measured 70 repository, 2 configured, 3 tool inputs")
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
    if (len(FROZEN_PINS) != 71 or len(NEW_PINS) != 3 or len(all_pins) != 74 or len(PARTS) != 40
            or set(FROZEN_PINS) & set(NEW_PINS) or set(NEW_PINS) != {str(IMPORT), str(TOP_FILE), str(CPP)}
            or not {str(p) for p in PARTS}.issubset(all_pins)
            or manifest_sha(FROZEN_PINS) != FROZEN_SHA256):
        raise GateError("invalid_source_scope", "invalid list of published or new service inputs")
    source_paths = {p: ROOT / p for p in (*all_pins, RUNNER.as_posix())}
    if any(p.resolve(strict=True) != p or not p.is_file() for p in source_paths.values()):
        raise GateError("unsealed_source_path", "inputs must be direct checkout files")
    sources = fingerprints(source_paths)
    if len(sources) != 75 or any(sources[p] != sha for p, sha in all_pins.items()):
        raise GateError("source_drift", "a published or released bench input differs from its sealed bytes")
    rtl_ledger = {name: sha for name, sha in all_pins.items() if Path(name).suffix in (".sv", ".vh")}
    if len(rtl_ledger) != 70 or manifest_sha(rtl_ledger) != RTL_SHA256:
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
    sources_argv = [ROOT / p for p in PARTS]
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
        "scope": "opt-in guarded CTA completion driving authentic stock WCTL and local barrier blocks; "
                 "modeled guarded backend, no shared CPU/HBM coherence, legacy ABI, default route or physical claim",
        "bound_direct_source": SEALED_DIRECT_SOURCE,
        "private_core_configuration": "private stock RV64 core geometry, WCTL and barrier blocks, no full VX_core or ISA execution",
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
    print(f"DXA guarded CTA stock TXBAR bridge {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
