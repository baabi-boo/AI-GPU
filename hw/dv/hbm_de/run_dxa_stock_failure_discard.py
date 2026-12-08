#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh opt-in gate for a paid stock local barrier failure discard.

Rebuild the exact guarded private RV64 pair, upload audit, real modeled late
c6 READ error and two locally paid no-wake discards. Do not certify recovery,
normal group/source release on failure, physical media, or the default route.
Standalone owner/stock-store fixtures and release controls are not run here.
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


ROOT = Path(__file__).resolve().parents[3]
DV = "hw/dv/hbm_de"
RUNNER = f"{DV}/run_dxa_stock_failure_discard.py"
TARGET = "dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard"
TOP = "tb_" + TARGET + "_top"
MODEL = "V" + TOP
OLD = f"{DV}/run_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile.py"
OLD_SHA = "01b50d0bef4b45e93a37650a6b8a0c996f9a6660bc80e174986ba116ed432e5d"
PARENT = "6f9e67d7640d02c824fee878ba7023b580c32752"

RTL = "hw/rtl"
LOWER_GENERATOR = "hw/scripts/derive_dxa_reserved_barrier_discard_store.py"
ROUTE_GENERATOR = "hw/scripts/derive_p120_discard_stock_route.py"
DRIVER_GENERATOR = f"{DV}/derive_p120_discard_stock_cpp.py"
OWNER = f"{RTL}/dxa/v2/VX_dxa_barrier_failure_discard_owner.sv"
PROVENANCE = f"{RTL}/dxa/v2/VX_dxa_stock_failure_provenance.sv"
STOCK_BAR = f"{RTL}/core/VX_bar_unit.sv"
STOCK_WSU = f"{RTL}/core/VX_warp_shared_unit.sv"
STOCK_SCHED = f"{RTL}/core/VX_scheduler.sv"
OLD_ISLAND = f"{RTL}/dxa/v2/VX_dxa_v2_guarded_role_island.sv"
OLD_TILE = f"{RTL}/dxa/v2/VX_dxa_v2_rv64_guarded_role_pair_tile.sv"
DRIVER_NAME = "tb_stock_failure_discard.cpp"
DRIVER_ROLE = "p120-cpp/" + DRIVER_NAME
CORE_NAME = "VX_core_guarded_role_failure_discard.sv"
WSU_NAME = "VX_warp_shared_unit_reserved_discard.sv"
LOWER_ROLE = "p120-lower"
ROUTE_ROLE = "p120-route"
LOWER_RECEIPT = "reserved-barrier-discard-store.json"
ROUTE_RECEIPT = "reserved-barrier-stock-route.json"
LOWER_PINS = {
    "VX_bar_unit_reserved_discard.sv": "c993392d3eb809f5ccf69af7956c3f536afb386b72b774e06a45496b3a05138f",
    WSU_NAME: "83522c05f2ac6cd3586989cf030ba45c25da3fa886d37ce724c92665f51ef8d1",
    LOWER_RECEIPT: "bf85d8848d196dba1f94fc41472eb94327b8f20c665fde9a7b2fe27c2c02fdde",
}
ROUTE_CLASSES = {
    "VX_core_guarded_role_failure_discard.sv": {
        "edits": 5,
        "input": "9559ab33fc39c0bebd18784a05cc86b4ae32be1207afdc351428315253aafb3a",
        "inverse": True,
        "sha256": "bda9c64238b63e806528749b71e55350b09e6dc3441ecd129758d00f8ef342dc"
    },
    "VX_dxa_v2_guarded_role_island_failure_discard.sv": {
        "edits": 5,
        "input": "f561542253ed1dc9b9e303164f6c8de9d7d02bd60a13a34fc5aa0c04366bf170",
        "inverse": True,
        "sha256": "21a00160d1e7473fb8611d3dd9e557809102683a6d81c0277d92f69ab2935b76"
    },
    "VX_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard.sv": {
        "edits": 4,
        "input": "49ec97dd8f2b8c8232ad70d81539e8e703494d032187715ca3f04755655f9775",
        "inverse": True,
        "sha256": "eab57a66a77ce9ff5c328678b760da2b3f8550cf9e6641d9d5806e82c9f388eb"
    },
    "VX_dxa_v2_rv64_guarded_role_pair_tile_failure_discard.sv": {
        "edits": 5,
        "input": "570e426f347a65f425d1554c875a786254a523ee40e69e21a8529f9c1616ed2c",
        "inverse": True,
        "sha256": "e29bc565a36b8fc255bffbaf03aedc6feae2719c8a3935fd6c33070a014fa10a"
    },
    "VX_scheduler_failure_discard.sv": {
        "edits": 5,
        "input": "2159b76059f0f6c124540df8fc712255b55e79eb7e29ea64462aee04660c5875",
        "inverse": True,
        "sha256": "5b56f7470e0c9fc5bd17b75e850d1860d085aac580291aecff037b97f581be8e"
    },
    "tb_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile_failure_discard_top.sv": {
        "edits": 6,
        "input": "7d0dbf0cddaf67601b4650749a7c534473d60b429dcfc2684be5380a4602645c",
        "inverse": True,
        "sha256": "833a778bfe4b73aa1814a70df709bcb5f230e2fb0f479310da3b5c2910768ff5"
    }
}
ROUTE_LOG_SHA = "aae5bc0d25e1d612dbd6d36b28b4fdd8edb8e2e2543e91153003c49cbb8ed88d"
WARNING_BLOCKS = (
    "91f28a06efafb34c84766154c3b36ee8d2449b159b3368d800382f27a761b7ea",
    "be9b2c7e440d932172c9ca90fee0f14ee32fe350971a1916582edac13565f711",
    "bb85c660c7f1afc9447384bae6aa1b9773c22c4931a862b1def15f0973c4df26",
    "c9a71c918ec7b35429a9a3bb9ea2c869654f51c41cfbc06d9a9968c3236bcaac",
    "a52a5cfdd871b3d4eab3c6d5ce11c720e5a346af47d16325fa79a9f98dc00b8a",
    "56fce9ff6e12d7e45aa3a18ef2f7b1b97fc0b00a65bbb20d9e7f14f5e477035e",
    "84b226565280fc73d2ecce0a74a0a5bca766dbd7c667f64cef0c5b0210fb7eb7",
    "445f86ef7cfa7a3be6b52a61ae94ac9923074ab50e6ee2c598121c7482a109f1",
    "1ad1391b23053ef60f7abbfd982631f93ac6498a50956a7009ff5d4959173cf1",
    "fd6335192458099429d371a159e92d2fe22c88e1b7fb65c341f5622022e1bd26",
    "f85cba37ad674a1c709330587bd950544aed782233677fe0ed1e2c04bf79ba73",
)
STATIC_NEW_PINS = {
    "hw/rtl/dxa/v2/VX_dxa_barrier_failure_discard_owner.sv": "4473681779ca98e42a4f1a8421be99f42487c44dfbc07f3b1a953d72e21cd3ef",
    "hw/rtl/dxa/v2/VX_dxa_stock_failure_provenance.sv": "66a3f55d1c19ddb0b1d23bd2d53523f2d5e28d1cd9aea1e5e4b2d59debc5c145",
    "hw/scripts/derive_dxa_reserved_barrier_discard_store.py": "53edf84b289c52369f26ca46d67b0dd02c5b7776dc39b2a3c0886068d8647121",
    "hw/scripts/derive_p120_discard_stock_route.py": "e77504d029788550cb871e3ef9a00c5d0e794cc5c1b41d955ef826d33c64b460"
}
# Actual native C++ source, direct runs and absolute artifacts are filled
# only from the same exact independently read back direct model.
DIRECT = {
    "source": "2ee0752ed2e3a819f3d9f26c590b2ce71cc94423",
    "tree": "24c0342219f82264e949a1aa7e52ab16da11a28d",
    "parent": "6f9e67d7640d02c824fee878ba7023b580c32752",
    "source_mapping": "The exact direct model was freshly Verilated and ran from private inputs, not this canonical checkout. Its active closure included byte-pinned retained P112-generated operands. This configured target regenerates those ancestors and its own model afresh. The configured generator removes one trailing blank outside a string from the direct generator; both regenerate the same C++ source and receipt byte-for-byte.",
    "driver_generator_sha256": "d67394efdf2cd8528641ad16210978ae8113fb080db073c9cb77adcc49e37492",
    "cpp_sha256": "e711dff02bc51899ef14a1cf5c19f570b2c4b0091723096d69935b502ec7191d",
    "cpp_receipt_sha256": "fa948629f77218ebc338ec66911429f50c4b95dcfa23e90d995d779f674b560b",
    "source_ledger": "62ca0a7afa18361db3e5dd86b66fbe269636ae6a6aaea0e76a836c8fed7dfc86",
    "overlay_blobs": {
        "hw/rtl/dxa/v2/VX_dxa_barrier_failure_discard_owner.sv": "38cb43d04581f129740c0f580eb25de63338c440",
        "hw/rtl/dxa/v2/VX_dxa_stock_failure_provenance.sv": "9395ca596f8d535caf29c5703eae93e213a92dba",
        "hw/scripts/derive_dxa_reserved_barrier_discard_store.py": "6a6f3ef094ed3d8a0e7e3a0eecc4c48d94fae776",
        "hw/scripts/derive_p120_discard_stock_route.py": "b7d6b524c301770dc6af28306d0ef9a32d8f641c",
        "hw/dv/hbm_de/derive_p120_discard_stock_cpp.py": "f3d971442c0eddc45311da56d5aacd67ccca198f"
    },
    "explicit_hdl": 59,
    "ordered_hdl_sha256": "5a922e19d34f2d67ecb549070f3687a19fad5de92c2d1897cce4805dc636d43f",
    "opened_count": 196,
    "role_counts": {
        "git": 179,
        "generated": 14,
        "tool": 3
    },
    "opened_ledger": "f0b417132788969ec083616be9b1a7bbe2d1eb005c3783e79cd10e8209bffbe9",
    "header_sha256": "8be12cc6665ffd612393b53a9af1028036364cde387071e92f96066c3a2a3e77",
    "model_inventory_sha256": "2ad4badfecd4cd7e45d31112cd2dae5cd7b75541acdfe08cebb529a3c0c1ca92",
    "model_artifact_count": 104,
    "binary_sha256": "39ec95778b8e25d3c12e72f9a68c9f4d04d08061f377c137d873cbee11f0e72e",
    "actual_verfiles_sha256": "0b1f7b930902c6800762bcf9e0e404a491b5a2c3b1c07ab2f748777c16b7c579",
    "warning_blocks": [
        "91f28a06efafb34c84766154c3b36ee8d2449b159b3368d800382f27a761b7ea",
        "be9b2c7e440d932172c9ca90fee0f14ee32fe350971a1916582edac13565f711",
        "bb85c660c7f1afc9447384bae6aa1b9773c22c4931a862b1def15f0973c4df26",
        "c9a71c918ec7b35429a9a3bb9ea2c869654f51c41cfbc06d9a9968c3236bcaac",
        "a52a5cfdd871b3d4eab3c6d5ce11c720e5a346af47d16325fa79a9f98dc00b8a",
        "56fce9ff6e12d7e45aa3a18ef2f7b1b97fc0b00a65bbb20d9e7f14f5e477035e",
        "84b226565280fc73d2ecce0a74a0a5bca766dbd7c667f64cef0c5b0210fb7eb7",
        "445f86ef7cfa7a3be6b52a61ae94ac9923074ab50e6ee2c598121c7482a109f1",
        "1ad1391b23053ef60f7abbfd982631f93ac6498a50956a7009ff5d4959173cf1",
        "fd6335192458099429d371a159e92d2fe22c88e1b7fb65c341f5622022e1bd26",
        "f85cba37ad674a1c709330587bd950544aed782233677fe0ed1e2c04bf79ba73"
    ],
    "compile_log_sha256": "1866a4559101fbfde68c41b6a68d81603374a313fda015d2370fc0622f709499",
    "dep_count": {
        "driver": 7,
        "unity": 95,
        "verilated": 12,
        "verilated_threads": 7
    },
    "normalized_deps": {
        "driver": "389508e7cc1fdff24a6a85b06ec141310e14cf9ec8e18d276ccdfd672feef14b",
        "unity": "008378aa2f702923ce294f3818228fd59390ba8b4b784f1cd103122d53f486b5",
        "verilated": "dde37fc45e4baacc62b83d3ebda8d6657f2e85d5a06fd9479e8250fd701b4fd5",
        "verilated_threads": "31b08dbfcc3a7b02bbc27f98458de1f3b3e00d21f52fbc6a5e9534cee836d039"
    },
    "direct_deps": {
        "driver": "450c424071aa7c4659681bdeba3e9799e4cae2343f81130371787e64054cfd1d",
        "unity": "0d18ba85f85ef77391cf25e7ff56301d28db42d82ccbb5fbe8c49c608007de87",
        "verilated": "0fad8fae103d7072c4431bd938c94893d6130cb73d76d8624fdca8b3616f26d3",
        "verilated_threads": "ab89d9f226068b3ec5f243c50939cfba18d1fe0532a6eb7e0b8e79951627928e"
    },
    "direct_archive_sha256": "f34def31a42a6a05a075219cf130e0e33d984d336cb19d075648e272442e7d0b",
    "direct_archive_member_count": 118,
    "direct_archive_members_sha256": "357e7d9cb66a1660d21744644da2384938a50a1ee08f23f667f897d4ee7711ba",
    "direct_archive_manifest_sha256": "7bfaac134608562b43a16b9ac4647c29e808f0e543072097dc369b9413f8e66a",
    "direct_exit_ledger_sha256": "e61d77be60921fa400300e00eafe394a44e1e3b2c8956c3325367a530c6cfe32",
    "direct_exit_ledger_scope": "ordered mode plus exact per-process exit file bytes",
    "min_sampled_free_bytes": 11211112448,
    "max_sampled_logical_bytes": 121892376,
    "native_checks": 373087,
    "modes": {
        "mounted": {
            "argv": [],
            "exit_code": 0,
            "counts": {
                "cancel0": 0,
                "cancel2": 0,
                "cancel_w0": 0,
                "cancel_w2": 0,
                "cancel_hold0": 0,
                "cancel_hold2": 0,
                "checks": 178538,
                "cycles": 3119,
                "mounts": 1,
                "aw_a": 1,
                "aw_b": 1,
                "actual_b_a": 1,
                "actual_b_b": 1,
                "same_id_aw_hold": 11,
                "c0_final_a": 2,
                "c0_final_b": 2,
                "loan_b": 1,
                "loan_a": 1,
                "reserve_b": 1,
                "reserve_a": 1,
                "clear_b": 1,
                "clear_a": 1,
                "bind_b": 1,
                "bind_a": 1,
                "prebind_hold": 11,
                "old_dcr": 1,
                "source_a_samples": 1220,
                "payload_b": 10,
                "payload_a": 10,
                "decoded_b": 72,
                "decoded_a": 72,
                "paid_b0": 72,
                "paid_b2": 72,
                "paid_a0": 72,
                "paid_a2": 72,
                "bank_commits": 36,
                "stock_waits": 4,
                "stock_txbar": 4,
                "stock_wakes": 4,
                "stock_loads": 4,
                "owner_drains": 4,
                "group_retires": 2,
                "release_b": 1,
                "release_a": 1,
                "phy_reads": 12,
                "phy_writes": 8,
                "phy_errors": 0,
                "native_returns": 20,
                "guard_admits": 20,
                "cold_early_w": 0,
                "hits_b": 8,
                "hits_a": 8,
                "misses_b": 2,
                "misses_a": 2,
                "fill_b": 2,
                "fill_a": 2,
                "c6_phy_b": 2,
                "c6_phy_a": 2,
                "c6_pay_b": 2,
                "c6_pay_a": 2,
                "audit_capture_a": 2,
                "audit_capture_b": 2,
                "audit_commands_a": 1,
                "audit_commands_b": 1,
                "audit_reads_a": 2,
                "audit_reads_b": 2,
                "audit_receipts_a": 1,
                "audit_receipts_b": 1,
                "audit_prefix_a": 128,
                "audit_prefix_b": 128,
                "audit_status_a": 0,
                "audit_status_b": 0,
                "audit_pre_b_a": 11,
                "audit_pre_b_b": 9,
                "audit_report_hold_a": 8,
                "audit_report_hold_b": 8,
                "c7_phy_reads": 4,
                "qualified_final": 0,
                "parked_final": 0,
                "clean_wrong_backing": 0,
                "stock_pre_b_hold": 9,
                "stock_pre_audit_receipt": 138,
                "stock_held_audit_receipt": 8,
                "parked_b_submit_hold": 0,
                "parked_b_during_a": 0,
                "ref0": 0,
                "ref1": 0,
                "ref2": 0,
                "ref3": 0
            },
            "stdout_sha256": "0a13db4955004591068a0a6cd0b0d9592bc1fa4c448a45f817c1e0795f92a000"
        },
        "upper_b_audit_mismatch": {
            "argv": [
                "--upper-b-audit-mismatch"
            ],
            "exit_code": 0,
            "counts": {
                "cancel0": 0,
                "cancel2": 0,
                "cancel_w0": 0,
                "cancel_w2": 0,
                "cancel_hold0": 0,
                "cancel_hold2": 0,
                "checks": 104669,
                "cycles": 1886,
                "mounts": 1,
                "aw_a": 1,
                "aw_b": 1,
                "actual_b_a": 1,
                "actual_b_b": 1,
                "same_id_aw_hold": 11,
                "c0_final_a": 2,
                "c0_final_b": 2,
                "loan_b": 0,
                "loan_a": 1,
                "reserve_b": 0,
                "reserve_a": 1,
                "clear_b": 0,
                "clear_a": 1,
                "bind_b": 0,
                "bind_a": 1,
                "prebind_hold": 0,
                "old_dcr": 0,
                "source_a_samples": 0,
                "payload_b": 0,
                "payload_a": 10,
                "decoded_b": 0,
                "decoded_a": 72,
                "paid_b0": 0,
                "paid_b2": 0,
                "paid_a0": 72,
                "paid_a2": 72,
                "bank_commits": 18,
                "stock_waits": 2,
                "stock_txbar": 2,
                "stock_wakes": 2,
                "stock_loads": 2,
                "owner_drains": 2,
                "group_retires": 1,
                "release_b": 0,
                "release_a": 1,
                "phy_reads": 8,
                "phy_writes": 6,
                "phy_errors": 0,
                "native_returns": 14,
                "guard_admits": 14,
                "cold_early_w": 0,
                "hits_b": 0,
                "hits_a": 8,
                "misses_b": 0,
                "misses_a": 2,
                "fill_b": 0,
                "fill_a": 2,
                "c6_phy_b": 0,
                "c6_phy_a": 2,
                "c6_pay_b": 0,
                "c6_pay_a": 2,
                "audit_capture_a": 2,
                "audit_capture_b": 2,
                "audit_commands_a": 1,
                "audit_commands_b": 1,
                "audit_reads_a": 2,
                "audit_reads_b": 2,
                "audit_receipts_a": 1,
                "audit_receipts_b": 1,
                "audit_prefix_a": 128,
                "audit_prefix_b": 64,
                "audit_status_a": 0,
                "audit_status_b": 3,
                "audit_pre_b_a": 11,
                "audit_pre_b_b": 9,
                "audit_report_hold_a": 8,
                "audit_report_hold_b": 8,
                "c7_phy_reads": 4,
                "qualified_final": 0,
                "parked_final": 2,
                "clean_wrong_backing": 1,
                "stock_pre_b_hold": 0,
                "stock_pre_audit_receipt": 0,
                "stock_held_audit_receipt": 0,
                "parked_b_submit_hold": 12,
                "parked_b_during_a": 1220,
                "ref0": 0,
                "ref1": 0,
                "ref2": 0,
                "ref3": 0
            },
            "stdout_sha256": "8c57b00823d29583661a1a7621d3975652839fec2dda428c210227e9edb82227"
        },
        "upper_b_read_media_error": {
            "argv": [
                "--upper-b-read-media-error"
            ],
            "exit_code": 0,
            "counts": {
                "cancel0": 1,
                "cancel2": 1,
                "cancel_w0": 1,
                "cancel_w2": 1,
                "cancel_hold0": 8,
                "cancel_hold2": 17,
                "checks": 86387,
                "cycles": 1557,
                "mounts": 1,
                "aw_a": 1,
                "aw_b": 1,
                "actual_b_a": 1,
                "actual_b_b": 1,
                "same_id_aw_hold": 11,
                "c0_final_a": 2,
                "c0_final_b": 2,
                "loan_b": 1,
                "loan_a": 0,
                "reserve_b": 1,
                "reserve_a": 0,
                "clear_b": 0,
                "clear_a": 0,
                "bind_b": 1,
                "bind_a": 0,
                "prebind_hold": 0,
                "old_dcr": 0,
                "source_a_samples": 908,
                "payload_b": 6,
                "payload_a": 0,
                "decoded_b": 37,
                "decoded_a": 0,
                "paid_b0": 32,
                "paid_b2": 32,
                "paid_a0": 0,
                "paid_a2": 0,
                "bank_commits": 8,
                "stock_waits": 0,
                "stock_txbar": 0,
                "stock_wakes": 0,
                "stock_loads": 0,
                "owner_drains": 2,
                "group_retires": 0,
                "release_b": 0,
                "release_a": 0,
                "phy_reads": 8,
                "phy_writes": 6,
                "phy_errors": 1,
                "native_returns": 14,
                "guard_admits": 14,
                "cold_early_w": 0,
                "hits_b": 4,
                "hits_a": 0,
                "misses_b": 2,
                "misses_a": 0,
                "fill_b": 1,
                "fill_a": 0,
                "c6_phy_b": 2,
                "c6_phy_a": 0,
                "c6_pay_b": 2,
                "c6_pay_a": 0,
                "audit_capture_a": 2,
                "audit_capture_b": 2,
                "audit_commands_a": 1,
                "audit_commands_b": 1,
                "audit_reads_a": 2,
                "audit_reads_b": 2,
                "audit_receipts_a": 1,
                "audit_receipts_b": 1,
                "audit_prefix_a": 128,
                "audit_prefix_b": 128,
                "audit_status_a": 0,
                "audit_status_b": 0,
                "audit_pre_b_a": 11,
                "audit_pre_b_b": 9,
                "audit_report_hold_a": 8,
                "audit_report_hold_b": 8,
                "c7_phy_reads": 4,
                "qualified_final": 3,
                "parked_final": 2,
                "clean_wrong_backing": 0,
                "stock_pre_b_hold": 9,
                "stock_pre_audit_receipt": 138,
                "stock_held_audit_receipt": 8,
                "parked_b_submit_hold": 0,
                "parked_b_during_a": 0,
                "ref0": 0,
                "ref1": 0,
                "ref2": 0,
                "ref3": 0
            },
            "stdout_sha256": "ecbddbd26c5c6e106aa4a3edcb1469df8134c10e1f3f805402ad98ad2e61707b"
        },
        "wrong_first": {
            "argv": [
                "--wrong-first"
            ],
            "exit_code": 0,
            "counts": {
                "cancel0": 0,
                "cancel2": 0,
                "cancel_w0": 0,
                "cancel_w2": 0,
                "cancel_hold0": 0,
                "cancel_hold2": 0,
                "checks": 3493,
                "cycles": 64,
                "mounts": 1,
                "aw_a": 0,
                "aw_b": 0,
                "actual_b_a": 0,
                "actual_b_b": 0,
                "same_id_aw_hold": 0,
                "c0_final_a": 0,
                "c0_final_b": 0,
                "loan_b": 0,
                "loan_a": 0,
                "reserve_b": 0,
                "reserve_a": 0,
                "clear_b": 0,
                "clear_a": 0,
                "bind_b": 0,
                "bind_a": 0,
                "prebind_hold": 0,
                "old_dcr": 0,
                "source_a_samples": 0,
                "payload_b": 0,
                "payload_a": 0,
                "decoded_b": 0,
                "decoded_a": 0,
                "paid_b0": 0,
                "paid_b2": 0,
                "paid_a0": 0,
                "paid_a2": 0,
                "bank_commits": 0,
                "stock_waits": 0,
                "stock_txbar": 0,
                "stock_wakes": 0,
                "stock_loads": 0,
                "owner_drains": 0,
                "group_retires": 0,
                "release_b": 0,
                "release_a": 0,
                "phy_reads": 0,
                "phy_writes": 0,
                "phy_errors": 0,
                "native_returns": 0,
                "guard_admits": 0,
                "cold_early_w": 57,
                "hits_b": 0,
                "hits_a": 0,
                "misses_b": 0,
                "misses_a": 0,
                "fill_b": 0,
                "fill_a": 0,
                "c6_phy_b": 0,
                "c6_phy_a": 0,
                "c6_pay_b": 0,
                "c6_pay_a": 0,
                "audit_capture_a": 0,
                "audit_capture_b": 0,
                "audit_commands_a": 0,
                "audit_commands_b": 0,
                "audit_reads_a": 0,
                "audit_reads_b": 0,
                "audit_receipts_a": 0,
                "audit_receipts_b": 0,
                "audit_prefix_a": 0,
                "audit_prefix_b": 0,
                "audit_status_a": 0,
                "audit_status_b": 0,
                "audit_pre_b_a": 0,
                "audit_pre_b_b": 0,
                "audit_report_hold_a": 0,
                "audit_report_hold_b": 0,
                "c7_phy_reads": 0,
                "qualified_final": 0,
                "parked_final": 0,
                "clean_wrong_backing": 0,
                "stock_pre_b_hold": 0,
                "stock_pre_audit_receipt": 0,
                "stock_held_audit_receipt": 0,
                "parked_b_submit_hold": 0,
                "parked_b_during_a": 0,
                "ref0": 1,
                "ref1": 1,
                "ref2": 1,
                "ref3": 1
            },
            "stdout_sha256": "ae224ce1c28851a0906ff4f92e59f5c8fb48d336a66222989636a898e3b4a0f8"
        }
    }
}

