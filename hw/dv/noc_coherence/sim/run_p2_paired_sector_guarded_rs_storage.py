#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the optional paired-sector storage profile with fresh asserted native runs.

This target mounts real P116 sector residency and P97 RS1 logic with modeled
media. It does not exercise the stock coherent SoC, physical HBM, or a
legacy/default route. The direct reference and the configured checkout are
distinct provenance records.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tarfile
from types import ModuleType


RUNNER = Path(__file__).resolve()
ROOT = RUNNER.parents[4]
DV = "hw/dv/noc_coherence/sim"
HBM_DV = "hw/dv/hbm_de"
HBM = "hw/rtl/hbm3e"
TOP = "tb_p2_paired_sector_guarded_rs_storage_top"
MODEL = "V" + TOP
ENDPOINT = "hw/rtl/coherence/l2_slc/VX_l2_paired_sector_backing_endpoint.sv"
PRODUCT = "hw/rtl/ucie/bridge/VX_p2_paired_sector_guarded_rs_storage_top.sv"
BOARD = f"{DV}/{TOP}.sv"
DRIVER = f"{DV}/{TOP}.cpp"
GOLD = f"{DV}/p2_golden_ref.cpp"
GOLD_H = f"{DV}/p2_golden_ref.h"
RS_ORACLE = f"{HBM_DV}/p102_rs_codeword_ref.hpp"
WORKFLOW = f"{HBM_DV}/run_hbm3e_p2_response_owner.py"
TOOLS = f"{HBM_DV}/run_hbm3e_banked_guarded_rs_span_service.py"
PARENT = "1101d484bc6e6745f27be9809e0b2f86d0628bf8"

SPAN_SOURCE = f"{HBM}/VX_hbm3e_banked_guarded_secded_span_service.sv"
RS_PATROL = f"{HBM}/VX_hbm3e_banked_guarded_rs_patrol_service.sv"
RS_CODEWORD = f"{HBM}/VX_hbm3e_banked_guarded_rs_codeword_top.sv"
SCRUB_PATROL = f"{HBM}/VX_hbm3e_guarded_scrub_patrol.sv"
ORIG_OWNER = f"{HBM}/VX_hbm3e_p2_response_owner.sv"
ORIG_ADDR26 = f"{HBM}/VX_hbm3e_rs_slice_backing_port.sv"
SPAN_PROJECT = "hw/scripts/derive_hbm3e_banked_guarded_rs_span.py"
ADDR_PROJECT = "hw/scripts/derive_hbm3e_rs_slice_backing_port_addr26.py"
OWNER_PROJECT = "hw/scripts/derive_hbm3e_p2_paired_sector_response_owner.py"
P97_TOP = f"{HBM}/VX_hbm3e_banked_guarded_rs_p2_backing_top.sv"

