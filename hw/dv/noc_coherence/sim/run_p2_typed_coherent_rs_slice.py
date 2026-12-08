#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Qualify the optional local typed coherent slices with a fresh modeled build.

This runs the actual projected stock order/dir/SF/tracker and the real mounted
typed lane/P117/P97 storage. It is not an upper-sector coherence, stock SoC,
physical HBM or default-route test. The direct reference pins exact inputs
and evidence; a configured invocation always builds and runs a fresh model.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tarfile
from types import ModuleType
import subprocess


RUNNER = Path(__file__).resolve()
ROOT = RUNNER.parents[4]
DV = "hw/dv/noc_coherence/sim"
HBM_DV = "hw/dv/hbm_de"
ANCESTOR = f"{DV}/run_p2_paired_sector_guarded_rs_storage.py"
TOP = "tb_p2_typed_coherent_rs_slice_top"
MODEL = "V" + TOP
BOARD = f"{DV}/{TOP}.sv"
DRIVER = f"{DV}/{TOP}.cpp"
GOLD = f"{DV}/p2_golden_ref.cpp"
LANE = "hw/rtl/coherence/l2_slc/VX_l2_coherent_typed_storage_lane.sv"
BACKEND = "hw/rtl/ucie/bridge/VX_p2_typed_rs_storage_backend_top.sv"
PRODUCT = "hw/rtl/ucie/bridge/VX_p2_typed_coherent_rs_slice_top.sv"
PROJECTOR = "hw/scripts/derive_l2_paired_sector_typed_slice.py"
OLD_FSM = "hw/rtl/coherence/dir/VX_l2_moesi_fsm.sv"
OLD_SLICE = "hw/rtl/coherence/dir/VX_l2_coh_slice_top.sv"
PARENT = "6ea586ec617df3172e4a52a6b09bc677853e6a0d"
OVERLAYS = (LANE, BACKEND, PRODUCT, PROJECTOR, BOARD, DRIVER)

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
    "hw/rtl/coherence/l2_slc/VX_l2_paired_sector_backing_endpoint.sv": "bc12ce88a1389768af02efe43bb2159d14c2de77c46556f82b73a488f2052ffc",
    "hw/rtl/coherence/l2_slc/VX_l2_coherent_typed_storage_lane.sv": "d4614f5fcddcb2493129e8bbdbcf2f8937124a8f9ec375d488fa4e276ce26690",
    "hw/rtl/ucie/bridge/VX_p2_typed_rs_storage_backend_top.sv": "b5e588a50f060c930425588f615c914f57fb919614e872da393466ccaed8d289",
    "hw/rtl/coherence/dir/VX_l2_dir_sram.sv": "279a61e10f1c888074c6ac5f1c27aa047d1a098c1723de4e4674dc2ac7aad742",
    "hw/rtl/coherence/dir/VX_l2_snoop_filter.sv": "ec4b21635770eb8cf507a6b7759d1454639e5f7c005b8588ecb28e2d67681a5b",
    "hw/rtl/coherence/dir/VX_l2_coh_order_q.sv": "33563717710ede34e3e1fed043246d91e97e812c86ce2601dbb1f1324cb0d3b8",
    "hw/rtl/coherence/dir/VX_l2_sharer_tracker.sv": "94c8587f1ef6297e98c1af873d626c5ba8cf92711bec610d8bb51dcc11e43ec1",
    "hw/rtl/coherence/dir/VX_l2_dir_perf_mon.sv": "2c8ce1859f1916d3390b1baf83f3edb9f29ca67a8d8a5da04f70be1639243021",
    "hw/rtl/ucie/bridge/VX_p2_typed_coherent_rs_slice_top.sv": "9f438bc9caa0491af1248deff781aecc99d3e19a2e1e9e96cc0c4144a5e5573a",
    "hw/dv/noc_coherence/sim/tb_p2_typed_coherent_rs_slice_top.sv": "052c4334a00c1cd73546b99b4861be1e49b8ca73f8d070b552643cc1466f6d6b",
    "hw/rtl/VX_platform.vh": "0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e",
    "hw/rtl/VX_scope.vh": "14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008",
    "hw/rtl/coherence/dir/VX_l2_ack_collector.sv": "e143e5342c006a7c1928d0aef92be7fcb893e565c45d190f42827da537649328",
    "hw/rtl/coherence/dir/VX_l2_race_resolver.sv": "2ee9ea2b508f5de7e22e25acd7a9680d3b50a61549058448cbd532175667369c",
    "hw/rtl/coherence/dir/VX_l2_snp_gen.sv": "429ffdf524e9c94a099ae84cdeefa4a7276b2f4df6628c6ace05401a863d3f66",
    "hw/rtl/libs/VX_dp_ram.sv": "2708a65f9788390a1d6d52f14f5c80e5c12e24d6c2da0d5024df810b136e7c31",
    "hw/rtl/libs/VX_popcount.sv": "4f9de6af2cfc56820889a5562a9060a5c9373c5b61eddcff375fdf392da8bc1c",
    "hw/rtl/hbm3e/VX_hbm3e_banked_guarded_secded_span_service.sv": "362191d2a97d78c58ceb44d479bac8ca6a2f93e7d20aa48b7691173f9cfa2566",
    "hw/rtl/hbm3e/VX_hbm3e_rs_slice_backing_port.sv": "d80d67a91c51ea6b37a0cabafac4c11206fd0069c60da753991ad530af3a99c8",
    "hw/rtl/hbm3e/VX_hbm3e_p2_response_owner.sv": "26bafa5331514eb590594d5da18601410c7237d191a9f5ca5f5808d017938f25",
    "hw/rtl/coherence/dir/VX_l2_moesi_fsm.sv": "ac64cce1eca02fa5d4d05a111b14654185fde8facd24f5b330a7e0c229a2925d",
    "hw/rtl/coherence/dir/VX_l2_coh_slice_top.sv": "99b2f44281de486903c0e8a2fa83d89e2ab5b47d686a7f4d53a1a90115370892",
    "hw/scripts/derive_hbm3e_banked_guarded_rs_span.py": "a2a7a564eda007a968ac600b0338074466d3f417a21120c9addb3245d38348e3",
    "hw/scripts/derive_hbm3e_rs_slice_backing_port_addr26.py": "90e8eb35a7aba4cdb6b3ca2fbed24e795d35eee3eb22169b5e2ac4419f5b1ad1",
    "hw/scripts/derive_hbm3e_p2_paired_sector_response_owner.py": "fe61b57a0f4286c5dc79176d0012c694b70c90da99b2314b4baf3c06ff8dad20",
    "hw/scripts/derive_l2_paired_sector_typed_slice.py": "492eaaed4d23c942e409c2b097f67dec0f6b77edd7852adb754bd2abbf75d64b",
    "hw/dv/hbm_de/run_hbm3e_p2_response_owner.py": "51843e56694686e736ba24c9e8d2f161ff880d67664a9a23eda34ffee8903e34",
    "hw/dv/hbm_de/run_hbm3e_banked_guarded_rs_span_service.py": "7fba9731d3b351133c268258972c62a8f7ba99fe45d0121ce1370135a9bb3660",
    "hw/dv/noc_coherence/sim/run_p2_paired_sector_guarded_rs_storage.py": "c31a4f28a048a930c11cf8fa1e5486b41ba59dffa19baaee7eee820f6744fa68",
    "hw/dv/hbm_de/p102_rs_codeword_ref.hpp": "f2bb9211af02e650515dfd3aba5ae386207161168029f253c98270d37e7fbe51",
    "hw/dv/noc_coherence/sim/p2_golden_ref.h": "bdaad94d8386a7795659882f9b933439ac5a4e8bc598961027849bca5e28de22",
    "hw/dv/noc_coherence/sim/p2_golden_ref.cpp": "8f9681ca24c22953e34689c75e6271665cea4cf390e7653ad58fd5558d546852",
}
HDL = (
    "hw/rtl/noc/VX_noc_pkg.sv",
    "hw/rtl/coherence/VX_l2_moesi_pkg.sv",
    "hw/rtl/ucie/VX_ucie_pkg.sv",
    "hw/rtl/ucie/VX_p2_coh_bridge_pkg.sv",
    "hw/rtl/libs/VX_sp_ram.sv",
    "hw/rtl/coherence/l2_slc/VX_l2_data_bank.sv",
    "hw/rtl/coherence/l2_slc/VX_l2_ecc_enc.sv",
    "hw/rtl/coherence/l2_slc/VX_l2_ecc_dec.sv",
    "hw/rtl/coherence/l2_slc/VX_l2_sector_residency.sv",
    "hw/rtl/hbm3e/VX_hbm3e_scheduler.sv",
    "hw/rtl/hbm3e/VX_hbm3e_secded.sv",
    "hw/rtl/hbm3e/VX_hbm3e_symbol_ecc.sv",
    "hw/rtl/hbm3e/VX_hbm3e_codeword_port.sv",
    "hw/rtl/hbm3e/VX_hbm3e_codeword_channel.sv",
    "hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv",
    "hw/rtl/hbm3e/VX_hbm3e_channel_guard_router.sv",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_scrub_port.sv",
    "hw/rtl/hbm3e/VX_hbm3e_guarded_scrub_patrol.sv",
    "hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_codeword_top.sv",
    "hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_patrol_service.sv",
    "derived/span/VX_hbm3e_banked_guarded_rs_span_service.sv",
    "derived/VX_hbm3e_rs_slice_backing_port_addr26.sv",
    "hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_p2_backing_top.sv",
    "derived/VX_hbm3e_p2_paired_sector_response_owner.sv",
    "hw/rtl/coherence/l2_slc/VX_l2_paired_sector_backing_endpoint.sv",
    "hw/rtl/coherence/l2_slc/VX_l2_coherent_typed_storage_lane.sv",
    "hw/rtl/ucie/bridge/VX_p2_typed_rs_storage_backend_top.sv",
    "hw/rtl/coherence/dir/VX_l2_dir_sram.sv",
    "hw/rtl/coherence/dir/VX_l2_snoop_filter.sv",
    "hw/rtl/coherence/dir/VX_l2_coh_order_q.sv",
    "hw/rtl/coherence/dir/VX_l2_sharer_tracker.sv",
    "hw/rtl/coherence/dir/VX_l2_dir_perf_mon.sv",
    "derived/paired/VX_l2_moesi_paired_sector_typed_fsm.sv",
    "derived/paired/VX_l2_coh_paired_sector_typed_slice_top.sv",
    "hw/rtl/ucie/bridge/VX_p2_typed_coherent_rs_slice_top.sv",
    "hw/dv/noc_coherence/sim/tb_p2_typed_coherent_rs_slice_top.sv",
)
IMPLICIT = (
    "hw/rtl/VX_platform.vh",
    "hw/rtl/VX_scope.vh",
    "hw/rtl/coherence/dir/VX_l2_ack_collector.sv",
    "hw/rtl/coherence/dir/VX_l2_race_resolver.sv",
    "hw/rtl/coherence/dir/VX_l2_snp_gen.sv",
    "hw/rtl/libs/VX_dp_ram.sv",
    "hw/rtl/libs/VX_popcount.sv",
)
PAIR = {
    "derived/paired/VX_l2_moesi_paired_sector_typed_fsm.sv":
        "ab0a53f2dc8158042ac2e64ca3685ce49ab5ef82192c913da8b89df3017b1482",
    "derived/paired/VX_l2_coh_paired_sector_typed_slice_top.sv":
        "6d59ec987c971f9f2f8e940dbb5918aed569322f93b3268a51646c9c8d6ea093",
    "derived/paired/paired-sector-typed-slice.json":
        "237bb33f9d173a19670638deadb993a12d3d217bb5f1a8f3980aa6c08ec10cfd",
}
PAIR_RECEIPT = "derived/paired/paired-sector-typed-slice.json"
ASSERTIONS = ("-DSIMULATION", "-DASSERTIONS", "--assert")
ADVISORIES = (
    "11fbe6e5b6a2ebcd1fe0dc3be7a1f3f097acb8c672d1247596d626e52dcc01c5",
    "c619e5a99cc6390b1c7628e79dcf8bb7e7221a75671338036440ed058b9ccb78",
    "2026bb11944d5ee2dfaf7ac0c2ead4c270f62aaaaafd7895cb07fe9b3bce89c4",
)
MODES = {
    "mounted": (),
    "direct_write_failure": ("--direct-write-failure",),
    "fresh_read_failure": ("--fresh-read-failure",),
}
PLAN = (
    "git-root-before", "git-head-before", "git-status-before", "git-index-before",
    "verilator-version", "derive-span", "derive-addr26", "manifest-addr26",
    "derive-owner", "manifest-owner", "derive-paired-slice",
    "lint", "translate", "strict-driver", "compile",
    *("simulate-" + mode.replace("_", "-") for mode in MODES),
    "git-root-after", "git-head-after", "git-status-after", "git-index-after",
)
CAP = 144 << 20
HEX = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")
SAFE = re.compile(r"/[a-zA-Z0-9_./-]+")