MODES = {
    "mounted": (),
    "upper_b_audit_mismatch": ("--upper-b-audit-mismatch",),
    "upper_b_read_media_error": ("--upper-b-read-media-error",),
    "wrong_first": ("--wrong-first",),
}
PROJECT_STEPS = ("derive-p120-lower-store", "derive-p120-stock-route", "derive-p120-driver")
PROFILE_ARTIFACTS = (41, 61, 44, 72) # prior directories/files, then mounted directories/files
POLL = (10 << 30, 11005853696, 10871635968, 128 << 20, 0.2)
NATIVE_CAP = 192 << 20
HEX = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")
SAFE = re.compile(r"/[A-Za-z0-9_./-]+")
COUNTER = re.compile(r"([a-z][a-z0-9_]*)=(0|[1-9][0-9]*)")
RUNTIME_EXTRA = {
    "verilated_imp.h": "3a46a5c6bec8eb788e0d1f1519a7ee1c4589a65099082cfe615620b5e97cc28c",
    "verilated_syms.h": "5d71fa961defff9ff63f495252e9def7b7a20559ceec25d70e6ba1941dc8b710",
    "verilated_sym_props.h": "0a18ffd1dd35c31357afd88986d46a3aa0b471f6fd175e3f9da5303013552595",
    "verilated_threads.h": "3246dad434cb75c92ac5b311cdb52b7d3314fa3f0ab6f1b3be7df0202ede6049",
    "verilated_trace.h": "0763107ae6bce1e673ddb2dced2d0c86d60a5d5c59839187cfa2e15622d9eb0e",
    "verilatedos_c.h": "c837bb28411b7f767e4ab2d9f69ff3cf2a1e0f27bf1bf7d6a03447def77f066a",
}