# The first 20 pins are the explicit original HDL order. The source and tool
# file roles below are checked by byte, and all tracked inputs against Git.
PINS = {
    "hw/rtl/noc/VX_noc_pkg.sv": "cff63bc554d2a11e93242e5d069880909dc67b23d8aa827bfe74a07df4150085",
    "hw/rtl/coherence/VX_l2_moesi_pkg.sv": "0f3b1e303e053d614233aa0e58970f72ab4bad884d9b6f30794f868b31c5eeae",
    "hw/rtl/ucie/VX_ucie_pkg.sv": "5c32dcf08ec081547bb45e7f9c5d483928650f6498dde9d9413b8d94885458e9",
    "hw/rtl/ucie/VX_p2_coh_bridge_pkg.sv": "b5a51615856191ef68f54ca70f7e44f1dd46f94378e639d6cf8c6c4851d607a8",
    "hw/rtl/libs/VX_sp_ram.sv": "2933fcb239d5379d20ab970f601497e27edc92dee375b822346a376d8fd411ad",
    "hw/rtl/coherence/l2_slc/VX_l2_data_bank.sv": "4487b78dcc3038752255c9145a8c2ea8fc28c63455a62f1937b8cba762c704ec",
    "hw/rtl/coherence/l2_slc/VX_l2_ecc_enc.sv": "5f42f827ca2283e42e7c508f5ee5f7ae949a3abbe291641718d943db48f3366a",
    "hw/rtl/coherence/l2_slc/VX_l2_ecc_dec.sv": "e300783dce05434a452d12dc61c87898db36c6dc03c71a89d3c0736bf34d43f7",
    "hw/rtl/coherence/l2_slc/VX_l2_sector_residency.sv": "bf50d30b01e9a2061917aedb796b4bbd0ff175d643809d69b77254a60b18db6d",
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
    "hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_patrol_service.sv": "353b6314206e082f11cdd77115b8229e32ab172ca3cd2abf35f6255dec654e79",
    "hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_p2_backing_top.sv": "6357c7f088355d0bd16b815e16f34bf4bb87b40413e37b48dd6116364ea604e7",
    "hw/rtl/hbm3e/VX_hbm3e_p2_response_owner.sv": "26bafa5331514eb590594d5da18601410c7237d191a9f5ca5f5808d017938f25",
    "hw/rtl/hbm3e/VX_hbm3e_rs_slice_backing_port.sv": "d80d67a91c51ea6b37a0cabafac4c11206fd0069c60da753991ad530af3a99c8",
    "hw/scripts/derive_hbm3e_banked_guarded_rs_span.py": "a2a7a564eda007a968ac600b0338074466d3f417a21120c9addb3245d38348e3",
    "hw/scripts/derive_hbm3e_rs_slice_backing_port_addr26.py": "90e8eb35a7aba4cdb6b3ca2fbed24e795d35eee3eb22169b5e2ac4419f5b1ad1",
    "hw/rtl/VX_platform.vh": "0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e",
    "hw/rtl/VX_scope.vh": "14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008",
    "hw/dv/hbm_de/p102_rs_codeword_ref.hpp": "f2bb9211af02e650515dfd3aba5ae386207161168029f253c98270d37e7fbe51",
    "hw/dv/noc_coherence/sim/p2_golden_ref.cpp": "8f9681ca24c22953e34689c75e6271665cea4cf390e7653ad58fd5558d546852",
    "hw/dv/noc_coherence/sim/p2_golden_ref.h": "bdaad94d8386a7795659882f9b933439ac5a4e8bc598961027849bca5e28de22",
    "hw/rtl/hbm3e/VX_hbm3e_banked_guarded_secded_span_service.sv": "362191d2a97d78c58ceb44d479bac8ca6a2f93e7d20aa48b7691173f9cfa2566",
    "hw/dv/hbm_de/run_hbm3e_p2_response_owner.py": "51843e56694686e736ba24c9e8d2f161ff880d67664a9a23eda34ffee8903e34",
    "hw/dv/hbm_de/run_hbm3e_banked_guarded_rs_span_service.py": "7fba9731d3b351133c268258972c62a8f7ba99fe45d0121ce1370135a9bb3660",
    "hw/scripts/derive_hbm3e_p2_paired_sector_response_owner.py": "fe61b57a0f4286c5dc79176d0012c694b70c90da99b2314b4baf3c06ff8dad20",
    "hw/rtl/coherence/l2_slc/VX_l2_paired_sector_backing_endpoint.sv": "bc12ce88a1389768af02efe43bb2159d14c2de77c46556f82b73a488f2052ffc",
    "hw/rtl/ucie/bridge/VX_p2_paired_sector_guarded_rs_storage_top.sv": "7ad527ac4f6d3523ac8e63e3f0fa147899f49fedcd927d40aa9e289836581323",
    "hw/dv/noc_coherence/sim/tb_p2_paired_sector_guarded_rs_storage_top.sv": "a483a715855e87273d6271ccad31d75fad7af8889808844ff3662e808b047172",
    "hw/dv/noc_coherence/sim/tb_p2_paired_sector_guarded_rs_storage_top.cpp": "176025b7dfff2f6016687cb662170b8b3b82b30aced9de4187bab9f35adf8c10",
}
OVERLAYS = (OWNER_PROJECT, ENDPOINT, PRODUCT, BOARD, DRIVER)
SPAN = "derived/span/VX_hbm3e_banked_guarded_rs_span_service.sv"
SPAN_MANIFEST = "derived/span/banked-guarded-rs-span.json"
ADDR = "derived/VX_hbm3e_rs_slice_backing_port_addr26.sv"
ADDR_MANIFEST = "derived/rs-slice-backing-addr26.json"
OWNER = "derived/VX_hbm3e_p2_paired_sector_response_owner.sv"
OWNER_MANIFEST = "derived/paired-sector-response-owner.json"
GENERATED = {
    SPAN: "374f1286db5e3ad4781e1307fbaa042c05be9ea11012ea7f44b73a8c30c88095",
    SPAN_MANIFEST: "75387a253921deb8c320b8096da3f03b35d657840fe9dce9903bfe3746618878",
    ADDR: "ac8cfdb64d7b24b1e947be437ef3601fb4207e8079ecd50edcbc34b1198edeee",
    ADDR_MANIFEST: "ccb5b892bb46b14c0e0faeea3a7f92c6fd9c26afba9955550a8260d1a3bc7d0b",
    OWNER: "5ad8296b57bfbb506b65ca3aadbb6301f63538b596673da172fd86e57b0b4835",
    OWNER_MANIFEST: "2e26a10c3bcb8ddc0ab7b004f3bbc3bd6b6e33f6e52efbc10ae44e7189df11ad",
}
HDL = (*tuple(PINS)[:20], SPAN, ADDR, P97_TOP, OWNER, ENDPOINT, PRODUCT, BOARD)
IMPLICIT = ("hw/rtl/VX_platform.vh", "hw/rtl/VX_scope.vh")
ASSERTIONS = ("-DSIMULATION", "-DASSERTIONS", "--assert")
MODES = {
    "mounted": (),
    "upper_read_error": ("--upper-read-error",),
    "second_write_failure": ("--second-write-failure",),
    "wrong_first": ("--wrong-first",),
}
PLAN = (
    "git-root-before", "git-head-before", "git-status-before", "git-index-before",
    "verilator-version", "derive-span", "derive-addr26", "manifest-addr26",
    "derive-owner", "manifest-owner", "lint", "translate", "strict-driver", "compile",
    *("simulate-" + mode.replace("_", "-") for mode in MODES),
    "git-root-after", "git-head-after", "git-status-after", "git-index-after",
)
HEX = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")
SAFE = re.compile(r"/[a-zA-Z0-9_./-]+")
CAP = 128 << 20