# Only filled from fresh actual mounted native outputs and a byte-readback
# archive. The separate lane-unit outputs do not qualify this field.
DIRECT = {
    "scope": "fresh-modeled-typed-local-coherence",
    "parent": "6ea586ec617df3172e4a52a6b09bc677853e6a0d",
    "canonical_snapshot_source": "b56e877a9d34b00676c6092eb3326aad43cf6ec2",
    "canonical_snapshot_tree": "99023f621cd117e049f3f091b3ddb70d771303ea",
    "snapshot_relation": "Private direct native used these six byte-identical overlays at private paths; named checkout is recorded independently.",
    "overlay_blobs": {
        "hw/rtl/coherence/l2_slc/VX_l2_coherent_typed_storage_lane.sv": "cc24bf9f135ceff00e05fd13b9a741e208f87924",
        "hw/rtl/ucie/bridge/VX_p2_typed_rs_storage_backend_top.sv": "5b358478b275033fd605158664c9d8e3462bd883",
        "hw/rtl/ucie/bridge/VX_p2_typed_coherent_rs_slice_top.sv": "d22e07f3e1e148a759a6a652c1952c359dccda6c",
        "hw/dv/noc_coherence/sim/tb_p2_typed_coherent_rs_slice_top.sv": "bb3a046f46997e485066e184a8b3d0963fe8c886",
        "hw/dv/noc_coherence/sim/tb_p2_typed_coherent_rs_slice_top.cpp": "802b78bde54b78bf87fcfc8d1b7a003620aeac06",
        "hw/scripts/derive_l2_paired_sector_typed_slice.py": "2bba975f19fbdd5b7390c7269cfe3f9eab2d764b"
    },
    "driver_sha256": "78da6431184e1e9ebce4704508a3079bea522f4c6da548b40a2589f2c499ed84",
    "explicit_hdl": 36,
    "actual_opened": 46,
    "ordered_hdl_sha256": "180845aeacd627844481bfc66873f83f832f04d26e6f9d7eb014b410fff0b6c5",
    "actual_opened_ledger_sha256": "751168d4ea971e71a444109041a508216c02d0e3ba489aabd5e66214aaa8bf6f",
    "advisories": [
        "11fbe6e5b6a2ebcd1fe0dc3be7a1f3f097acb8c672d1247596d626e52dcc01c5",
        "c619e5a99cc6390b1c7628e79dcf8bb7e7221a75671338036440ed058b9ccb78",
        "2026bb11944d5ee2dfaf7ac0c2ead4c270f62aaaaafd7895cb07fe9b3bce89c4"
    ],
    "compiler_graph_sha256": "5f7f14a48ef1f868733f47eeb300292bddaa6673f4764a60a1d04a0d36d2c41e",
    "compiler_role_counts": {
        "tb_p2_typed_coherent_rs_slice_top": 9,
        "p2_golden_ref": 2,
        "Vtb_p2_typed_coherent_rs_slice_top__ALL": 20,
        "verilated": 12,
        "verilated_threads": 7
    },
    "model_inventory_sha256": "efc72aa3994b5508798a7d5905cc6c3610af213f835dc0b96af5c29662913fc0",
    "model_artifact_count": 31,
    "header_sha256": "1137e6ff208bd501ef9721ec5c23e080ea7599693ac79b6ad7cb73e246e81095",
    "binary_sha256": "4d325795b328c79d18ab8d606e6d3b5c99337878814729574a167ed1c6d69f7b",
    "verfiles_sha256": "c1225a1ae31e155ea16eb1ea497e041070ac03b14e84f21a8c36ced20858cfd7",
    "direct_archive_sha256": "69bf3379c38410edc6e87f0c5f43fa156bf2d9ed7c280f8d45620b9a0517486b",
    "direct_archive_ledger_sha256": "2ab9870eac1ce2dd6100e620cb92c1352577ff2ae64daf0742b3252dabfc958a",
    "direct_archive_member_count": 41,
    "direct_exit_ledger_sha256": "bf24f71afd5410b33c06b9420b62f0d041249159b7e3353d7c55f49b814a9fe3",
    "min_available_file_system_bytes": 11197734912,
    "max_sampled_logical_file_bytes": 45407683,
    "modes": {
        "mounted": {
            "argv": [],
            "exit_code": 0,
            "counts": {
                "checks": 16728,
                "cycles": 486,
                "coverage": 3327,
                "formats": 1,
                "requests": 8,
                "results": 8,
                "result_hold": 72,
                "order_issue": 8,
                "order_alloc": 8,
                "order_retire": 8,
                "sf_eval": 8,
                "sf_hit": 5,
                "dir_transient": 5,
                "dir_commit": 6,
                "dir_restore": 0,
                "dir_invalid": 1,
                "storage_cmd": 6,
                "storage_rsp": 6,
                "child_putm_miss": 1,
                "direct_issued": 1,
                "direct_paid": 1,
                "bank_reads": 2,
                "bank_writes": 3,
                "bank_ack": 5,
                "owner": 4,
                "backing": 4,
                "foreground": 4,
                "phy_reads": 3,
                "phy_writes": 1,
                "phy_paid": 4,
                "typed_reads": 3,
                "typed_writes": 1,
                "phy_read_error": 0,
                "phy_write_error": 0,
                "held_wr": 8,
                "held_rd": 0,
                "held_active_directory": 8,
                "recall_denied": 1,
                "owner_denied": 1,
                "refresh_mask": 15
            },
            "stdout_sha256": "6e8d3c2cbc2339f3ba394141f8de726d97cd4d34e6139f85bf2d9a2c5337688f"
        },
        "direct_write_failure": {
            "argv": [
                "--direct-write-failure"
            ],
            "exit_code": 0,
            "counts": {
                "checks": 12227,
                "cycles": 361,
                "coverage": 319,
                "formats": 1,
                "requests": 5,
                "results": 5,
                "result_hold": 45,
                "order_issue": 5,
                "order_alloc": 5,
                "order_retire": 5,
                "sf_eval": 5,
                "sf_hit": 3,
                "dir_transient": 4,
                "dir_commit": 5,
                "dir_restore": 1,
                "dir_invalid": 0,
                "storage_cmd": 5,
                "storage_rsp": 5,
                "child_putm_miss": 1,
                "direct_issued": 1,
                "direct_paid": 1,
                "bank_reads": 2,
                "bank_writes": 2,
                "bank_ack": 4,
                "owner": 3,
                "backing": 3,
                "foreground": 3,
                "phy_reads": 2,
                "phy_writes": 1,
                "phy_paid": 3,
                "typed_reads": 2,
                "typed_writes": 1,
                "phy_read_error": 0,
                "phy_write_error": 1,
                "held_wr": 8,
                "held_rd": 0,
                "held_active_directory": 8,
                "recall_denied": 0,
                "owner_denied": 0,
                "refresh_mask": 15
            },
            "stdout_sha256": "5febff169c39d0ea37612e6bf8590060a9e303bdf5fc0898ebbfac8993ea4e1a"
        },
        "fresh_read_failure": {
            "argv": [
                "--fresh-read-failure"
            ],
            "exit_code": 0,
            "counts": {
                "checks": 5805,
                "cycles": 176,
                "coverage": 513,
                "formats": 1,
                "requests": 2,
                "results": 2,
                "result_hold": 18,
                "order_issue": 2,
                "order_alloc": 2,
                "order_retire": 2,
                "sf_eval": 2,
                "sf_hit": 0,
                "dir_transient": 2,
                "dir_commit": 2,
                "dir_restore": 0,
                "dir_invalid": 1,
                "storage_cmd": 2,
                "storage_rsp": 2,
                "child_putm_miss": 0,
                "direct_issued": 0,
                "direct_paid": 0,
                "bank_reads": 0,
                "bank_writes": 1,
                "bank_ack": 1,
                "owner": 2,
                "backing": 2,
                "foreground": 2,
                "phy_reads": 2,
                "phy_writes": 0,
                "phy_paid": 2,
                "typed_reads": 2,
                "typed_writes": 0,
                "phy_read_error": 1,
                "phy_write_error": 0,
                "held_wr": 0,
                "held_rd": 8,
                "held_active_directory": 8,
                "recall_denied": 0,
                "owner_denied": 0,
                "refresh_mask": 15
            },
            "stdout_sha256": "8f4408105d85361a73e1212721dc17be26bbb924e9648a5ffc26e0bf92e23eb1"
        }
    },
    "native_checks": 34760
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def private_workflow():
    """Specialize a fresh instance of the frozen P117 verification helper.

    Never execute its workload, alter its source, or change a loaded shared
    module. These five local role attributes are used by its front-end and
    native dependency parsers. All tool selection and process checks stay
    in the frozen P117/P113/P91 helpers.
    """
    path = ROOT / ANCESTOR
    raw = path.read_bytes()
    require(path.resolve(strict=True) == path and hashlib.sha256(raw).hexdigest() == PINS[ANCESTOR],
            "changed published P117 workflow")
    origin = ModuleType("_p118_private_p117_workflow")
    origin.__file__ = str(path)
    exec(compile(raw, str(path), "exec", dont_inherit=True), vars(origin))
    require(origin.ROOT == ROOT and origin.RUNNER == path and origin.CAP == 128 << 20, "wrong P117 helper root")
    scope, span = origin.workflow()
    require((span.FLOOR, span.START, span.ABORT, span.CAP) ==
            (10 << 30, (10 << 30) + (256 << 20), (10 << 30) + (128 << 20), 128 << 20),
            "wrong inherited free-space envelope")
    scope.PLAN = PLAN
    span.CAP = CAP
    origin.TOP, origin.MODEL, origin.DRIVER, origin.HDL, origin.IMPLICIT = TOP, MODEL, DRIVER, HDL, IMPLICIT
    return origin, scope, span


def source_roles(scope, direct):
    need = {**PINS, DRIVER: direct["driver_sha256"]}
    paths = {k: scope.regular(ROOT / k) for k in (*need, RUNNER.relative_to(ROOT).as_posix())}
    pins = scope.stamp(paths)
    require(all(SAFE.fullmatch(str(path)) for path in paths.values())
            and all(pins[k] == value for k, value in need.items())
            and {k: scope.blob(paths[k]) for k in OVERLAYS} == direct["overlay_blobs"],
            "wrong canonical P118 source or committed overlay bytes")
    return paths, pins


def projections(origin, scope, gate, out, python, paths):
    existing = origin.projected_roles(gate, scope, out, python, paths)
    require(scope.stamp(existing) == origin.GENERATED and not existing.keys() & PAIR.keys(),
            "wrong reused backing projections")
    receipt = gate.step("derive-paired-slice", (python, "-B", paths[PROJECTOR],
                        "--fsm-source", paths[OLD_FSM], "--slice-source", paths[OLD_SLICE],
                        "--out-dir", out / "derived/paired"), timeout=35)
    projected = {role: scope.regular(out / role) for role in PAIR}
    require(receipt.encode() == projected[PAIR_RECEIPT].read_bytes()
            and scope.stamp(projected) == PAIR, "wrong projected local slice pair")
    full = {**existing, **projected}
    require({f.relative_to(out).as_posix() for f in (out / "derived").rglob("*") if f.is_file()} == full.keys(),
            "unexpected extra derived inputs")
    return full


def commands(paths, mdir="obj", lintdir="lint.obj"):
    rtl = ROOT / "hw/rtl"
    common = ("--language", "1800-2012", *ASSERTIONS, "-Wall", "-Wno-fatal",
              "--top-module", TOP, "-I" + str(rtl), "-I" + str(rtl / "libs"), "-I" + str(rtl / "coherence/dir"),
              "-y", rtl / "libs", "-y", rtl / "coherence/dir")
    hdl = tuple(paths[role] for role in HDL)
    flags = "-std=c++17 -I" + str(ROOT / DV) + " -I" + str(ROOT / HBM_DV) + " -g0"
    return (("--lint-only", *common, "--Mdir", lintdir, *hdl),
            ("--cc", "--exe", "--output-split", "0", *common, "--Mdir", mdir,
             "-CFLAGS", flags, *hdl, paths[DRIVER], paths[GOLD]))


def stock_advisories(scope, strict, log):
    # -Wno-fatal transports the three specific reports into this parser. No
    # warning class is waived, including other warnings of these same classes.
    marker = "- V e r i l a t i o n"
    prefix, found, banner = log.partition(marker)
    require(bool(found) and marker not in banner and not re.search(r"(?m)^%Error", prefix),
            "missing normal frontend completion or an error was reported")
    strict(found + banner)
    chunks = re.split(r"(?m)(?=^%Warning-)", prefix)
    require(not chunks[0].strip(), "unrecognized frontend text before the exact stock advisories")
    normalized = tuple(scope.digest((body.rstrip() + "\n").replace(str(ROOT) + "/", "").encode())
                       for body in chunks[1:])
    require(normalized == ADVISORIES, "observed stock advisories differ from exact full-body pins")
    return normalized


def frontend_step(gate, scope, span, name, argv, timeout):
    require(name in ("lint", "translate"), "stock frontend diagnostic parser used outside its scope")
    strict = span.no_diagnostics
    policy = lambda raw: stock_advisories(scope, strict, raw)
    span.no_diagnostics = policy
    try:
        raw = gate.step(name, argv, timeout=timeout)
    finally:
        span.no_diagnostics = strict
    expected = policy(raw)
    first = re.split(r"(?m)(?=^%Warning-)", raw, maxsplit=2)[1]
    controls = scope.rejected(policy, {
        "removed_advisory": raw.replace(first, "", 1),
        "duplicate_advisory": first + raw,
        "changed_advisory": raw.replace("%Warning-", "%Warning-MUTATED-", 1),
    })
    return {"advisory_count": len(expected), "normalized_advisory_sha256": list(expected),
            "rejected_advisory_controls": controls, "unlisted_warning_count": 0}


def result(scope, mode, log, direct):
    prefix = "PASS p2_typed_coherent_rs_slice_" + mode + " "
    require(log.startswith(prefix) and log.endswith("\n"), f"{mode}: malformed mounted result")
    words = log[len(prefix):-1].split(" ")
    require(all(re.fullmatch(r"[a-z0-9_]+=(?:0|[1-9][0-9]*)", word) for word in words),
            f"{mode}: bad mounted result field")
    row = {k: int(v) for k, v in (word.split("=", 1) for word in words)}
    expected = direct["modes"][mode]
    require(len(row) == len(words) and row == expected["counts"]
            and row["checks"] > 0 and row["cycles"] > 0
            and scope.digest(log.encode()) == expected["stdout_sha256"], f"{mode}: exact mounted receipt changed")
    require(row["formats"] == 1 and row["refresh_mask"] == 15
            and row["requests"] == row["results"] == row["order_issue"] == row["order_alloc"]
                == row["order_retire"] == row["sf_eval"]
            and row["requests"] == row["dir_commit"] + row["recall_denied"] + row["owner_denied"]
            and row["dir_transient"] <= row["dir_commit"] == row["storage_cmd"] == row["storage_rsp"]
            and row["bank_reads"] + row["bank_writes"] == row["bank_ack"]
            and row["owner"] == row["backing"] == row["foreground"] == row["phy_paid"]
                == row["phy_reads"] + row["phy_writes"]
            and row["typed_reads"] == row["phy_reads"] and row["typed_writes"] == row["phy_writes"]
            and row["child_putm_miss"] == row["direct_issued"] == row["direct_paid"], f"{mode}: unbalanced debts")
    if mode == "mounted":
        require(row["recall_denied"] == row["owner_denied"] == row["direct_paid"] == 1
                and row["phy_read_error"] == row["phy_write_error"] == row["dir_restore"] == 0,
                "mounted: denied/unowned and successful old-token scopes did not separate")
    elif mode == "direct_write_failure":
        require(row["dir_restore"] == row["direct_paid"] == row["phy_write_error"] == 1
                and row["held_wr"] >= 8 and row["dir_invalid"] == row["phy_read_error"] == 0,
                "direct-write-failure: actual prior-owner restore was not observed")
    elif mode == "fresh_read_failure":
        require(row["dir_invalid"] == row["phy_read_error"] == 1 and row["held_rd"] >= 8
                and row["dir_restore"] == row["direct_paid"] == row["phy_write_error"] == 0,
                "fresh-read-failure: actual vacant-slot invalidation was not observed")
    return row


def verify(args, out, report, direct, origin, scope, span):
    gate = scope.Run(out, span, None, report)
    paths, pins = source_roles(scope, direct)
    (verilator, make, cxx, git, python), tools, tool_pins = origin.tool_roles(gate, scope, span, args)
    head = scope.checkout(gate, git, paths, "before")
    report.update(source_sha256=pins, tool_sha256=tool_pins, ordered_hdl=list(HDL),
                  named_source={"checkout": head, "scope": "fresh configured committed inputs, not direct paths"})
    require(gate.step("verilator-version", (verilator, "--version"), timeout=10) == span.VERILATOR_VERSION + "\n",
            "wrong actual Verilator release")
    derived = projections(origin, scope, gate, out, python, paths)
    active = {**paths, **derived}
    active_pins = {**pins, **origin.GENERATED, **PAIR}
    require(scope.digest("".join(f"{role}\t{active_pins[role]}\n" for role in HDL).encode()) ==
            direct["ordered_hdl_sha256"] and len(HDL) == 36, "changed explicit HDL pin or order")
    lint, translate = commands(active)
    advisory_rows = {
        "lint": frontend_step(gate, scope, span, "lint", (verilator, *lint), 50),
        "translate": frontend_step(gate, scope, span, "translate", (verilator, *translate), 80),
    }
    obj = out / "obj"
    model = {k: scope.regular(obj / k.removeprefix("obj/")) for k in (
        f"obj/{MODEL}.h", f"obj/{MODEL}.mk", f"obj/{MODEL}_classes.mk",
        f"obj/{MODEL}__verFiles.dat", f"obj/{MODEL}__ver.d",
    )}
    model_pins = scope.stamp(model)
    require(model_pins[f"obj/{MODEL}.h"] == direct["header_sha256"]
            and re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$",
                           model[f"obj/{MODEL}_classes.mk"].read_bytes()) == [b"0"],
            "wrong actual generated ABI or serial unity build configuration")
    verfiles = model[f"obj/{MODEL}__verFiles.dat"].read_text()
    opens = lambda data: origin.frontend_opens(scope, span, data, translate, active, tools, active_pins,
                                               direct["actual_opened_ledger_sha256"])
    actual = opens(verfiles)
    actual_pins = scope.stamp(actual)
    source_line = next(row for row in verfiles.splitlines(keepends=True) if row.startswith("S "))
    require(len(actual_pins) == 46, "incomplete 46-role front-end provenance")
    report.update(actual_opened_sources=actual_pins, derived_sha256=scope.stamp(derived),
                  generated_model_sha256=model_pins, verilator_version=span.VERILATOR_VERSION,
                  assertions=list(ASSERTIONS), frontend_diagnostics=advisory_rows,
                  unlisted_warning_count=0, stock_advisories_per_frontend=3,
                  rejected_open_controls=scope.rejected(opens, {
                      "removed_assertion_option": verfiles.replace(" --assert ", " ", 1),
                      "duplicate_actual_open": verfiles + source_line,
                      "missing_actual_open": verfiles.replace(source_line, "", 1),
                  }))
    incl = verilator.parent.parent / "share/verilator/include"
    syntax = (cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-pedantic", "-I" + str(obj),
              "-isystem", incl, "-I" + str(ROOT / DV), "-I" + str(ROOT / HBM_DV),
              "-fsyntax-only", paths[DRIVER], paths[GOLD])
    require(gate.step("strict-driver", syntax, timeout=40) == "", "strict driver/oracle syntax check was not silent")
    build = gate.step("compile", (make, "-j1", "-f", MODEL + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                                  "CXX=" + str(cxx), "LINK=" + str(cxx)), cwd=obj, timeout=240)
    objects = origin.retained_objects(scope, obj)
    require(scope.stamp(model) == model_pins and not any(p.suffix in (".gch", ".pch") for p in objects.values())
            and len(objects) == direct["model_artifact_count"]
            and scope.digest(("\n".join(sorted(objects)) + "\n").encode()) == direct["model_inventory_sha256"],
            "actual model file inventory changed or a PCH was used")
    graph, graph_sha, used = origin.compiler_graph(scope, obj, paths, tools)
    compiles = origin.compile_actions(build, cxx, graph)
    require(graph_sha == direct["compiler_graph_sha256"]
            and {role: len(row) for role, row in graph.items()} == direct["compiler_role_counts"],
            "wrong actual native compiler prerequisite inventory")
    binary = scope.regular(obj / MODEL)
    with binary.open("rb") as stream:
        require(stream.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "actual model is not an executable ELF")
    binary_sha = scope.sha(binary)
    watched = {**objects, **used, **derived}
    watched_pins = scope.stamp(watched)
    report.update(binary_sha256=binary_sha, compiler_prerequisite_ledger_sha256=graph_sha,
                  compiler_prerequisite_roles=graph, compiler_object_count=len(compiles), native_link_count=1)
    for mode, args_for_mode in MODES.items():
        require(scope.sha(binary) == binary_sha, "native binary changed before simulation")
        label = "simulate-" + mode.replace("_", "-")
        raw = gate.step(label, (binary, *args_for_mode), timeout=30)
        row = result(scope, mode, raw, direct)
        report["modes"][mode] = {
            "argv": list(args_for_mode), "checks": row["checks"], "counts": row, "binary_sha256": binary_sha,
            "stdout_sha256": gate.steps[label]["log_sha256"],
            "rejected_output_controls": scope.rejected(lambda log: result(scope, mode, log, direct), {
                "duplicate_pass": raw + raw,
                "changed_measured_checks": raw.replace(f" checks={row['checks']}", f" checks={row['checks'] + 1}", 1),
            }),
        }
    total = sum(row["checks"] for row in report["modes"].values())
    require(tuple(report["modes"]) == tuple(MODES) and total == direct["native_checks"]
            and scope.checkout(gate, git, paths, "after") == head and tuple(gate.steps) == PLAN,
            "incomplete actual P118 mode/step receipts or changed checkout")
    archive, archive_pins = origin.archive_outputs(scope, gate, out, {**objects, **derived})
    require(scope.stamp(paths) == pins and span.fingerprints(tools) == tool_pins
            and scope.stamp(watched) == watched_pins and scope.stamp(actual) == actual_pins
            and all(scope.sha(out / step["log"]) == step["log_sha256"] for step in gate.steps.values()),
            "exact source, tools, model or process receipt changed during mounted gate")
    report.update(assertions_enabled=True, native_checks=total, native_archive=archive.name,
                  native_archive_sha256=scope.sha(archive), archive_members=archive_pins)
    gate.sample()