class GateError(RuntimeError):
    """A measured predecessor or fresh gate result was out of scope."""


def require(ok, why):
    if not ok:
        raise GateError(why)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git_blob(path):
    data = path.read_bytes()
    return hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data, usedforsecurity=False).hexdigest()


def manifest_row(paths, out, pins, generated):
    def role(path):
        return path.relative_to(ROOT if path.is_relative_to(ROOT) else out).as_posix()

    return {role(path): (pins if path.is_relative_to(ROOT) else generated)[role(path)] for path in paths}


def load_workflow():
    path = ROOT / OLD
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical frozen P112 policy")
    body = path.read_bytes()
    require(sha(body) == OLD_SHA, "changed published P112 workflow")
    p112 = {"__file__": str(path), "__name__": "_exact_p112_stock_discard_predecessor"}
    exec(compile(body, str(path), "exec", dont_inherit=True), p112)
    require(p112["ROOT"] == ROOT and p112["RUNNER"].as_posix() == OLD, "wrong scoped ancestor")
    p106 = p112["load_p106"]()
    p105 = p106["load_p105"]()
    return p112, p106, p105


def source_inventory(p112, p106, p105, direct):
    policies, old_pins, old_paths, old_seen = p112["inventory"](p106, p105)
    require(len(old_pins) == 251 and len(old_seen) == len(old_paths) == 252 and
            old_seen == {**old_pins, OLD: OLD_SHA}, "wrong measured P112 checkout role inventory")
    additions = STATIC_NEW_PINS | {DRIVER_GENERATOR: direct["driver_generator_sha256"]}
    require(not set(old_seen) & set(additions) and len(additions) == 5, "aliased authored P120 inputs")
    pins = old_seen | additions
    files = old_paths | {key: p105["canonical"](ROOT / key) for key in (*additions, RUNNER)}
    seen = p105["stable_paths"](files)
    require(len(pins) == 257 and len(seen) == 258
            and seen == {**pins, RUNNER: seen[RUNNER]}
            and {key: git_blob(files[key]) for key in additions} == direct["overlay_blobs"]
            and p105["ledger"](pins) == direct["source_ledger"],
            "unbound tracked source bytes or changed P120 mount overlays")
    return policies, pins, files, seen