# Filled only from exact fresh direct mode, dependency and archive receipts.
DIRECT = {
    "scope": "fresh-modeled-paired-sector-storage",
    "parent": "1101d484bc6e6745f27be9809e0b2f86d0628bf8",
    "canonical_snapshot_source": "214a64b944e78d27105940db0d6b95fb596afc87",
    "canonical_snapshot_tree": "cb112b92c38a80efeef61d4c52f176ecff4f4987",
    "snapshot_relation": "Private direct paths compiled the same five original overlays; named checkout is bound separately.",
    "overlay_blobs": {
        "hw/rtl/ucie/bridge/VX_p2_paired_sector_guarded_rs_storage_top.sv": "10bc5ffa15b597f37fa4ff19782ae41c77c9497f",
        "hw/dv/noc_coherence/sim/tb_p2_paired_sector_guarded_rs_storage_top.sv": "f04f8b5e3c85c4cb5fd8571eed15324a026d3be7",
        "hw/rtl/coherence/l2_slc/VX_l2_paired_sector_backing_endpoint.sv": "5014783dff257ff876cdbdb6f6d653701920c012",
        "hw/scripts/derive_hbm3e_p2_paired_sector_response_owner.py": "bd4617446e4decef90724bf3ebbea8d617025bab",
        "hw/dv/noc_coherence/sim/tb_p2_paired_sector_guarded_rs_storage_top.cpp": "729d6e376f5a06811273a2d5534a7166cec3b34b"
    },
    "explicit_hdl": 27,
    "ordered_hdl_sha256": "ef82e6c7c85e0277c181b016987538306e699f8c4c6a060268c5a9654fd80d21",
    "actual_opened": 32,
    "actual_opened_ledger_sha256": "f9c3242d9365dedb7697ebbfc951e733a3f1f9580f9f5f889cf09f919ff9c652",
    "compiler_graph_sha256": "46229b450a9669160fb7066002242bfd87568a264a892be46e64e3d12497b269",
    "compiler_role_counts": {
        "tb_p2_paired_sector_guarded_rs_storage_top": 9,
        "p2_golden_ref": 2,
        "Vtb_p2_paired_sector_guarded_rs_storage_top__ALL": 20,
        "verilated": 12,
        "verilated_threads": 7
    },
    "model_artifact_count": 31,
    "model_inventory_sha256": "01b53e4768be9098f8dec807cad55111ec6d3e0fae8c9c5a5420c5fdb6f7da5c",
    "header_sha256": "2b5e5bc0829a7cc13153c4410743a9c816e595c56bbabc78785859fd43be1338",
    "binary_sha256": "5c1bb9bb734734dd4be367efedfa33115f6ae7f09ceafd9902fca6f3e6501a47",
    "verfiles_sha256": "5d53edd4522dc4a2e7b3e6258fa159a1348cac7782f8ea80e38d54e6b0ba2282",
    "direct_archive_sha256": "1f38b19964e61ae012567f34816df1e34e3ccc75ed6a384437c80517108d2187",
    "direct_archive_member_count": 42,
    "direct_archive_ledger_sha256": "5ad3fe72d819515b951a2c791ff1872ad54dedb1596bd017e66bdbdda3c811b1",
    "direct_exit_ledger_sha256": "f80a2268172c62097bb76c5bf8e3c5a5b61325b20c17535a4062d1b602e1c88f",
    "min_available_file_system_bytes": 11242123264,
    "max_sampled_logical_file_bytes": 32465074,
    "modes": {
        "mounted": {
            "argv": [],
            "exit_code": 0,
            "stdout_sha256": "fb51e1cbbcebe9aea1c66002c0d01f79e8831f4aef1165f4281d4724c00a52cf",
            "counts": {
                "checks": 9841,
                "cycles": 557,
                "formats": 1,
                "commands": 16,
                "results": 16,
                "result_holds": 32,
                "fills": 5,
                "hits": 5,
                "local_rejects": 5,
                "leaf_commands": 16,
                "leaf_results": 16,
                "bank_reads": 6,
                "bank_writes": 6,
                "bank_acks": 12,
                "owner": 6,
                "backing": 6,
                "foreground": 6,
                "phy_reads": 5,
                "phy_writes": 1,
                "phy_paid": 6,
                "fg_paid": 6,
                "backing_paid": 6,
                "read_typed": 5,
                "write_typed": 1,
                "phy_read_error": 0,
                "phy_write_error": 0,
                "read_error": 0,
                "write_error": 0,
                "wb_lower": 0,
                "wb_upper": 1,
                "read_hold": 0,
                "write_hold": 8,
                "peer_during_read": 0,
                "refresh_mask": 15
            }
        },
        "upper_read_error": {
            "argv": [
                "--upper-read-error"
            ],
            "exit_code": 0,
            "stdout_sha256": "830c1faed8797c1408458330e7e21ca2d6ed68dc7b884246b271b5cc8a650415",
            "counts": {
                "checks": 4043,
                "cycles": 221,
                "formats": 1,
                "commands": 3,
                "results": 3,
                "result_holds": 16,
                "fills": 2,
                "hits": 0,
                "local_rejects": 0,
                "leaf_commands": 5,
                "leaf_results": 5,
                "bank_reads": 0,
                "bank_writes": 2,
                "bank_acks": 2,
                "owner": 3,
                "backing": 3,
                "foreground": 3,
                "phy_reads": 3,
                "phy_writes": 0,
                "phy_paid": 3,
                "fg_paid": 3,
                "backing_paid": 3,
                "read_typed": 3,
                "write_typed": 0,
                "phy_read_error": 1,
                "phy_write_error": 0,
                "read_error": 1,
                "write_error": 0,
                "wb_lower": 0,
                "wb_upper": 0,
                "read_hold": 8,
                "write_hold": 0,
                "peer_during_read": 1,
                "refresh_mask": 15
            }
        },
        "second_write_failure": {
            "argv": [
                "--second-write-failure"
            ],
            "exit_code": 0,
            "stdout_sha256": "fdb8803664625ce8310a8a4f49a14fb7fb20bac08d660f4a3ad69a6c012347cd",
            "counts": {
                "checks": 6929,
                "cycles": 397,
                "formats": 1,
                "commands": 5,
                "results": 5,
                "result_holds": 16,
                "fills": 2,
                "hits": 0,
                "local_rejects": 0,
                "leaf_commands": 8,
                "leaf_results": 8,
                "bank_reads": 2,
                "bank_writes": 4,
                "bank_acks": 6,
                "owner": 5,
                "backing": 5,
                "foreground": 5,
                "phy_reads": 3,
                "phy_writes": 2,
                "phy_paid": 5,
                "fg_paid": 5,
                "backing_paid": 5,
                "read_typed": 3,
                "write_typed": 2,
                "phy_read_error": 0,
                "phy_write_error": 1,
                "read_error": 0,
                "write_error": 1,
                "wb_lower": 1,
                "wb_upper": 1,
                "read_hold": 0,
                "write_hold": 8,
                "peer_during_read": 0,
                "refresh_mask": 15
            }
        },
        "wrong_first": {
            "argv": [
                "--wrong-first"
            ],
            "exit_code": 0,
            "stdout_sha256": "db2055c54a9be0383be238a623a3b5df2a0cd3c50aa5fa8bbb0c402474fc70a2",
            "counts": {
                "checks": 953,
                "cycles": 64,
                "formats": 1,
                "commands": 0,
                "results": 0,
                "result_holds": 0,
                "fills": 0,
                "hits": 0,
                "local_rejects": 0,
                "leaf_commands": 0,
                "leaf_results": 0,
                "bank_reads": 0,
                "bank_writes": 0,
                "bank_acks": 0,
                "owner": 0,
                "backing": 0,
                "foreground": 0,
                "phy_reads": 0,
                "phy_writes": 0,
                "phy_paid": 0,
                "fg_paid": 0,
                "backing_paid": 0,
                "read_typed": 0,
                "write_typed": 0,
                "phy_read_error": 0,
                "phy_write_error": 0,
                "read_error": 0,
                "write_error": 0,
                "wb_lower": 0,
                "wb_upper": 0,
                "read_hold": 0,
                "write_hold": 0,
                "peer_during_read": 0,
                "refresh_mask": 15
            }
        }
    },
    "native_checks": 21766
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def workflow():
    path = ROOT / WORKFLOW
    raw = path.read_bytes()
    require(path.resolve(strict=True) == path and hashlib.sha256(raw).hexdigest() == PINS[WORKFLOW],
            "published P113 process helper changed")
    scope = ModuleType("_isolated_p113_process_helper_for_p117")
    scope.__file__ = str(path)
    exec(compile(raw, str(path), "exec", dont_inherit=True), vars(scope))
    require(scope.ROOT == ROOT and scope.RUNNER == path and scope.VERILATOR_POLICY == TOOLS,
            "wrong rooted process/tool helper")
    span = scope.policy(scope.VERILATOR_POLICY)
    require(scope.PINS[TOOLS] == PINS[TOOLS]
            and (span.FLOOR, span.START, span.ABORT, span.CAP) ==
                (10 << 30, (10 << 30) + (256 << 20), (10 << 30) + (128 << 20), CAP),
            "changed frozen tool or storage policy")
    scope.PLAN = PLAN
    return scope, span


def source_roles(scope, direct):
    paths = {role: scope.regular(ROOT / role) for role in (*PINS, RUNNER.relative_to(ROOT).as_posix())}
    pins = scope.stamp(paths)
    require(all(pins[role] == sha for role, sha in PINS.items())
            and all(SAFE.fullmatch(str(path)) for path in paths.values())
            and {role: scope.blob(paths[role]) for role in OVERLAYS} == direct["overlay_blobs"],
            "wrong tracked P117 source bytes or noncanonical source dialect")
    return paths, pins


def tool_roles(gate, scope, span, args):
    (verilator, make, cxx, git, python), paths, pins = span.configure_tools(args)
    vroot = verilator.parent.parent
    extra = {role: scope.regular(vroot / role.removeprefix("verilator/")) for role in scope.RUNTIME}
    # The measured native recipe executes g++, not a mutable PATH alias.
    # Verify it resolves to the already checked inherited compiler bytes.
    gxx = Path("/usr/bin/g++")
    require(gxx.resolve(strict=True) == cxx.resolve(strict=True)
            and not gxx.resolve(strict=True).is_relative_to(ROOT) and scope.sha(gxx) == pins["cxx"],
            "g++ tool diverged from the pinned host compiler")
    require(span.fingerprints(extra) == scope.RUNTIME and not (extra.keys() & paths.keys()),
            "changed measured Verilator native support files")
    paths.update(extra, gxx=gxx)
    pins.update(scope.RUNTIME, gxx=pins["cxx"])
    # Do not inherit arbitrary Verilator roots; use the measured launcher layout.
    gate.env["VERILATOR_ROOT"] = str(vroot / "share/verilator")
    return (verilator, make, gxx, git, python), paths, pins


def projected_roles(gate, scope, out, python, paths):
    folder = out / "derived"
    folder.mkdir()
    text = gate.step("derive-span", (python, "-B", paths[SPAN_PROJECT], "--source", paths[SPAN_SOURCE],
                     "--rs-patrol", paths[RS_PATROL], "--rs-codeword", paths[RS_CODEWORD],
                     "--scrub-patrol", paths[SCRUB_PATROL], "--out-dir", folder / "span"), timeout=35)
    manifest = scope.regular(out / SPAN_MANIFEST).read_bytes()
    require(text.encode() == manifest, "the actual span derivation disagreed with its file receipt")
    for role, projector, source, label in ((ADDR, ADDR_PROJECT, ORIG_ADDR26, "addr26"),
                                            (OWNER, OWNER_PROJECT, ORIG_OWNER, "owner")):
        command = (python, "-B", paths[projector], "--source", paths[source])
        manifest_role = ADDR_MANIFEST if label == "addr26" else OWNER_MANIFEST
        for name, argv, output in (("derive-" + label, command, role),
                                  ("manifest-" + label, (*command, "--manifest"), manifest_role)):
            raw = gate.step(name, argv, timeout=25).encode()
            require(scope.digest(raw) == GENERATED[output], f"changed actual generated {output}")
            scope.write(out / output, raw)
    generated = {role: scope.regular(out / role) for role in GENERATED}
    require({path.relative_to(out).as_posix() for path in folder.rglob("*") if path.is_file()} == set(GENERATED)
            and scope.stamp(generated) == GENERATED, "unbound generated HDL or manifests")
    return generated


def make_commands(paths, mdir="obj", lintdir="lint.obj"):
    common = ("--language", "1800-2012", *ASSERTIONS, "-Wall", "--top-module", TOP, "-I" + str(ROOT / "hw/rtl"))
    hdl = tuple(paths[role] for role in HDL)
    flags = "-std=c++17 -I" + str(ROOT / DV) + " -I" + str(ROOT / HBM_DV) + " -g0"
    return (("--lint-only", *common, "--Mdir", lintdir, *hdl),
            ("--cc", "--exe", "--output-split", "0", *common, "--Mdir", mdir,
             "-CFLAGS", flags, *hdl, paths[DRIVER], paths[GOLD]))


def frontend_opens(scope, span, raw, command, paths, tools, pins, expected):
    rows = raw.splitlines()
    require([row for row in rows if row.startswith("C ")] == ['C "' + " ".join(map(str, command)) + '"'],
            "actual Verilator options or ordered inputs changed")
    known = {str(paths[role]): (role, pins[role]) for role in (*HDL, *IMPLICIT)}
    for name, digest in span.VERILATOR_OPENED.items():
        role = "verilator/" + name
        known[str(tools[role])] = (role, digest)
    found = {}
    for line in rows:
        if not re.match(r"^S\b", line):
            continue
        cols = shlex.split(line)
        require(len(cols) == 9 and cols[0] == "S" and all(x.isdecimal() for x in cols[1:7])
                and cols[-1] in known, "unknown or malformed actual frontend open")
        role, digest = known[cols[-1]]
        path = scope.regular(Path(cols[-1]))
        require(role not in found and path.stat().st_size == int(cols[1]) and scope.sha(path) == digest,
                "duplicate or changed actual frontend input")
        found[role] = path
    require(len(found) == len(known) == len(HDL) + len(IMPLICIT) + len(span.VERILATOR_OPENED)
            and span.manifest_sha(scope.stamp(found)) == expected, "changed actual frontend open closure")
    return found


def compiler_graph(scope, obj, tracked, tools):
    stems = (TOP, Path(GOLD).stem, MODEL + "__ALL", "verilated", "verilated_threads")
    require({path.stem for path in obj.glob("*.o")} == set(stems)
            and {path.stem for path in obj.glob("*.d")} == {*stems, MODEL + "__ver"},
            "changed actual native object or dependency inventory")
    lookup = {str(tracked[k]): (k, tracked[k]) for k in (DRIVER, GOLD, GOLD_H, RS_ORACLE)}
    lookup.update({str(path): (role, path) for role, path in tools.items()
                   if role.startswith("verilator/") and path.suffix in (".h", ".cpp")})
    lookup.update({path.name: ("obj/" + path.name, path) for path in obj.iterdir() if path.suffix in (".h", ".cpp")})
    first = {TOP: DRIVER, Path(GOLD).stem: GOLD, MODEL + "__ALL": "obj/" + MODEL + "__ALL.cpp"}
    graph, used = {}, {}
    for stem in stems:
        dep = scope.regular(obj / (stem + ".d"))
        parts = shlex.split(dep.read_text().replace("\\\n", " "))
        require(parts[:1] == [stem + ".o:"] and len(parts) >= 3 and len(parts[1:]) == len(set(parts[1:]))
                and all(word in lookup for word in parts[1:]), f"unbound compiler prereq: {stem}")
        row = [lookup[word][0] for word in parts[1:]]
        require(row[0] == first.get(stem, f"verilator/share/verilator/include/{stem}.cpp")
                and (GOLD_H in row) == (stem in (TOP, Path(GOLD).stem))
                and (RS_ORACLE in row) == (stem == TOP), f"wrong driver or oracle lineage: {stem}")
        graph[stem] = row
        used.update({role: scope.regular(path) for role, path in (lookup[word] for word in parts[1:])})
        used["obj/" + dep.name] = dep
        used["obj/" + stem + ".o"] = scope.regular(obj / (stem + ".o"))
    raw = (json.dumps(graph, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    return graph, scope.digest(raw), used


def native_result(scope, mode, raw, direct):
    prefix = "PASS p2_paired_sector_guarded_rs_storage_" + mode + " "
    require(raw.startswith(prefix) and raw.endswith("\n"), f"{mode}: bad native result format")
    tokens = raw[len(prefix):-1].split(" ")
    require(all(re.fullmatch(r"[a-z0-9_]+=(?:0|[1-9][0-9]*)", word) for word in tokens),
            f"{mode}: malformed measured counter")
    row = {key: int(val) for key, val in (tok.split("=", 1) for tok in tokens)}
    expected = direct["modes"][mode]
    require(len(tokens) == len(row) and row == expected["counts"]
            and scope.digest(raw.encode()) == expected["stdout_sha256"], f"{mode}: changed exact native result")
    require(row["formats"] == 1 and row["commands"] == row["results"]
            and row["leaf_commands"] == row["leaf_results"]
            and row["bank_reads"] + row["bank_writes"] == row["bank_acks"]
            and row["phy_reads"] + row["phy_writes"] == row["phy_paid"] == row["owner"] == row["backing"]
                == row["foreground"] == row["backing_paid"] == row["fg_paid"]
            and row["phy_reads"] == row["read_typed"] and row["phy_writes"] == row["write_typed"]
            and row["wb_lower"] + row["wb_upper"] == row["write_typed"]
            and row["phy_read_error"] == row["read_error"] == int(mode == "upper_read_error")
            and row["phy_write_error"] == row["write_error"] == int(mode == "second_write_failure"),
            f"{mode}: transfers, SRAM and responses do not reconcile")
    if mode == "wrong_first":
        require(not (row["commands"] or row["leaf_commands"] or row["fills"] or row["hits"]
                     or row["bank_acks"] or row["phy_paid"]) and row["refresh_mask"] == 15,
                "wrong-first: invalid mount accepted storage traffic or lost peer refresh")
    return row


def retained_objects(scope, obj):
    members = list(obj.iterdir())
    require(all(path.is_file() and not path.is_symlink() for path in members), "unexpected native object entry")
    return {"obj/" + p.name: scope.regular(p) for p in members}


def archive_outputs(scope, gate, out, files):
    archive = out / "native-objects.tar.gz"
    before = scope.stamp(files)
    with tarfile.open(archive, "x:gz", compresslevel=1) as stream:
        for role, path in sorted(files.items()):
            stream.add(path, arcname=role, recursive=False)
            gate.sample()
    observed = {}
    with tarfile.open(archive, "r:gz") as stream:
        for item in stream:
            require(item.isfile() and item.name in files and item.name not in observed, "wrong retained member")
            with stream.extractfile(item) as raw:
                observed[item.name] = hashlib.file_digest(raw, "sha256").hexdigest()
    require(observed == before and scope.stamp(files) == before, "retained archive bytes changed")
    return archive, before


def compile_actions(raw, cxx, expected_objects):
    compiled, linked = [], []
    for line in raw.splitlines():
        if not line.startswith(str(cxx) + " "):
            continue
        argv = shlex.split(line)
        require(argv.count("-o") == 1 and argv.index("-o") + 1 < len(argv), "compiler action lacks exact output")
        path = argv[argv.index("-o") + 1]
        if "-c" in argv:
            require("-MMD" in argv and "-std=c++17" in argv, "native compile did not record C++17 prerequisites")
            compiled.append(path)
        else:
            require(path == MODEL and MODEL + "__ALL.a" in argv
                    and all(name + ".o" in argv for name in expected_objects if name != MODEL + "__ALL"),
                    "link did not consume the independently compiled driver, oracle and model")
            linked.append(path)
    require(len(compiled) == 5 and set(compiled) == {name + ".o" for name in expected_objects}
            and linked == [MODEL], "unexpected real compiler/link action count")
    return compiled


def verify(args, out, report, direct, scope, span):
    gate = scope.Run(out, span, None, report)
    paths, pins = source_roles(scope, direct)
    (verilator, make, gxx, git, python), tools, tool_pins = tool_roles(gate, scope, span, args)
    head = scope.checkout(gate, git, paths, "before")
    report.update(source_sha256=pins, tool_sha256=tool_pins, ordered_hdl=list(HDL),
                  named_source={"checkout": head, "scope": "fresh configured committed inputs, not direct paths"})
    require(gate.step("verilator-version", (verilator, "--version"), timeout=10) == span.VERILATOR_VERSION + "\n",
            "wrong actual Verilator release")
    generated = projected_roles(gate, scope, out, python, paths)
    all_paths, all_pins = {**paths, **generated}, {**pins, **GENERATED}
    require(scope.digest("".join(f"{role}\t{all_pins[role]}\n" for role in HDL).encode()) ==
            direct["ordered_hdl_sha256"] and len(HDL) == 27, "explicit HDL order or content changed")
    lint, translate = make_commands(all_paths)
    gate.step("lint", (verilator, *lint), timeout=50)
    gate.step("translate", (verilator, *translate), timeout=80)
    obj = out / "obj"
    model = {role: scope.regular(obj / role.removeprefix("obj/")) for role in (
        f"obj/{MODEL}.h", f"obj/{MODEL}.mk", f"obj/{MODEL}_classes.mk",
        f"obj/{MODEL}__verFiles.dat", f"obj/{MODEL}__ver.d",
    )}
    model_pins = scope.stamp(model)
    require(model_pins[f"obj/{MODEL}.h"] == direct["header_sha256"]
            and re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$",
                           model[f"obj/{MODEL}_classes.mk"].read_bytes()) == [b"0"],
            "wrong generated ABI or native build profile")
    manifest = model[f"obj/{MODEL}__verFiles.dat"].read_text()
    opened = lambda raw: frontend_opens(scope, span, raw, translate, all_paths, tools, all_pins,
                                        direct["actual_opened_ledger_sha256"])
    actual = opened(manifest)
    actual_pins = scope.stamp(actual)
    exemplar = next(row for row in manifest.splitlines(keepends=True) if row.startswith("S "))
    report.update(assertions=list(ASSERTIONS), warning_count=0, actual_opened_sources=actual_pins,
                  verilator_version=span.VERILATOR_VERSION, derived_sha256=GENERATED,
                  generated_model_sha256=model_pins,
                  rejected_open_controls=scope.rejected(opened, {
                      "no_assertions": manifest.replace(" --assert ", " ", 1),
                      "duplicate_open": manifest + exemplar,
                      "missing_open": manifest.replace(exemplar, "", 1),
                  }))
    incl = verilator.parent.parent / "share/verilator/include"
    syntax = (gxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-pedantic", "-I" + str(obj),
              "-isystem", incl, "-I" + str(ROOT / DV), "-I" + str(ROOT / HBM_DV),
              "-fsyntax-only", paths[DRIVER], paths[GOLD])
    require(gate.step("strict-driver", syntax, timeout=30) == "", "strict driver/oracle syntax check was not silent")
    compiler = gate.step("compile", (make, "-j1", "-f", MODEL + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                                     "CXX=" + str(gxx), "LINK=" + str(gxx)), cwd=obj, timeout=200)
    model_objects = retained_objects(scope, obj)
    require(scope.stamp(model) == model_pins
            and not any(path.suffix in (".gch", ".pch") for path in model_objects.values())
            and len(model_objects) == direct["model_artifact_count"]
            and scope.digest(("\n".join(sorted(model_objects)) + "\n").encode()) == direct["model_inventory_sha256"],
            "wrong generated model artifacts or a precompiled header was used")
    graph, graph_sha, used = compiler_graph(scope, obj, paths, tools)
    compiled = compile_actions(compiler, gxx, graph)
    require(graph_sha == direct["compiler_graph_sha256"]
            and {name: len(row) for name, row in graph.items()} == direct["compiler_role_counts"],
            "actual compiler prerequisites differ from the measured reference")
    binary = scope.regular(obj / MODEL)
    with binary.open("rb") as stream:
        require(stream.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "actual model is not a native ELF")
    binary_sha = scope.sha(binary)
    watched = {**model_objects, **generated, **used}
    watch_pins = scope.stamp(watched)
    report.update(binary_sha256=binary_sha, compiler_prerequisite_ledger_sha256=graph_sha,
                  compiler_prerequisite_roles=graph, compiler_object_count=len(compiled), native_link_count=1)
    for mode, argv in MODES.items():
        require(scope.sha(binary) == binary_sha, "native binary changed before a mode")
        label = "simulate-" + mode.replace("_", "-")
        raw = gate.step(label, (binary, *argv), timeout=30)
        counters = native_result(scope, mode, raw, direct)
        report["modes"][mode] = {
            "argv": list(argv), "checks": counters["checks"], "counts": counters, "binary_sha256": binary_sha,
            "stdout_sha256": gate.steps[label]["log_sha256"],
            "rejected_output_controls": scope.rejected(lambda data: native_result(scope, mode, data, direct), {
                "extra_record": raw + raw,
                "changed_checks": raw.replace(f" checks={counters['checks']}", f" checks={counters['checks'] + 1}", 1),
            }),
        }
    total = sum(row["checks"] for row in report["modes"].values())
    require(tuple(report["modes"]) == tuple(MODES) and total == direct["native_checks"]
            and scope.checkout(gate, git, paths, "after") == head and tuple(gate.steps) == PLAN,
            "incomplete observed native steps or changed committed checkout")
    archive, archive_pins = archive_outputs(scope, gate, out, {**model_objects, **generated})
    require(scope.stamp(paths) == pins and span.fingerprints(tools) == tool_pins
            and scope.stamp(watched) == watch_pins and scope.stamp(actual) == actual_pins
            and all(scope.sha(out / row["log"]) == row["log_sha256"] for row in gate.steps.values()),
            "source, tool, model or process receipt changed")
    report.update(assertions_enabled=True, native_checks=total, native_archive=archive.name,
                  native_archive_sha256=scope.sha(archive), archive_members=archive_pins)
    gate.sample()


def sealed():
    require(isinstance(DIRECT, dict), "P117 measured fresh native reference is not sealed")
    hashes = ("ordered_hdl_sha256", "actual_opened_ledger_sha256", "compiler_graph_sha256",
              "model_inventory_sha256", "header_sha256", "binary_sha256", "verfiles_sha256",
              "direct_archive_sha256", "direct_archive_ledger_sha256", "direct_exit_ledger_sha256")
    require(DIRECT.get("parent") == PARENT and DIRECT.get("explicit_hdl") == 27
            and DIRECT.get("actual_opened") == 32 and DIRECT.get("scope") == "fresh-modeled-paired-sector-storage"
            and all(HEX.fullmatch(DIRECT.get(k, "")) for k in hashes)
            and all(OID.fullmatch(DIRECT.get(k, "")) for k in ("canonical_snapshot_source", "canonical_snapshot_tree"))
            and set(DIRECT.get("overlay_blobs", {})) == set(OVERLAYS)
            and all(OID.fullmatch(x) for x in DIRECT["overlay_blobs"].values())
            and DIRECT["min_available_file_system_bytes"] >= (10 << 30) + (128 << 20)
            and 0 < DIRECT["max_sampled_logical_file_bytes"] < CAP
            and 0 < DIRECT["model_artifact_count"] <= DIRECT["direct_archive_member_count"]
            and tuple(DIRECT.get("modes", {})) == tuple(MODES)
            and all(row["exit_code"] == 0 and row["argv"] == list(MODES[mode])
                    and row["counts"]["checks"] > 0 and HEX.fullmatch(row["stdout_sha256"])
                    for mode, row in DIRECT["modes"].items())
            and DIRECT["native_checks"] == sum(row["counts"]["checks"] for row in DIRECT["modes"].values()),
            "unsealed or inconsistent measured P117 direct reference")
    return DIRECT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    out = None
    report = {
        "schema_version": 1, "outcome": "fail", "steps": {}, "modes": {}, "storage": {},
        "scope": "Opt-in paired-sector storage, actual stock bank and modeled guarded RS1. Not stock coherent SoC.",
        "bound_process_workflow_sha256": PINS[WORKFLOW], "bound_tool_workflow_sha256": PINS[TOOLS],
    }
    try:
        direct = sealed()
        scope, span = workflow()
        target = args.out_dir.resolve()
        require(target == args.out_dir.absolute() and SAFE.fullmatch(str(target))
                and not target.is_relative_to(ROOT), "canonical out-of-tree output required")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "empty fresh output required")
        out = target
        report["bound_direct"] = direct
        report["storage"].update(free_floor_bytes=span.FLOOR, required_initial_free_bytes=span.START,
                                 sampled_abort_bytes=span.ABORT, artifact_cap_bytes=span.CAP,
                                 sample_interval_seconds=span.POLL_SECONDS)
        verify(args, out, report, direct, scope, span)
        report["outcome"] = "pass"
        manifest = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
        files = {path.name: scope.regular(path) for path in out.iterdir() if path.is_file()}
        before = scope.stamp(files)
        ledger = {**before, "summary.json": scope.digest(manifest)}
        scope.write(out / "verification.sha256", "".join(f"{v}  {k}\n" for k, v in sorted(ledger.items())).encode())
        require(scope.stamp(files) == before, "retained verification ledger inputs changed")
        scope.write(out / "summary.json", manifest)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError,
            subprocess.SubprocessError, tarfile.TarError) as error:
        report.update(outcome="fail", error=str(error))
        if out is not None:
            try:
                with (out / "summary.failed.json").open("x", encoding="utf-8") as stream:
                    stream.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
            except OSError as write_error:
                print(f"P117 failure receipt: {write_error}", file=sys.stderr)
        print(f"P117 paired-sector storage: {error}", file=sys.stderr)
        return 1
    print("P117 paired-sector storage PASS: four fresh exact mounted modes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