def sealed():
    require(isinstance(DIRECT, dict), "P118 fresh mounted native reference is not sealed")
    hashes = ("driver_sha256", "ordered_hdl_sha256", "actual_opened_ledger_sha256", "compiler_graph_sha256",
              "model_inventory_sha256", "header_sha256", "binary_sha256", "verfiles_sha256",
              "direct_archive_sha256", "direct_archive_ledger_sha256", "direct_exit_ledger_sha256")
    require(DIRECT.get("scope") == "fresh-modeled-typed-local-coherence" and DIRECT.get("parent") == PARENT
            and DIRECT.get("explicit_hdl") == 36 and DIRECT.get("actual_opened") == 46
            and DIRECT.get("advisories") == list(ADVISORIES)
            and all(HEX.fullmatch(DIRECT.get(key, "")) for key in hashes)
            and all(OID.fullmatch(DIRECT.get(key, "")) for key in ("canonical_snapshot_source", "canonical_snapshot_tree"))
            and set(DIRECT.get("overlay_blobs", {})) == set(OVERLAYS)
            and all(OID.fullmatch(x) for x in DIRECT["overlay_blobs"].values())
            and 0 < DIRECT["model_artifact_count"] <= DIRECT["direct_archive_member_count"]
            and 0 < DIRECT["max_sampled_logical_file_bytes"] < CAP
            and DIRECT["min_available_file_system_bytes"] >= (10 << 30) + (128 << 20)
            and tuple(DIRECT.get("modes", {})) == tuple(MODES)
            and all(row["exit_code"] == 0 and row["argv"] == list(MODES[mode])
                    and row["counts"]["checks"] > 0 and HEX.fullmatch(row["stdout_sha256"])
                    for mode, row in DIRECT["modes"].items())
            and DIRECT["native_checks"] == sum(row["counts"]["checks"] for row in DIRECT["modes"].values()),
            "unsealed or contradictory mounted P118 reference")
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
        "scope": "Opt-in local lower-sector stock directory + typed guarded RS1 with modeled media, not stock SoC.",
        "bound_workflow_sha256": PINS[ANCESTOR],
    }
    try:
        direct = sealed()
        origin, scope, span = private_workflow()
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
        verify(args, out, report, direct, origin, scope, span)
        report["outcome"] = "pass"
        receipt = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
        files = {path.name: scope.regular(path) for path in out.iterdir() if path.is_file()}
        initial = scope.stamp(files)
        ledger = {**initial, "summary.json": scope.digest(receipt)}
        scope.write(out / "verification.sha256",
                    "".join(f"{sha}  {name}\n" for name, sha in sorted(ledger.items())).encode())
        require(scope.stamp(files) == initial, "retained verification ledger input changed")
        scope.write(out / "summary.json", receipt)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError,
            subprocess.SubprocessError, tarfile.TarError) as error:
        report.update(outcome="fail", error=str(error))
        if out is not None:
            try:
                with (out / "summary.failed.json").open("x", encoding="utf-8") as stream:
                    stream.write(json.dumps(report, sort_keys=True, indent=2) + "\n")
            except OSError as write_error:
                print(f"P118 failure receipt: {write_error}", file=sys.stderr)
        print(f"P118 typed coherent RS slices: {error}", file=sys.stderr)
        return 1
    print("P118 typed coherent RS slices PASS: exact fresh configured mounted modes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