def configured_tools(rs, args, p105):
    tools, tool_paths, stamps = rs["configure_tools"](args)
    v, make, cxx, git, python = tools
    expected = (rs["FLOOR"], rs["START"], rs["ABORT"], rs["CAP"], rs["POLL_SECONDS"])
    require(expected == POLL and len(stamps) == len(tool_paths) == 17
            and rs["fingerprints"](tool_paths) == stamps
            and p105["digest"](Path(sys.executable)) == stamps["python"],
            "wrong frozen tool/storage policy or current Python binary")
    actual_cxx = Path("/usr/bin/g++")
    require(actual_cxx.resolve(strict=True) == cxx.resolve(strict=True)
            and p105["digest"](actual_cxx) == stamps["cxx"], "different serial g++ binary")
    vroot = v.parent.parent
    include = vroot / "share/verilator/include"
    prefix = "verilator/share/verilator/include/"
    extra = {prefix + name: p105["canonical"](include / name) for name in RUNTIME_EXTRA}
    extra_expected = {prefix + name: value for name, value in RUNTIME_EXTRA.items()}
    require(not tool_paths.keys() & extra.keys() and rs["fingerprints"](extra) == extra_expected,
            "changed Verilator runtime include set")
    return (v, make, actual_cxx, git, python), tool_paths | extra | {"gxx": actual_cxx}, (
        stamps | extra_expected | {"gxx": stamps["cxx"]}
    )


def child_probe(p112, p106, p105, p103, out, rs, receipt, phase):
    anchor, before = p112["step_order"](p106, p105, p103)
    require(len(anchor) == 69 and len(before) == 74 and before[4] == "verilator-version" and
            before[-10:-7] == ("lint", "translate", "compile") and
            before[-3:] == ("git-root-after", "git-head-after", "git-status-after"),
            "changed original P112 preparation schedule")
    plan = (*before[:4], "git-index-before", *before[4:-10], *PROJECT_STEPS,
            "lint", "translate", "strict-driver", "compile",
            *("simulate-" + mode.replace("_", "-") for mode in MODES),
            *before[-3:], "git-index-after")
    require(len(plan) == len(set(plan)) == 80, "unexpected fresh command count")

    class Probe(p105["Probe"]):
        def __init__(self):
            super().__init__(out, rs, receipt, phase, anchor)
            self.plan = plan

        def sample(self, reserve=False):
            require(not any((self.out / name).exists() for name in (
                "selector", "buffer", "upload-audit-unit", "discard-owner-unit", "stock-store-unit")),
                    "separate unit evidence is not part of this mounted gate")
            super().sample(reserve)

        def step(self, label, argv, *, cwd=None, timeout=60, exact_stdout=None, stock_policy=None):
            # Retain the measured exclusive process-group lifetime and actual
            # sampled limits; neither P112 workload nor stale logs run here.
            return super().step(label, argv, cwd=cwd, timeout=timeout,
                                exact_stdout=exact_stdout, stock_policy=stock_policy)

    return Probe(), plan


def checked_index(probe, git, files, phase):
    for path in files.values():
        require(SAFE.fullmatch(str(path)), "noncanonical tracked path")
    rows = probe.step("git-index-" + phase, (
        git, "--no-optional-locks", "-C", ROOT, "ls-files", "--stage", "--", *sorted(files),
    ), timeout=15).splitlines()
    recorded = {}
    for row in rows:
        match = re.fullmatch(r"100(?:644|755) ([0-9a-f]{40}) 0\t(.+)", row)
        require(match is not None and match[2] not in recorded, "duplicate or unmerged tracked source")
        recorded[match[2]] = match[1]
    require(recorded == {name: git_blob(path) for name, path in files.items()}, "index bytes differ")
    return recorded


def prepare(p112, p106, p105, project, pins, policies, direct):
    before, includes, old_driver, old_core, old_open = p112["prepare"](p106, p105, project, pins, policies)
    require((len(project.generated), len(project.generated_ledger())) == PROFILE_ARTIFACTS[:2]
            and len(before) == 54 and len(old_open) == 9 and len(includes) == 11
            and (before[-2].name, before[-1].name) == (p112["PRODUCT"], p112["SV_NAME"]),
            "wrong freshly regenerated original P112 stock scope")
    old_product, old_board = before[-2:]
    out, python = project.out, project.python
    lower_dir = out / LOWER_ROLE
    lower = project.probe.step(PROJECT_STEPS[0], (python, "-B", ROOT / LOWER_GENERATOR,
        "--bar-source", ROOT / STOCK_BAR, "--shared-source", ROOT / STOCK_WSU, "--out-dir", lower_dir),
        timeout=35, exact_stdout=LOWER_PINS[LOWER_RECEIPT])
    ready_lower = project.remember(lower_dir, LOWER_PINS)
    require(lower.encode() == ready_lower[LOWER_RECEIPT].read_bytes()
            and json.loads(lower)["inverse_verified"] is True, "lower inverse receipt changed")

    route_dir = out / ROUTE_ROLE
    route = project.probe.step(PROJECT_STEPS[1], (python, "-B", ROOT / ROUTE_GENERATOR,
        "--scheduler", ROOT / STOCK_SCHED, "--core", old_core, "--island", ROOT / OLD_ISLAND,
        "--tile", ROOT / OLD_TILE, "--stock", old_product, "--board", old_board, "--out", route_dir),
        timeout=35, exact_stdout=ROUTE_LOG_SHA)
    require(json.loads(route) == ROUTE_CLASSES, "P120 route inverse or exact outputs changed")
    with (route_dir / ROUTE_RECEIPT).open("xb") as stream:
        stream.write(route.encode())
    ready_route = project.remember(route_dir, {k: v["sha256"] for k, v in ROUTE_CLASSES.items()}
                                   | {ROUTE_RECEIPT: ROUTE_LOG_SHA})

    cppdir = out / "p120-cpp"
    cppdir.mkdir()
    doc = project.probe.step(PROJECT_STEPS[2], (python, "-B", ROOT / DRIVER_GENERATOR, old_driver,
        cppdir / DRIVER_NAME), timeout=35, exact_stdout=direct["cpp_receipt_sha256"])
    require(doc == direct["cpp_sha256"] + "\n", "driver projection output did not match its receipt")
    cpp = project.remember(cppdir, {DRIVER_NAME: direct["cpp_sha256"]})[DRIVER_NAME]

    remove = {old_core, ROOT / OLD_ISLAND, ROOT / OLD_TILE, old_product, old_board}
    require(len(remove) == 5 and remove <= set(before), "unbound replaced physical stock files")
    new_lower = tuple(ready_lower[name] for name in sorted(LOWER_PINS) if name.endswith(".sv"))
    new_route = tuple(ready_route[name] for name in sorted(ROUTE_CLASSES))
    hdl = (*(p for p in before if p not in remove), ROOT / OWNER, ROOT / PROVENANCE, *new_lower, *new_route)
    opened = (*(p for p in old_open if p not in remove), *new_lower, *new_route)
    require(len(hdl) == len(set(hdl)) == 59 and len(opened) == len(set(opened)) == 14
            and len(project.generated) == PROFILE_ARTIFACTS[2]
            and len(project.generated_ledger()) == PROFILE_ARTIFACTS[3]
            and all(SAFE.fullmatch(str(p)) for p in (*hdl, *includes, cpp)),
            "incomplete P120 stock/source/fixture generation")
    return hdl, includes, cpp, opened, ready_lower[WSU_NAME], ready_route[CORE_NAME]

def diagnostics(stock, p105, rs, wsu, core):
    included_wsu, included_core = str(wsu), str(core)
    hierarchy = f"In instance '{TOP}.u_dut."

    def check(raw):
        records = stock["check_stock_diagnostics"](raw)
        prefix, marker, footer = raw.partition("- V e r i l a t i o n")
        require(bool(marker) and marker not in footer and prefix.count(included_wsu) == 1
                and prefix.count(included_core) == 1 and prefix.count(hierarchy) == 5,
                "wrong actual private stock warning context")
        rs["no_diagnostics"](marker + footer)
        prefix = prefix.replace(str(ROOT) + "/", "repository/")
        prefix = prefix.replace(included_wsu, f"generated/{LOWER_ROLE}/" + wsu.name)
        prefix = prefix.replace(included_core, f"generated/{ROUTE_ROLE}/" + core.name)
        prefix = prefix.replace(hierarchy, "In instance 'root-board.u_dut.")
        blocks = re.split(r"(?m)(?=^%Warning-)", prefix)
        digests = tuple(sha(("\n".join(line.strip() for line in item.strip().splitlines()) + "\n").encode())
                        for item in blocks if item.strip())
        require(len(records) == 11 and digests == WARNING_BLOCKS, "unlisted full-body diagnostic")
        return records

    def reject(raw):
        return [*stock["reject_stock_controls"](check, raw), *p105["parse_controls"](check, {
            "other_shared_include": raw.replace(included_wsu, str(wsu.with_name("foreign.sv")), 1),
            "wrong_core_line": raw.replace(included_core + ":", included_core + ":0", 1),
            "wrong_board_hierarchy": raw.replace(hierarchy, f"In instance '{TOP}.foreign.", 1),
            "changed_macro_continuation": raw.replace("ram[waddr]", "ram[foreign]", 1),
        })]

    return check, reject


def opened_inputs(p105, raw, argv, pins, generated, tool_paths, rs, proof):
    # Unlike P106 (nine generated HDL opens), this exact composition uses
    # fourteen. Do not weaken committed-input classification to get there.
    lines = raw.splitlines()
    require([line for line in lines if line.startswith("C ")] == ['C "' + " ".join(map(str, argv)) + '"'],
            "different actual Verilator command or explicit input order")
    tool_roles = {tool_paths["verilator/" + name].resolve(strict=True): ("verilator/" + name, digest)
                  for name, digest in rs["VERILATOR_OPENED"].items()}
    require(len(generated) == 14 and not generated.keys() & tool_roles.keys(),
            "aliased or missing active generated roles")
    found, stamps, counts = {}, {}, {"git": 0, "generated": 0, "tool": 0}
    for line in lines:
        if not re.match(r"^S\b", line):
            continue
        row = shlex.split(line)
        require(len(row) == 9 and row[0] == "S" and all(field.isascii() and field.isdecimal()
                for field in row[1:7]), "malformed actual frontend open")
        path = Path(row[-1])
        require(str(path) == row[-1], "noncanonical opened input name")
        if path.is_relative_to(ROOT):
            rel = path.relative_to(ROOT).as_posix()
            require(rel in pins and path.suffix in (".sv", ".vh"), "unbound tracked open")
            role, stamp, kind = "repository/" + rel, pins[rel], "git"
        elif path in generated:
            role, stamp = generated[path]
            kind = "generated"
        else:
            require(path in tool_roles, "unbound tool open")
            role, stamp = tool_roles[path]
            kind = "tool"
        require(role not in found and p105["canonical"](path).stat().st_size == int(row[1])
                and p105["digest"](path) == stamp, "duplicate or changed actually opened file")
        found[role], stamps[role] = path, stamp
        counts[kind] += 1
    require(len(found) == proof["opened_count"] and counts == proof["role_counts"]
            and {label for label, _ in generated.values()} <= set(found)
            and p105["ledger"](stamps) == proof["opened_ledger"], "incomplete actual open source ledger")
    return found, stamps


def frontend_controls(p105, parse, raw, cpp):
    command = next(line for line in raw.splitlines(keepends=True) if line.startswith("C "))
    first = next(line for line in raw.splitlines(keepends=True) if line.startswith("S "))
    changed_size = re.sub(r"^S( +)[0-9]+",
                          lambda m: "S" + m[1] + str(int(shlex.split(first)[1]) + 1), first, count=1)
    commands = {
        "different_top": command.replace("--top-module " + TOP, "--top-module foreign", 1),
        "old_driver": command.replace(cpp.name, "foreign.cpp", 1),
        "disabled_assertions": command.replace(" --assert ", " ", 1),
        "dropped_assertions_define": command.replace(" -DASSERTIONS ", " ", 1),
        "foreign_warning_waiver": command.replace("-Wno-fatal", "-Wno-fatal -Wno-WIDTH", 1),
        "old_bar_store": command.replace("VX_bar_unit_reserved_discard.sv", "VX_bar_unit.sv", 1),
        "foreign_wsu": command.replace(WSU_NAME, "foreign.sv", 1),
        "altered_include_path": command.replace(" -Wall ", " -Wall -I/foreign ", 1),
    }
    require(all(text != command for text in commands.values()) and changed_size != first,
            "unexercised actual-open counterfactual")
    return p105["parse_controls"](parse, {
        **{key: raw.replace(command, data, 1) for key, data in commands.items()},
        "duplicate_command": raw + command, "duplicate_open": raw + first,
        "omitted_open": raw.replace(first, "", 1), "different_file_size": raw.replace(first, changed_size, 1),
    })


def dependency_roles(p105, raw, kind, cpp, tool_paths, obj, rs, direct):
    if kind in ("driver", "unity"):
        return p105["compiler_roles"](raw, kind, cpp, DRIVER_ROLE, TOP, obj, tool_paths, rs, direct)
    prefix = "verilator/share/verilator/include/"
    runtime = {str(path): role for role, path in tool_paths.items()
               if role.startswith(prefix) and path.suffix in (".cpp", ".h")}
    words = shlex.split(raw.replace("\\\n", " "))
    require(words[:1] == [kind + ".o:"] and len(set(words[1:])) == len(words[1:])
            and all(name in runtime for name in words[1:]), "unbound runtime compiler prerequisites")
    roles = [runtime[name] for name in words[1:]]
    require(roles and roles[0] == prefix + kind + ".cpp"
            and len(roles) == direct["dep_count"][kind]
            and sha(("\n".join(roles) + "\n").encode("ascii")) == direct["normalized_deps"][kind],
            "runtime dependency order changed")
    return roles, {role: p105["canonical"](tool_paths[role]) for role in roles}


def compile_actions(raw, cxx, names):
    objects, links = [], []
    for line in raw.splitlines():
        if not line.startswith(str(cxx) + " "):
            continue
        argv = shlex.split(line)
        require(argv.count("-o") == 1 and argv.index("-o") < len(argv) - 1,
                "g++ command without one exact output")
        path = argv[argv.index("-o") + 1]
        if "-c" in argv:
            # Verilator internal support uses OPT_GLOBAL=-Os; user
            # driver and generated model apply measured OPT_FAST/SLOW.
            expect = "-Os" if path in ("verilated.o", "verilated_threads.o") else "-O0"
            require("-MMD" in argv and "-std=c++17" in argv
                    and [arg for arg in argv if re.fullmatch(r"-O(?:[0-9]|s|g|fast|z)", arg)] == [expect],
                    "actual C++ object settings changed")
            objects.append(path)
        else:
            require(path == MODEL and MODEL + "__ALL.a" in argv
                    and all(name + ".o" in argv for name in names if name != MODEL + "__ALL"),
                    "link did not consume all actual compiled prerequisites")
            links.append(path)
    require(len(names) == len(objects) == len(set(objects)) == 4
            and set(objects) == {name + ".o" for name in names} and links == [MODEL],
            "unexpected actual serial compilation/link activity")
    return objects


def compile_native(p105, probe, receipt, tools, tool_paths, rs, cpp, argv, pins, generated, direct):
    canonical, digest, stable = p105["canonical"], p105["digest"], p105["stable_paths"]
    obj = probe.out / "obj"
    model = {tag: canonical(obj / (MODEL + suffix)) for tag, suffix in (
        ("header", ".h"), ("classes", "_classes.mk"), ("makefile", ".mk"), ("verfiles", "__verFiles.dat"),
    )}
    before = stable(model)
    require(before["header"] == direct["header_sha256"]
            and re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", model["classes"].read_bytes()) == [b"0"],
            "changed generated ABI or serial unity profile")
    read = model["verfiles"].read_text(encoding="utf-8")
    check = lambda raw: opened_inputs(p105, raw, argv, pins, generated, tool_paths, rs, direct)
    opened, stamps = check(read)
    receipt.update(actual_opened_sources=stamps, opened_input_ledger_sha256=direct["opened_ledger"],
                   opened_input_role_counts=direct["role_counts"], generated_frontend_sha256=before,
                   rejected_manifest_controls=frontend_controls(p105, check, read, cpp))
    probe.sample(reserve=True)
    verilator, make, cxx, _, _ = tools
    include = verilator.parent.parent / "share/verilator/include"
    strict = (cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-pedantic", "-I" + str(obj),
              "-isystem", include, "-fsyntax-only", cpp)
    require(probe.step("strict-driver", strict, timeout=90) == "", "strict C++17 syntax was not silent")
    build = probe.step("compile", (make, "-j1", "-f", MODEL + ".mk", "OBJCACHE=",
                       "VM_PARALLEL_BUILDS=0", "OPT_FAST=-O0", "OPT_SLOW=-O0",
                       "CXX=" + str(cxx), "LINK=" + str(cxx)), cwd=obj, timeout=280)
    contents = list(obj.iterdir())
    require(all(p.is_file() and not p.is_symlink() and p.suffix not in (".gch", ".pch") for p in contents)
            and stable(model) == before, "model changed or builds used a PCH")
    names = {"driver": cpp.stem, "unity": MODEL + "__ALL",
             "verilated": "verilated", "verilated_threads": "verilated_threads"}
    require({name.stem for name in obj.glob("*.o")} == set(names.values())
            and {name.stem for name in obj.glob("*.d")} == set(names.values()) | {MODEL + "__ver"},
            "unexpected real compiler object or dependency inventory")
    objects = compile_actions(build, cxx, set(names.values()))
    dep_map, watched, raw_digests, controls = {}, {}, {}, {}
    for key, name in names.items():
        dep = canonical(obj / (name + ".d"))
        dep_text = dep.read_text(encoding="utf-8")
        parse = lambda text: dependency_roles(p105, text, key, cpp, tool_paths, obj, rs, direct)
        dep_map[key], participants = parse(dep_text)
        raw_digests[key] = digest(dep)
        watched.update({"dep/" + key + "/" + role: path for role, path in participants.items()})
        controls[key] = p105["parse_controls"](parse, {
            "foreign_prerequisite": dep_text + " foreign.hpp\n",
            "different_object": dep_text.replace(name + ".o:", "foreign.o:", 1),
        })
    binary = canonical(obj / MODEL)
    with binary.open("rb") as f:
        require(f.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "not a native executable")
    model_files = {"obj/" + path.name: canonical(path) for path in contents}
    require(len(model_files) == direct["model_artifact_count"]
            and sha(("\n".join(sorted(model_files)) + "\n").encode("ascii")) == direct["model_inventory_sha256"],
            "changed measured physical model inventory")
    watched.update(model_files)
    watched.update({"opened/" + role: path for role, path in opened.items()})
    watched["binary"] = binary
    receipt.update(native_compiles=list(objects), native_link_count=1, compiler_prerequisite_roles=dep_map,
                   compiler_prerequisite_sha256=raw_digests, rejected_compiler_controls=controls)
    return binary, watched, stable(watched), model_files


def results(p112, mode, raw, direct):
    start = f"PASS {TARGET}_{mode} "
    require(raw.startswith(start) and raw.endswith("\n") and len(raw.splitlines()) == 1,
            f"{mode}: malformed actual native result")
    row = {}
    for value in raw[len(start):-1].split(" "):
        field = COUNTER.fullmatch(value)
        require(field is not None and field[1] not in row, f"{mode}: malformed or duplicate actual result field")
        row[field[1]] = int(field[2])
    p112["prove_distinct_boundaries"](mode, row)
    paid_failure = mode == "upper_b_read_media_error"
    expected = int(paid_failure)
    require(all(row.get(key, -1) == expected for key in ("cancel0", "cancel2", "cancel_w0", "cancel_w2"))
            and (all(row.get(key, 0) > 0 for key in ("cancel_hold0", "cancel_hold2")) if paid_failure
                 else not any(row.get(key, -1) for key in ("cancel_hold0", "cancel_hold2"))),
            f"{mode}: original group failure/payment or unrelated-case isolation mismatch")
    sealed = direct["modes"][mode]
    require(row == sealed["counts"] and row["checks"] > 0 and row["cycles"] > 0
            and sha(raw.encode("utf-8")) == sealed["stdout_sha256"], f"{mode}: exact raw native receipt changed")
    return row


def retained_archive(probe, p105, members):
    # Bound additional retention by the same sampled reserve, including
    # each archive step. Verify bytes by reading every member back.
    stamps = p105["stable_paths"](members)
    archive = probe.out / "native-objects.tar.gz"
    with tarfile.open(archive, "x:gz", compresslevel=1) as writer:
        for role, path in sorted(members.items()):
            writer.add(path, arcname=role, recursive=False)
            probe.sample()
    seen = {}
    with tarfile.open(archive, "r:gz") as reader:
        for item in reader:
            require(item.isfile() and item.name in stamps and item.name not in seen, "unexpected archive item")
            with reader.extractfile(item) as entry:
                seen[item.name] = hashlib.file_digest(entry, "sha256").hexdigest()
    require(seen == stamps and p105["stable_paths"](members) == stamps, "retained artifact not byte equal")
    return archive, stamps


def sealed():
    d = DIRECT
    require(isinstance(d, dict), "fresh exact P120 mounted evidence has not been sealed")
    digests = ("driver_generator_sha256", "cpp_sha256", "cpp_receipt_sha256", "source_ledger",
               "ordered_hdl_sha256", "opened_ledger", "header_sha256", "model_inventory_sha256",
               "binary_sha256", "actual_verfiles_sha256", "direct_archive_sha256", "direct_exit_ledger_sha256",
               "direct_archive_members_sha256", "direct_archive_manifest_sha256", "compile_log_sha256")
    require(all(HEX.fullmatch(d.get(key, "")) for key in digests)
            and all(OID.fullmatch(d.get(key, "")) for key in ("source", "tree", "parent"))
            and d["parent"] == PARENT and d["explicit_hdl"] == 59 and d["opened_count"] == 196
            and d["role_counts"] == {"git": 179, "generated": 14, "tool": 3}
            and d["warning_blocks"] == list(WARNING_BLOCKS) and tuple(d["modes"]) == tuple(MODES)
            and 0 < d["model_artifact_count"] < d["direct_archive_member_count"]
            and d["min_sampled_free_bytes"] >= POLL[2]
            and 0 < d["max_sampled_logical_bytes"] <= NATIVE_CAP
            and set(d["overlay_blobs"]) == set(STATIC_NEW_PINS) | {DRIVER_GENERATOR}
            and all(OID.fullmatch(oid) for oid in d["overlay_blobs"].values())
            and d["normalized_deps"].keys() == d["direct_deps"].keys() == d["dep_count"].keys()
                == {"driver", "unity", "verilated", "verilated_threads"}
            and all(HEX.fullmatch(stamp) for table in ("normalized_deps", "direct_deps")
                    for stamp in d[table].values()), "unsealed or inconsistent exact mounted reference")
    require(all(row["exit_code"] == 0 and row["argv"] == list(MODES[mode])
                and HEX.fullmatch(row["stdout_sha256"]) and row["counts"]["checks"] > 0
                and row["counts"]["cycles"] > 0 for mode, row in d["modes"].items())
            and sum(row["counts"]["checks"] for row in d["modes"].values()) == d["native_checks"],
            "incomplete recorded mounted cases")
    return d


def verify(args, out, receipt, phase, direct):
    p112, p106, p105 = load_workflow()
    policies, pins, files, source_sha = source_inventory(p112, p106, p105, direct)
    p103, _, host, stock, rs = policies
    tools, tool_paths, tool_sha = configured_tools(rs, args, p105)
    # Same baseline free-space reserves; use an explicit separately measured
    # P120 O0 artifact cap in this private policy instance only.
    rs["CAP"] = NATIVE_CAP
    receipt.update(
        source_sha256=source_sha, source_ledger_sha256=direct["source_ledger"], tool_sha256=tool_sha,
        toolchain_policy_sha256=OLD_SHA, verilator_version=rs["VERILATOR_VERSION"],
        stock_config_flags=list(stock["CONFIG_FLAGS"]), configured_header_sha256=stock["CONFIGURED_HEADER_SHA256"],
        warning_policy={"count": 11, "blocks": list(WARNING_BLOCKS), "steps": ["lint", "translate"]},
        storage={"free_floor_bytes": rs["FLOOR"], "required_initial_free_bytes": rs["START"],
                 "sampled_abort_bytes": rs["ABORT"], "artifact_cap_bytes": rs["CAP"],
                 "sample_interval_seconds": rs["POLL_SECONDS"]},
        native_make_controls=["-j1", "OBJCACHE=", "VM_PARALLEL_BUILDS=0", "OPT_FAST=-O0", "OPT_SLOW=-O0"],
    )
    probe, plan = child_probe(p112, p106, p105, p103, out, rs, receipt, phase)
    verilator, _, _, git, python = tools
    probe.env["VERILATOR_ROOT"] = str(verilator.parent.parent / "share/verilator")
    actual_head = p103["clean_head"](probe, git, "before")
    tracked = probe.step("git-tracked", (git, "--no-optional-locks", "-C", ROOT, "ls-files",
                        "--error-unmatch", "--", *sorted(files)), timeout=15).splitlines()
    require(len(tracked) == len(set(tracked)) == len(files) and set(tracked) == set(files), "untracked source role")
    index = checked_index(probe, git, files, "before")
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) ==
            rs["VERILATOR_VERSION"] + "\n", "wrong actual Verilator release")
    project = host["Project"](probe, python)
    hdl, includes, cpp, opened_generated, wsu, core = prepare(p112, p106, p105, project, pins, policies, direct)
    all_generated = project.generated_ledger()
    ordered = manifest_row(hdl, out, pins, all_generated)
    require(sha("".join(f"{k}\t{stamp}\n" for k, stamp in ordered.items()).encode()) ==
            direct["ordered_hdl_sha256"], "different explicit HDL roles or source order")
    active = {p: (p.relative_to(out).as_posix(), all_generated[p.relative_to(out).as_posix()])
              for p in opened_generated}
    lint, translate = p105["native_commands"](rs, stock, hdl, includes, cpp, TOP, False)
    include_roles = [p.relative_to(ROOT if p.is_relative_to(ROOT) else out).as_posix() for p in includes]
    receipt.update(checkout_head=actual_head, tracked_blobs=index, generated_source_sha256=all_generated,
                   source_binding={"ordered_hdl": list(ordered), "ordered_includes": include_roles,
                                   "fixture": DRIVER_ROLE, "hdl_top": TOP, "cpp_standard": "c++17"},
                   rejected_warning_controls={})
    check, reject = diagnostics(stock, p105, rs, wsu, core)
    for label, command, limit in (("lint", lint, 90), ("translate", translate, 100)):
        raw = probe.step(label, (verilator, *command), timeout=limit, stock_policy=check)
        receipt["rejected_warning_controls"][label] = reject(raw)
    binary, watched, before, model_files = compile_native(
        p105, probe, receipt, tools, tool_paths, rs, cpp, translate, pins, active, direct
    )

    for mode, argv in MODES.items():
        label = "simulate-" + mode.replace("_", "-")
        require(p105["digest"](binary) == before["binary"], "different executable before simulation")
        raw = probe.step(label, (binary, *argv), timeout=75)
        counts = results(p112, mode, raw, direct)
        negative = p105["parse_controls"](lambda text: results(p112, mode, text, direct), {
            "repeated_pass": raw + raw, "foreign_counter": raw[:-1] + " unrelated=1\n",
            "fictitious_first_role_cancel": raw.replace(f" cancel0={counts['cancel0']}",
                                                        f" cancel0={1 - counts['cancel0']}", 1),
        })
        require(p105["digest"](binary) == before["binary"], "different executable after simulation")
        receipt["modes"][mode] = {"argv": list(argv), "counts": counts,
                                   "binary_sha256": before["binary"], "rejected_result_controls": negative,
                                   "stdout_sha256": probe.steps[label]["log_sha256"]}
    require(tuple(receipt["modes"]) == tuple(MODES)
            and p103["clean_head"](probe, git, "after") == actual_head
            and checked_index(probe, git, files, "after") == index, "changed checkout or incomplete mode set")

    phase[0] = "postflight"
    project.postflight()
    members = {**model_files, **{role: p105["canonical"](out / role) for role in all_generated}}
    archive, archived = retained_archive(probe, p105, members)
    require(len(archived) == direct["model_artifact_count"] + PROFILE_ARTIFACTS[3],
            "incomplete named model and generated artifact inventory")
    require(tuple(probe.steps) == plan and probe.call_index == len(plan)
            and p105["stable_paths"](files) == source_sha and rs["fingerprints"](tool_paths) == tool_sha
            and p105["stable_paths"](watched) == before and project.generated_ledger() == all_generated
            and all(p105["digest"](out / row["log"]) == row["log_sha256"] for row in probe.steps.values()),
            "changed bound source, generated role, tool, or executed model")
    total = sum(entry["counts"]["checks"] for entry in receipt["modes"].values())
    require(total == direct["native_checks"], "different mounted check total")
    receipt.update(assertions_enabled=True, native_checks=total, binary_sha256=before["binary"],
                   native_archive=archive.name, native_archive_sha256=p105["digest"](archive),
                   archived_objects_and_generated_sources=archived)
    probe.sample()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    phase, out = ["preflight"], None
    receipt = {
        "schema_version": 1, "target": "wave16-dxa-stock-failure-discard",
        "scope": "Private stock failure finalization only; no same-failed group/source reuse or hardware claim.",
        "steps": {}, "modes": {}, "outcome": "fail", "separate_unit_and_causal_control_checks_counted": False,
    }
    try:
        direct = sealed()
        target = args.out_dir.resolve()
        require(target == args.out_dir.absolute() and SAFE.fullmatch(str(target))
                and not target.is_relative_to(ROOT), "requires an out-of-checkout canonical output directory")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "requires a fresh empty output directory")
        out = target
        receipt["bound_direct"] = direct
        verify(args, out, receipt, phase, direct)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError,
            tarfile.TarError) as exc:
        receipt["failure"] = {"phase": phase[0], "reason": str(exc), "code": getattr(exc, "code", "unqualified")}
        print(f"P120 stock failure discard [{phase[0]}]: {exc}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    if out is not None:
        with (out / "summary.json").open("x", encoding="utf-8") as fh:
            fh.write(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    print(f"P120 stock failure discard {receipt['outcome'].upper()}")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
