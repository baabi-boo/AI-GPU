#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rebuild the optional paired RS source-readback gate and its isolated auditor."""
from __future__ import annotations

import argparse
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
DV = Path("hw/dv/hbm_de")
TARGET = "hbm3e_axi_banked_guarded_rs_span_u64_audited_fill_pair_top"
TOP, PRODUCT = "tb_" + TARGET, "VX_" + TARGET + ".sv"
UNIT_TOP = "VX_dxa_v2_guarded_resident_upload_verify"
LEAF = Path("hw/rtl/dxa/v2") / (UNIT_TOP + ".sv")
UNIT_DRIVER = DV / "tb_dxa_v2_guarded_resident_upload_verify.cpp"
RUNNER = DV / ("run_" + TARGET + ".py")
P104 = DV / "run_hbm3e_axi_banked_guarded_rs_span_u64_fill_pair_top.py"
P104_SHA = "13aa79e2486cd8a9eb2860b4c3d18eadbaf0c21687f4292d4464decbdf9611dc"
PRODUCT_GENERATOR = Path("hw/scripts/derive_p111_audited_fill_pair.py")
BOARD_GENERATOR = DV / "derive_p111_audited_board.py"
CPP_GENERATOR = DV / "derive_p111_audited_fill_cpp.py"
NEW_PINS = {
    LEAF.as_posix(): "a23b567e3d9933a0e4bc7f3a4dfc7488bf648a2c5ed951decbb1163d0e6c0c92",
    UNIT_DRIVER.as_posix(): "9fe436ee29a38bc2acc2ac562a61516408dd26e37b4bf6b98d5d1da346b97280",
    PRODUCT_GENERATOR.as_posix(): "ded83ae372683ebfbb3b43732044d78bf09d560641444d95c66d35224a2f35c2",
    BOARD_GENERATOR.as_posix(): "267ffbd118c3ed75c995f95c4c92408156623ab4a46a17580232a2a31941ab9c",
    CPP_GENERATOR.as_posix(): "42d6246151a81d77a9b0cb72852683edb02a0424a86d09e7d0583fb3063d7ad7",
}
RENDERED = {
    PRODUCT: "038c49f8ce7949d777e5b169b802dc7373c608366128adfdf8caafa64992da5c",
    TOP + ".sv": "bd0fef2e291b5c07388196272f45a91b91f556eb8706fb947fcbb4faacec16d2",
    TOP + ".cpp": "e1fda3c26f5ab399933dc39be5dc7d54cd93612710c311188068c22d2083b82e",
    "product-manifest.json": "1ba0009b5715689a9f1f6604738ad10875bb90d23fe4d6d2002ac3a429955d22",
    "board-manifest.json": "705fba9f09b0824c369445738d6beb0a84efb93d103f14540b9de736025f7384",
    "driver-manifest.json": "2b48c1116b63fc5a9fde04e7d48f7170546e629542716d5fc47d75b97b4ee4a5",
}
SOURCE_LEDGER_SHA256 = "26b127345e11f14345ae69ace5ca6e844f7a80dbea93fd00c8ac240685b3b0cd"
# Independent direct artifacts are provenance, never runtime inputs.
DIRECT = {
    "archive": "addf0e6f595fa3f48c967bb9d5c650d00e25f18c08e88f6ca2a32bf803c2e88c",
    "archive_entries": 29,
    "binary": "a5ddbf4dbf2929f9e67562736525c93ac3a7a5c0e651d03b1b24dcafb17b9776",
    "verfiles": "35f925577c9498ff3e1c078624d1bee750a16038cc8ce8a5913647b1f8039d2a",
    "frontend": {"lint":"8981d885014427c0f5bf21d9224b7bb3866d3be9235161c07ef8e8d20d2372f4","translate":"eb82e5a0acc24fa581d3ae1d62d454abdf85920dbe738cc8c97890f99ab45452"},
    "compile": "76398c85ff53d765ff73fcd36e6686f3684b56a4dddbf53ddd0a581d423076fb",
    "classes": "9d215e29cc672d7e0738b01e71ce27f13174e27d2463a35c2e1a6903bbf91b24",
    "deps": {"driver":"4f65c4fa57f7e914ed2cd1a3eb6db52b18d5703fd2fb830481220ca0153544d9","unity":"92c0fd7829b90ac72468d21f4cdd94556bc67cc6c0e5009c5fcbc0c4e179fe02"},
    "opened_ledger": "c77e4eb5854cbd9b4c6e7365172688b29a76cc76d3519a48dd666d8822c91512",
    "normalized_deps": {"driver":"75803b5e8724a85c385906c6b0be0d7f39e809a6695e05b436c2b44fd1b19bde","unity":"3f24c8a6926f5a2698a84e6b13a31178db3e91a39ab6ff06b68ac6622b7dac5a"},
    "dep_count": {"driver":8,"unity":20},
    "cases": {
        "mounted": {
            "sha256": "83fa7342864bdf5f889b1e6286c162c64d9912f7d3c730b53c9cb02602f30b8d",
            "counts": {
                "checks": 28977, "cycles": 786, "mounts": 1,
                "simultaneous_arm": 1, "arm_a": 2, "arm_b": 1,
                "aw_a": 1, "aw_b": 1, "same_id_aw_hold": 11,
                "w_a": 2, "w_b": 2, "b_a": 1,
                "b_b": 1, "b_hold_a": 11, "b_hold_b": 144,
                "capture_a": 2, "capture_b": 2, "c0_req_a": 2,
                "c0_req_b": 2, "c0_rsp_a": 2, "c0_rsp_b": 2,
                "clean_a": 2, "clean_b": 2, "phy_hold_a0": 7,
                "phy_hold_a1": 9, "phy_hold_b0": 158, "phy_hold_b1": 9,
                "loan_a": 1, "loan_b": 1, "loan_hold_a": 8,
                "loan_hold_b": 9, "a_offer_during_b_lower": 8, "b_loan_with_a": 1,
                "release_take_a": 1, "release_take_b": 1, "release_a": 1,
                "release_b": 1, "release_b_with_a": 1, "release_a_with_b_parked": 0,
                "parked_hold": 0, "b_mask": 0, "b_prefix": 0,
                "scalar_b_a": 1, "scalar_b_b": 1, "span_denials": 404,
                "read_while_b_held": 4, "audit_cmd_a": 1, "audit_cmd_b": 1,
                "audit_pre_b_a": 11, "audit_pre_b_b": 144, "audit_rsp_a": 1,
                "audit_rsp_b": 1, "audit_issued_a": 3, "audit_issued_b": 3,
                "audit_paid_a": 3, "audit_paid_b": 3, "audit_mask_a": 3,
                "audit_mask_b": 3, "audit_prefix_a": 128, "audit_prefix_b": 128,
                "audit_status_a": 0, "audit_status_b": 0, "audit_hold_a": 8,
                "audit_hold_b": 8, "audit_a_with_peer_phy": 16, "audit_phy_reads": 4,
                "audit_parked_b": 0, "mismatched_write_backing": 0, "phy_reads": 8,
                "phy_writes": 4, "phy_write_paid": 4, "phy_errors": 0,
                "ref0": 16, "ref1": 16, "ref2": 16,
                "ref3": 16,
            },
        },
        "upper_b_audit_mismatch": {
            "sha256": "6594ba65a2d23df5ab379cb833fd6d8c607be30ddd86939612182f0c36947bb5",
            "counts": {
                "checks": 29226, "cycles": 792, "mounts": 1,
                "simultaneous_arm": 1, "arm_a": 1, "arm_b": 1,
                "aw_a": 1, "aw_b": 1, "same_id_aw_hold": 11,
                "w_a": 2, "w_b": 2, "b_a": 1,
                "b_b": 1, "b_hold_a": 11, "b_hold_b": 144,
                "capture_a": 2, "capture_b": 2, "c0_req_a": 2,
                "c0_req_b": 2, "c0_rsp_a": 2, "c0_rsp_b": 2,
                "clean_a": 2, "clean_b": 2, "phy_hold_a0": 7,
                "phy_hold_a1": 9, "phy_hold_b0": 158, "phy_hold_b1": 9,
                "loan_a": 1, "loan_b": 0, "loan_hold_a": 8,
                "loan_hold_b": 0, "a_offer_during_b_lower": 8, "b_loan_with_a": 0,
                "release_take_a": 1, "release_take_b": 0, "release_a": 1,
                "release_b": 0, "release_b_with_a": 0, "release_a_with_b_parked": 1,
                "parked_hold": 22, "b_mask": 3, "b_prefix": 128,
                "scalar_b_a": 1, "scalar_b_b": 1, "span_denials": 410,
                "read_while_b_held": 4, "audit_cmd_a": 1, "audit_cmd_b": 1,
                "audit_pre_b_a": 11, "audit_pre_b_b": 144, "audit_rsp_a": 1,
                "audit_rsp_b": 1, "audit_issued_a": 3, "audit_issued_b": 3,
                "audit_paid_a": 3, "audit_paid_b": 3, "audit_mask_a": 3,
                "audit_mask_b": 1, "audit_prefix_a": 128, "audit_prefix_b": 64,
                "audit_status_a": 0, "audit_status_b": 3, "audit_hold_a": 8,
                "audit_hold_b": 8, "audit_a_with_peer_phy": 16, "audit_phy_reads": 4,
                "audit_parked_b": 1, "mismatched_write_backing": 1, "phy_reads": 8,
                "phy_writes": 4, "phy_write_paid": 4, "phy_errors": 0,
                "ref0": 16, "ref1": 16, "ref2": 16,
                "ref3": 16,
            },
        },
        "upper_b_audit_read_media_error": {
            "sha256": "99b1e8d30c011beacb60a4a57d736b8f41047386a854cb5cd8994aa69c925229",
            "counts": {
                "checks": 27888, "cycles": 753, "mounts": 1,
                "simultaneous_arm": 1, "arm_a": 1, "arm_b": 1,
                "aw_a": 1, "aw_b": 1, "same_id_aw_hold": 11,
                "w_a": 2, "w_b": 2, "b_a": 1,
                "b_b": 1, "b_hold_a": 11, "b_hold_b": 144,
                "capture_a": 2, "capture_b": 2, "c0_req_a": 2,
                "c0_req_b": 2, "c0_rsp_a": 2, "c0_rsp_b": 2,
                "clean_a": 2, "clean_b": 2, "phy_hold_a0": 7,
                "phy_hold_a1": 9, "phy_hold_b0": 158, "phy_hold_b1": 9,
                "loan_a": 1, "loan_b": 0, "loan_hold_a": 8,
                "loan_hold_b": 0, "a_offer_during_b_lower": 8, "b_loan_with_a": 0,
                "release_take_a": 1, "release_take_b": 0, "release_a": 1,
                "release_b": 0, "release_b_with_a": 0, "release_a_with_b_parked": 1,
                "parked_hold": 22, "b_mask": 3, "b_prefix": 128,
                "scalar_b_a": 1, "scalar_b_b": 1, "span_denials": 371,
                "read_while_b_held": 4, "audit_cmd_a": 1, "audit_cmd_b": 1,
                "audit_pre_b_a": 11, "audit_pre_b_b": 144, "audit_rsp_a": 1,
                "audit_rsp_b": 1, "audit_issued_a": 3, "audit_issued_b": 3,
                "audit_paid_a": 3, "audit_paid_b": 3, "audit_mask_a": 3,
                "audit_mask_b": 1, "audit_prefix_a": 128, "audit_prefix_b": 64,
                "audit_status_a": 0, "audit_status_b": 1, "audit_hold_a": 8,
                "audit_hold_b": 8, "audit_a_with_peer_phy": 16, "audit_phy_reads": 4,
                "audit_parked_b": 1, "mismatched_write_backing": 0, "phy_reads": 8,
                "phy_writes": 4, "phy_write_paid": 4, "phy_errors": 1,
                "ref0": 15, "ref1": 15, "ref2": 15,
                "ref3": 15,
            },
        },
        "upper_b_write_media_error": {
            "sha256": "dc8771d48d0075aeda6f1a80150ca4a0fb5f93365eaa15e5efb9aa0c39de6074",
            "counts": {
                "checks": 24692, "cycles": 663, "mounts": 1,
                "simultaneous_arm": 1, "arm_a": 1, "arm_b": 1,
                "aw_a": 1, "aw_b": 1, "same_id_aw_hold": 11,
                "w_a": 2, "w_b": 2, "b_a": 1,
                "b_b": 1, "b_hold_a": 11, "b_hold_b": 144,
                "capture_a": 2, "capture_b": 2, "c0_req_a": 2,
                "c0_req_b": 2, "c0_rsp_a": 2, "c0_rsp_b": 2,
                "clean_a": 2, "clean_b": 1, "phy_hold_a0": 7,
                "phy_hold_a1": 9, "phy_hold_b0": 137, "phy_hold_b1": 9,
                "loan_a": 1, "loan_b": 0, "loan_hold_a": 8,
                "loan_hold_b": 0, "a_offer_during_b_lower": 8, "b_loan_with_a": 0,
                "release_take_a": 1, "release_take_b": 0, "release_a": 1,
                "release_b": 0, "release_b_with_a": 0, "release_a_with_b_parked": 1,
                "parked_hold": 22, "b_mask": 1, "b_prefix": 64,
                "scalar_b_a": 0, "scalar_b_b": 0, "span_denials": 281,
                "read_while_b_held": 4, "audit_cmd_a": 1, "audit_cmd_b": 0,
                "audit_pre_b_a": 11, "audit_pre_b_b": 144, "audit_rsp_a": 1,
                "audit_rsp_b": 0, "audit_issued_a": 3, "audit_issued_b": 0,
                "audit_paid_a": 3, "audit_paid_b": 0, "audit_mask_a": 3,
                "audit_mask_b": 0, "audit_prefix_a": 128, "audit_prefix_b": 0,
                "audit_status_a": 0, "audit_status_b": 0, "audit_hold_a": 8,
                "audit_hold_b": 0, "audit_a_with_peer_phy": 16, "audit_phy_reads": 2,
                "audit_parked_b": 0, "mismatched_write_backing": 0, "phy_reads": 6,
                "phy_writes": 4, "phy_write_paid": 3, "phy_errors": 1,
                "ref0": 13, "ref1": 13, "ref2": 13,
                "ref3": 13,
            },
        },
        "wrong_first": {
            "sha256": "9d78d0c06bdbd071a4f95db7c1deaea43b565e58d1f6ed18d864d7bfc7650763",
            "counts": {
                "checks": 2528, "cycles": 64, "mounts": 1,
                "simultaneous_arm": 0, "arm_a": 0, "arm_b": 0,
                "aw_a": 0, "aw_b": 0, "same_id_aw_hold": 0,
                "w_a": 0, "w_b": 0, "b_a": 0,
                "b_b": 0, "b_hold_a": 0, "b_hold_b": 0,
                "capture_a": 0, "capture_b": 0, "c0_req_a": 0,
                "c0_req_b": 0, "c0_rsp_a": 0, "c0_rsp_b": 0,
                "clean_a": 0, "clean_b": 0, "phy_hold_a0": 0,
                "phy_hold_a1": 0, "phy_hold_b0": 0, "phy_hold_b1": 0,
                "loan_a": 0, "loan_b": 0, "loan_hold_a": 0,
                "loan_hold_b": 0, "a_offer_during_b_lower": 0, "b_loan_with_a": 0,
                "release_take_a": 0, "release_take_b": 0, "release_a": 0,
                "release_b": 0, "release_b_with_a": 0, "release_a_with_b_parked": 0,
                "parked_hold": 0, "b_mask": 0, "b_prefix": 0,
                "scalar_b_a": 0, "scalar_b_b": 0, "span_denials": 0,
                "read_while_b_held": 0, "audit_cmd_a": 0, "audit_cmd_b": 0,
                "audit_pre_b_a": 0, "audit_pre_b_b": 0, "audit_rsp_a": 0,
                "audit_rsp_b": 0, "audit_issued_a": 0, "audit_issued_b": 0,
                "audit_paid_a": 0, "audit_paid_b": 0, "audit_mask_a": 0,
                "audit_mask_b": 0, "audit_prefix_a": 0, "audit_prefix_b": 0,
                "audit_status_a": 0, "audit_status_b": 0, "audit_hold_a": 0,
                "audit_hold_b": 0, "audit_a_with_peer_phy": 0, "audit_phy_reads": 0,
                "audit_parked_b": 0, "mismatched_write_backing": 0, "phy_reads": 0,
                "phy_writes": 0, "phy_write_paid": 0, "phy_errors": 0,
                "ref0": 1, "ref1": 1, "ref2": 1,
                "ref3": 1,
            },
        },
    },
    "source": "1b9f868ab1be420bdb850d33bc19fa556b246a5c",
    "tree": "d1e34b2cd4b909708f9c2e0585870b058f29b3c6",
    "parent": "e42ba4d7d26fe0f0946bf2c9d6052b93c6ee42c4",
    "verified_summary": "8881077627373b02934cc47e9ab4a1980df44392a42499df24473efcee27ebd9",
}
UNIT_DIRECT = {
    "archive": "6bc04b110ef88b82207011f21c42d70f31de0963354a5c6fd85aedb04779126b",
    "archive_entries": 25,
    "binary": "7be1bb1481030d53d3e9977ed00a26ef345a1799c6d12ed65f4d99fd36cb19f5",
    "verfiles": "629039c9d9d9ae33f944e16d9be3629c1005baa740830eb3a9dff1be5f1f852b",
    "frontend": {"lint":"3db9b61614ce87184c48effbe823313de6bdfc1201f351dddd4ac4584f201035","translate":"0645b8acb3a2ea342775604d6289a0209fa2e15794bddf43a054758ddcb6946b"},
    "compile": "4947c6747350f33c410300329197f1272362c0d09222fadf19e3d56da371aa5b",
    "classes": "a187ee02ffe1e5378526df83e8dc3d66c33a55a9d6a721334a4c287b11ea038f",
    "deps": {"driver":"6acfcf2c2011edadff057a88a56c74a716d5c1e0f0b8e9edb3dbb8733ace7bde","unity":"df1323e1a72198bfce147f3ed389b58688559397eab599755dbe1e05bda71d77"},
    "opened_ledger": "e3a8fbb8e2acc0c125f0fec0d69351a485fa342d8cb561b21bc5f8a6cdaa82c0",
    "normalized_deps": {"driver":"b6c6f686ba2da5da7a48ef865969f5e0a3dcfe4c2e4fd1a549a55bb1b180e25c","unity":"43a3e9028a5557dcc5069bf919dfb041564ede418e32777e6309c05514234d19"},
    "dep_count": {"driver":7,"unity":16},
    "cases": {
        "full": {
            "sha256": "f2ab43691ccc5bb1300dff3ff48402e1b19c81e5f2fdcd946fb70293daababdd",
            "counts": {
                "checks": 441, "cycles": 233, "cases": 6,
                "arms": 12, "c0_writes": 25, "commands": 12,
                "reads": 23, "returns": 23, "reports": 12,
                "releases": 2,
            },
        },
        "early_held_head": {
            "sha256": "25471f1ed4277ebfc810f6e232d584cf2904247dd3dbb08e9789a6650c106831",
            "counts": {
                "checks": 38, "cycles": 20, "cases": 1,
                "arms": 1, "c0_writes": 2, "commands": 1,
                "reads": 1, "returns": 0, "reports": 0,
                "releases": 0,
            },
        },
        "raw_gates": {
            "sha256": "efd46a1a04006418c1d797565474c1e3ee5ab919e498624318351b0fce829e31",
            "counts": {
                "checks": 31, "cycles": 29, "cases": 2,
                "arms": 2, "c0_writes": 3, "commands": 0,
                "reads": 0, "returns": 0, "reports": 0,
                "releases": 0,
            },
        },
        "stale_epoch": {
            "sha256": "6af4f2d9401fb06ff0941f02f8f067f85ada243bc3b2f7691f6d5b39ad9574df",
            "counts": {
                "checks": 57, "cycles": 37, "cases": 1,
                "arms": 2, "c0_writes": 4, "commands": 1,
                "reads": 2, "returns": 2, "reports": 1,
                "releases": 1,
            },
        },
    },
    "verified_summary": "e68849e013fb35ad47caa4d9282308f75871c99d906354fbff590d0467fa5aba",
}
MOUNTED_MODES = (
    "mounted", "upper_b_audit_mismatch", "upper_b_audit_read_media_error", "upper_b_write_media_error", "wrong_first",
)
UNIT_MODES = ("full", "early_held_head", "raw_gates", "stale_epoch")
UNIT_CAP = 32 << 20
MOUNTED_FLAGS = "-std=c++17"
UNIT_FLAGS = "-std=c++17 -O0 -g0"
HEX = re.compile(r"[0-9a-f]{64}")
GIT_HEX = re.compile(r"[0-9a-f]{40}")
TOOL_PATH = re.compile(r"/[A-Za-z0-9_./-]+")
COUNTER = re.compile(r"([a-z][a-z0-9_]*)=(0|[1-9][0-9]*)")


class GateError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def require(condition, code, detail):
    if not condition:
        raise GateError(code, detail)


def canonical(path):
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical_file", str(path))
    return path


def digest(path):
    with canonical(path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def stamp(raw):
    return sha256(raw).hexdigest()


def ledger(pins):
    return stamp("".join(f"{role}\t{value}\n" for role, value in sorted(pins.items())).encode("ascii"))


def fingerprints(paths):
    return {role: digest(path) for role, path in paths.items()}


def load_p104():
    path = canonical(ROOT / P104)
    raw = path.read_bytes()
    require(stamp(raw) == P104_SHA, "old_policy_changed", P104.as_posix())
    policy = {"__file__": str(path), "__name__": "_p111_exact_p104"}
    exec(compile(raw, str(path), "exec", dont_inherit=True), policy)
    require(policy["ROOT"] == ROOT and policy["RUNNER"] == P104, "wrong_policy_checkout", P104.as_posix())
    fill = policy["pinned_policy"](policy["FILL_POLICY"])
    burst = policy["pinned_policy"](policy["BURST_POLICY"])
    return policy, fill, burst


def inventories(p104, fill, burst):
    old, old_paths, old_hashes = p104["source_inventory"](fill, burst)
    require(len(old) == 45 and len(old_paths) == len(old_hashes) == 46
            and old_hashes.get(P104.as_posix()) == P104_SHA and old_hashes.keys().isdisjoint(NEW_PINS),
            "inherited_inventory", TARGET)
    pins = old | {P104.as_posix(): P104_SHA} | NEW_PINS
    require(len(pins) == 51 and ledger(pins) == SOURCE_LEDGER_SHA256 and RUNNER.as_posix() not in pins,
            "source_ledger_changed", TARGET)
    paths = {role: ROOT / role for role in (*pins, RUNNER.as_posix())}
    observed = fingerprints(paths)
    require({role: observed[role] for role in pins} == pins, "source_bytes_changed", TARGET)
    return pins, paths, observed


def mode_step(name, unit=False):
    return ("unit-simulate-" if unit else "simulate-") + name.replace("_", "-")


def step_plan(p104, burst):
    old = p104["step_plan"](burst)
    first, last = old.index("derive-p91-product"), old.index("derive-p104-board") + 1
    require(len(old) == 38 and last - first == 24, "inherited_step_plan", TARGET)
    plan = (*old[:first], *old[first:last], "derive-p111-product", "derive-p111-product-manifest",
            "derive-p111-board", "derive-p111-driver", "lint", "translate", "compile",
            *(mode_step(case) for case in MOUNTED_MODES), "unit-lint", "unit-translate", "unit-compile",
            *(mode_step(case, True) for case in UNIT_MODES), *old[-3:])
    require(len(plan) == len(set(plan)) == 51, "wrong_step_plan", TARGET)
    return plan


def exclusive(path, payload):
    with path.open("xb") as artifact:
        artifact.write(payload)


def prepare(project, p104, fill, burst, pins):
    probe, python = project.probe, project.python
    span, engine, filtr, old_product, old_board = p104["prepare"](project, fill, burst, pins)
    require(len(project.generated) == 16 and len(project.generated_ledger()) == 25,
            "inherited_generation_count", TARGET)

    leaf = ROOT / LEAF
    prod_dir = project.out / "p111-prod"
    prod_dir.mkdir()
    argv = (python, "-B", ROOT / PRODUCT_GENERATOR, "--p104", old_product, "--auditor", leaf, "--emit")
    product = probe.step("derive-p111-product", (*argv, "top"), exact_stdout=RENDERED[PRODUCT])
    report = probe.step("derive-p111-product-manifest", (*argv, "manifest"),
                        exact_stdout=RENDERED["product-manifest.json"])
    require(json.loads(report) == {
        "p104_source_sha256": p104["PRODUCT_SHA256"], "audit_leaf_sha256": pins[LEAF.as_posix()],
        "board_product_sha256": RENDERED[PRODUCT], "inverse_verified": True,
        "scoped_edits": 8, "new_ports": 22, "new_audit_connections": 57,
    }, "audit_product_inverse_changed", PRODUCT)
    exclusive(prod_dir / PRODUCT, product.encode("utf-8"))
    exclusive(prod_dir / "product-manifest.json", report.encode("utf-8"))
    product = project.remember(prod_dir, {key: RENDERED[key] for key in
                             (PRODUCT, "product-manifest.json")})[PRODUCT]

    def fixture(label, generator, ancestry, dirname, filename, manifest, expected, extra=None):
        directory = project.out / dirname
        directory.mkdir()
        argv = (python, "-B", ROOT / generator, *ancestry, directory / filename)
        receipt = probe.step(label, argv, exact_stdout=RENDERED[manifest])
        require(json.loads(receipt) == expected, "fixture_inverse_changed", filename)
        exclusive(directory / manifest, receipt.encode("utf-8"))
        verify = {filename: RENDERED[filename], manifest: RENDERED[manifest]}
        if extra is not None:
            role = extra.as_posix()
            raw = canonical(ROOT / extra).read_bytes()
            require(stamp(raw) == pins[role], "reference_changed", role)
            exclusive(directory / extra.name, raw)
            verify[extra.name] = pins[role]
        return project.remember(directory, verify)[filename]

    board = fixture("derive-p111-board", BOARD_GENERATOR, (old_board, leaf), "p111-board",
                    TOP + ".sv", "board-manifest.json", {
        "old_board_sha256": p104["SV_SHA256"], "audit_leaf_sha256": pins[LEAF.as_posix()],
        "projected_board_sha256": RENDERED[TOP + ".sv"], "inverse": True,
        "edits": 19, "new_audit_pins": 22,
    })
    ref_role = p104["RS_REF"]
    driver = fixture("derive-p111-driver", CPP_GENERATOR, (ROOT / p104["CPP"],), "p111-driver",
                     TOP + ".cpp", "driver-manifest.json", {
        "old": pins[p104["CPP"].as_posix()], "driver": RENDERED[TOP + ".cpp"],
        "inverse": True, "replacement_sites": 36,
    }, ref_role)
    ref = driver.parent / ref_role.name
    require(len(project.generated) == 19 and len(project.generated_ledger()) == 32,
            "generated_inventory_changed", TARGET)
    production = (*(ROOT / role for role in fill["RTL_PREFIX"]), span, engine, ROOT / fill["MOUNTED_U64"],
                  filtr, ROOT / burst["OWNER"], ROOT / p104["PAIR_OWNER"], leaf, product)
    return (*production, board), driver, ref


def case_list(unit):
    return UNIT_MODES if unit else MOUNTED_MODES


def validate_baseline(proof, unit):
    common = {"archive", "archive_entries", "binary", "verfiles", "frontend", "compile", "classes", "deps",
              "opened_ledger", "normalized_deps", "dep_count", "cases", "verified_summary"}
    named = common if unit else common | {"source", "tree", "parent"}
    require(isinstance(proof, dict) and proof.keys() == named
            and list(proof["cases"]) == list(case_list(unit)), "unsealed_native_baseline", TARGET)
    require(type(proof["archive_entries"]) is int and proof["archive_entries"] > 0
            and set(proof["frontend"]) == {"lint", "translate"}
            and set(proof["deps"]) == set(proof["normalized_deps"]) == set(proof["dep_count"]) == {"driver", "unity"},
            "unsealed_native_inventory", TARGET)
    hashes = (*(proof[name] for name in ("archive", "binary", "verfiles", "classes", "compile", "opened_ledger", "verified_summary")),
              *proof["deps"].values(), *proof["normalized_deps"].values(), *proof["frontend"].values())
    require(all(HEX.fullmatch(value) for value in hashes) and all(n > 0 for n in proof["dep_count"].values()),
            "invalid_direct_digest", TARGET)
    if not unit:
        require(all(GIT_HEX.fullmatch(proof[role]) for role in ("source", "tree", "parent"))
                and proof["parent"] == "e42ba4d7d26fe0f0946bf2c9d6052b93c6ee42c4",
                "unsealed_mounted_source", TARGET)
    for case, expected in proof["cases"].items():
        require(expected.keys() == {"sha256", "counts"} and HEX.fullmatch(expected["sha256"])
                and all(type(count) is int and count >= 0 for count in expected["counts"].values())
                and expected["counts"].get("checks", 0) > 0 and expected["counts"].get("cycles", 0) > 0,
                "unsealed_native_case", case)


def command_lines(fill, hdl, driver, top, unit):
    require(len(hdl) == len(set(hdl)) == (1 if unit else 24)
            and all(TOOL_PATH.fullmatch(str(path)) for path in (*hdl, driver)),
            "unbound_ordered_hdl", top)
    base = (("--language", "1800-2012", *fill["ASSERTIONS"], "-Wall") if unit else fill["COMMON"])
    command = (*base, "--top-module", top)
    if unit:
        return (("--lint-only", *command, "--Mdir", "lint.obj", *hdl),
                ("--cc", "--exe", "--output-split", "0", *command, "--Mdir", "obj",
                 "-CFLAGS", UNIT_FLAGS, *hdl, driver))
    return (("--lint-only", *command, *hdl, "--Mdir", "lint.obj"),
            ("--cc", "--exe", "--output-split", "0", *command, *hdl,
             "--Mdir", "obj", "-CFLAGS", MOUNTED_FLAGS, driver))


def source_role(path, out, generated, pins):
    if path.is_relative_to(ROOT):
        name = path.relative_to(ROOT).as_posix()
        require(name in pins, "unbound_tracked_input", name)
        return "repository/" + name, pins[name]
    require(path.is_relative_to(out), "foreign_generated_path", str(path))
    name = path.relative_to(out).as_posix()
    require(name in generated, "unbound_generated_input", name)
    return name, generated[name]


def frontend(text, argv, out, hdl, generated, pins, fill, tools, proof, unit):
    require([line for line in text.splitlines() if re.match(r"^C\b", line)]
            == ['C "' + " ".join(map(str, argv)) + '"'], "wrong_recorded_command", TARGET)
    expected = {path: source_role(path, out, generated, pins) for path in hdl}
    for name, sha in fill["VERILATOR_OPENED"].items():
        role = "verilator/" + name
        path = tools[role]
        require(path not in expected, "aliased_frontend_input", role)
        expected[path] = role, sha
    observed, observed_shas = {}, {}
    for line in text.splitlines():
        if not re.match(r"^S\b", line):
            continue
        row = shlex.split(line)
        require(len(row) == 9 and row[0] == "S" and all(re.fullmatch(r"[0-9]+", v) for v in row[1:7]),
                "malformed_open_record", line[:86])
        path = Path(row[-1])
        require(path in expected and str(path) == row[-1], "foreign_open_record", row[-1])
        role, pin = expected[path]
        require(role not in observed and canonical(path).stat().st_size == int(row[1]) and digest(path) == pin,
                "changed_or_duplicate_open", role)
        observed[role], observed_shas[role] = path, pin
    counts = {style: sum(role.startswith(style + "/") for role in observed)
              for style in ("repository", "verilator")}
    counts["generated"] = len(observed) - sum(counts.values())
    require(len(observed) == len(expected) and counts == {
        "repository": 1 if unit else 19, "verilator": 3, "generated": 0 if unit else 5,
    } and ledger(observed_shas) == proof["opened_ledger"], "actual_open_ledger_changed", TARGET)
    return observed, observed_shas, counts


def dependency(text, kind, obj, top, driver, ref, driver_role, ref_role, fill, tools, proof):
    prefix = "V" + top
    word = shlex.split(text.replace("\\\n", " "))
    target = driver.stem if kind == "driver" else prefix + "__ALL"
    require(word[:1] == [target + ".o:"], "wrong_compiler_dependency_target", kind)
    runtime = {str(tools[role]): role for role in fill["DRIVER_HEADERS"]}
    generated = re.compile(re.escape(prefix) + r"[A-Za-z0-9_]*\.(?:cpp|h)")
    files = {}
    for item in word[1:]:
        if kind == "driver" and item == str(driver):
            role, path = driver_role, driver
        elif kind == "driver" and ref is not None and item == str(ref):
            role, path = ref_role, ref
        elif item in runtime:
            role, path = runtime[item], tools[runtime[item]]
        else:
            require(generated.fullmatch(item) is not None, "unexpected_compiled_dependency", item)
            role, path = "obj/" + item, obj / item
        require(role not in files, "duplicate_compiled_dependency", role)
        files[role] = canonical(path)
    order = list(files)
    if kind == "driver":
        require(order == [driver_role, "obj/" + prefix + ".h", *fill["DRIVER_HEADERS"],
                          *((ref_role,) if ref is not None else ())],
                "wrong_driver_reference_or_model_header", top)
    require(len(order) == proof["dep_count"][kind]
            and stamp(("\n".join(order) + "\n").encode("ascii")) == proof["normalized_deps"][kind],
            "compiled_dependency_roles_changed", kind)
    return files


def rejected(parse, samples):
    verdicts = {}
    for name, value in samples.items():
        try:
            parse(value)
        except GateError as error:
            verdicts[name] = error.code
        else:
            raise GateError("ambiguous_evidence_control", name)
    return verdicts


def model_run(probe, directory, hdl, driver, ref, fill, tools, tool_paths, pins, generated, proof, unit):
    top = UNIT_TOP if unit else TOP
    prefix = "V" + top
    verilator, make, cxx, _, _ = tools
    lint, translate = command_lines(fill, hdl, driver, top, unit)
    label = "unit-" if unit else ""
    probe.step(label + "lint", (verilator, *lint), cwd=directory, timeout=25 if unit else 60)
    probe.step(label + "translate", (verilator, *translate), cwd=directory, timeout=35 if unit else 60)
    obj = directory / "obj"
    model = {role: canonical(obj / (prefix + suffix)) for role, suffix in (
        ("classes", "_classes.mk"), ("makefile", ".mk"), ("verfiles", "__verFiles.dat"),
    )}
    require(re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", model["classes"].read_bytes()) == [b"0"],
            "parallel_or_pch_model", top)
    model_hash = fingerprints(model)
    raw = model["verfiles"].read_bytes().decode("utf-8", "strict")
    check = lambda text: frontend(text, translate, probe.out, hdl, generated, pins, fill, tool_paths, proof, unit)
    opened, opened_hashes, counts = check(raw)
    flags, record = (next(row for row in raw.splitlines(keepends=True) if row.startswith(code + " "))
                     for code in ("C", "S"))
    flag = lambda new: raw.replace(flags, new, 1)
    negatives = rejected(check, {
        "other_top": flag(flags.replace(top, top + "_different", 1)),
        "no_native_assertions": flag(flags.replace(" --assert", "", 1)),
        "nonfatal_warnings": flag(flags.replace(" -Wall ", " -Wall -Wno-fatal ", 1)),
        "different_cpp": flag(flags.replace(driver.name, "other.cpp", 1)),
        "duplicate_command": raw + flags, "duplicate_open": raw + record,
        "missing_open": raw.replace(record, "", 1),
    })

    probe.sample(reserve=True)
    cxx_arg = shlex.quote(str(cxx))
    probe.step(label + "compile", (make, "-j1", "-f", prefix + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                                   "CXX=" + cxx_arg, "LINK=" + cxx_arg), cwd=obj, timeout=60 if unit else 240)
    require(not any(path.suffix in (".pch", ".gch") for path in directory.rglob("*"))
            and fingerprints(model) == model_hash, "changed_model_or_pch", top)
    dep_paths = {"driver": canonical(obj / (driver.stem + ".d")), "unity": canonical(obj / (prefix + "__ALL.d"))}
    driver_role = source_role(driver, probe.out, generated, pins)[0]
    ref_role = source_role(ref, probe.out, generated, pins)[0] if ref is not None else None
    dependencies, dep_controls, dep_files = {}, {}, {}
    for kind, path in dep_paths.items():
        transcript = path.read_bytes().decode("utf-8", "strict")
        parse = lambda value: dependency(value, kind, obj, top, driver, ref, driver_role, ref_role,
                                         fill, tool_paths, proof)
        files = parse(transcript)
        dependencies[kind] = list(files)
        dep_files.update((kind + "/" + role, file) for role, file in files.items())
        point = prefix + (".h" if kind == "driver" else "__Syms.h")
        samples = {
            "other_model": transcript.replace(point, "foreign_model.h", 1),
            "other_runtime": transcript.replace("verilated.h", "different_runtime.h", 1),
            "added_file": transcript + "other.cpp\n",
        }
        if kind == "driver" and ref is not None:
            samples["other_rs_reference"] = transcript.replace(ref.name, "other_reference.hpp", 1)
        dep_controls[kind] = rejected(parse, samples)
    binary = canonical(obj / prefix)
    with binary.open("rb") as executable:
        require(executable.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "not_native_model", top)

    watched = {"model/" + name: file for name, file in model.items()} | {
        "open/" + role: file for role, file in opened.items()
    } | {"dependency/" + role: file for role, file in dep_files.items()} | {
        "dep_manifest/" + kind: path for kind, path in dep_paths.items()
    } | {"binary": binary}
    hashes = fingerprints(watched)
    return binary, watched, hashes, {
        "top": top, "driver": driver_role, "driver_sha256": digest(driver), "cpp_standard": "c++17",
        "reference": ref_role, "reference_sha256": digest(ref) if ref else None,
        "ordered_hdl": [source_role(path, probe.out, generated, pins)[0] for path in hdl],
        "verilator_input_sha256": opened_hashes, "opened_counts": counts,
        "opened_ledger": proof["opened_ledger"], "verfiles_sha256": model_hash["verfiles"],
        "classes_sha256": model_hash["classes"], "makefile_sha256": model_hash["makefile"],
        "dependency_roles": dependencies, "dependency_manifest_sha256": fingerprints(dep_paths),
        "rejected_manifest_controls": negatives, "rejected_dependency_controls": dep_controls,
        "bound_direct": proof,
    }


def result(proof, mode, raw, unit):
    lead = "P111_RESIDENT_UPLOAD_UNIT PASS " if unit else "PASS " + TARGET.removesuffix("_top") + "_" + mode + " "
    require(raw.endswith("\n") and len(raw.splitlines()) == 1 and raw.startswith(lead), "wrong_native_result_line", mode)
    keys = {}
    for part in raw[len(lead):-1].split(" "):
        match = COUNTER.fullmatch(part)
        require(match and match[1] not in keys, "malformed_or_duplicate_counter", mode)
        keys[match[1]] = int(match[2])
    frozen = proof["cases"][mode]
    require(keys == frozen["counts"] and stamp(raw.encode("utf-8")) == frozen["sha256"],
            "native_result_drift", mode)
    return keys


def modes(probe, directory, binary, sha, proof, unit):
    rows = {}
    for mode in case_list(unit):
        arg = () if mode in ("full", "mounted") else ("--" + mode.replace("_", "-"),)
        label = mode_step(mode, unit)
        require(digest(binary) == sha, "pre_run_changed_native_model", mode)
        raw = probe.step(label, (binary, *arg), cwd=directory, timeout=25 if unit else 60)
        counts = result(proof, mode, raw, unit)
        require(digest(binary) == sha, "post_run_changed_native_model", mode)
        first = next(iter(counts))
        field = f"{first}={counts[first]}"
        cases = rejected(lambda text: result(proof, mode, text, unit), {
            "copied_second_result": raw + raw,
            "duplicate_counter": raw[:-1] + " " + field + "\n",
            "changed_counter": raw.replace(field, f"{first}={counts[first] + 1}", 1),
            "short_result": raw[:raw.rindex(" ")] + "\n",
        })
        rows[mode] = {
            "argv": list(arg), "counts": counts, "stdout_sha256": probe.steps[label]["log_sha256"],
            "binary_sha256": sha, "rejected_result_controls": cases,
        }
    return rows


def verify(args, out, receipt, phase):
    validate_baseline(DIRECT, False)
    validate_baseline(UNIT_DIRECT, True)
    p104, fill, burst = load_p104()
    pins, paths, observed = inventories(p104, fill, burst)
    tools, tool_paths, tool_hashes = fill["configure_tools"](args)
    verilator, _, _, git, python = tools
    require(len(tool_paths) == len(tool_hashes) == 17 and tool_paths.keys() == tool_hashes.keys(),
            "wrong_tool_ledger", TARGET)
    plan = step_plan(p104, burst)
    unit_dir = out / "unit"

    class Probe(p104["Probe"]):
        def sample(self, reserve=False):
            super().sample(reserve=reserve)
            if unit_dir.is_dir():
                _, size = fill["disk_sample"](unit_dir)
                storage = self.receipt["storage"]
                storage["unit_maximum_sampled_artifact_bytes"] = max(
                    storage.get("unit_maximum_sampled_artifact_bytes", 0), size)
                require(size <= UNIT_CAP, "unit_storage_cap", UNIT_TOP)

    receipt.update(
        source_sha256=observed, source_ledger_sha256=SOURCE_LEDGER_SHA256,
        inherited_p104_sha256=P104_SHA, tool_sha256=tool_hashes,
        assertion_flags=list(fill["ASSERTIONS"]),
        inherited_warning_baseline={"count": 0, "nonfatal_transport": False,
                                    "steps": ["lint", "translate", "unit-lint", "unit-translate"]},
        storage={"free_floor_bytes": fill["FLOOR"], "required_initial_free_bytes": fill["START"],
                 "sampled_abort_bytes": fill["ABORT"], "all_artifact_cap_bytes": fill["CAP"],
                 "unit_artifact_cap_bytes": UNIT_CAP, "sample_interval_seconds": fill["POLL_SECONDS"]},
    )
    probe = Probe(out, fill, receipt, phase, plan)
    head = burst["clean_head"](probe, git, "before")
    receipt["checkout_head"] = head
    tracked = probe.step("git-tracked", (git, "--no-optional-locks", "-C", ROOT, "ls-files",
                                        "--error-unmatch", "--", *sorted(paths)), timeout=15).splitlines()
    require(len(tracked) == len(set(tracked)) == len(paths) and set(tracked) == set(paths),
            "untracked_source_input", TARGET)
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10)
            == fill["VERILATOR_VERSION"] + "\n", "wrong_verilator_version", TARGET)
    receipt["verilator_version"] = fill["VERILATOR_VERSION"]
    project = burst["Project"](probe, python)
    hdl, driver, ref = prepare(project, p104, fill, burst, pins)
    generated = project.generated_ledger()
    receipt["generated_source_sha256"] = generated
    receipt["rejected_warning_controls"] = burst["strict_diagnostic_controls"](fill["no_diagnostics"], fill)

    watched = {}
    for label, directory, explicit, source, oracle, proof, unit in (
        ("mounted", out, hdl, driver, ref, DIRECT, False),
        ("unit", unit_dir, (ROOT / LEAF,), ROOT / UNIT_DRIVER, None, UNIT_DIRECT, True),
    ):
        if unit:
            directory.mkdir()
        binary, files, hashes, model = model_run(probe, directory, explicit, source, oracle,
                                                  fill, tools, tool_paths, pins, generated, proof, unit)
        receipt[label] = model | {"binary_sha256": hashes["binary"], "modes":
                                 modes(probe, directory, binary, hashes["binary"], proof, unit)}
        watched[label] = files, hashes

    require(watched["mounted"][1]["binary"] != watched["unit"][1]["binary"],
            "mounted_and_unit_models_aliased", TARGET)
    receipt["unit"]["source_sha256"] = {role.as_posix(): pins[role.as_posix()] for role in (LEAF, UNIT_DRIVER)}
    receipt["unit"]["steps"] = {name: probe.steps[name] for name in (
        "unit-lint", "unit-translate", "unit-compile", *(mode_step(case, True) for case in UNIT_MODES),
    )}
    # Keep the same mounted top-level evidence access as the prior named
    # gates while retaining the explicitly separate mounted and unit scopes.
    receipt.update(receipt["mounted"])

    require(burst["clean_head"](probe, git, "after") == head, "different_checkout_after_run", TARGET)
    phase[0] = "postflight"
    probe.sample()
    project.postflight()
    require(tuple(probe.steps) == plan and probe.call_index == len(plan), "incomplete_execution_plan", TARGET)
    require(fingerprints(paths) == observed and fill["fingerprints"](tool_paths) == tool_hashes
            and all(fingerprints(files) == hashes for files, hashes in watched.values())
            and all(digest(out / info["log"]) == info["log_sha256"] for info in probe.steps.values()),
            "changed_bound_input_or_execution", TARGET)
    receipt["assertions_enabled"] = True
    receipt["unit"]["assertions_enabled"] = True
    receipt["unit"]["outcome"] = "pass"


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--out-dir", required=True, type=Path)
    p.add_argument("--verilator", default="verilator")
    p.add_argument("--make", default="make")
    args = p.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        p.error("--out-dir must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        p.error("--out-dir must be empty")
    receipt = {
        "schema_version": 1, "target": "wave16-hbm3e-audited-fill-pair", "steps": {},
        "scope": "Optional mounted four-lane modeled RS1 with two P104 source slots, actual per-slot "
                 "c0 accepted WRITE images and original-B-paid lender evidence, then independent "
                 "c4 READ audit and accepted epoch-bound receipt before downstream loan. No stock "
                 "integration, later-media integrity guarantee, default route or real hardware claim. "
                 "The separately labeled unit surface drives exact guard/lender pins only.",
    }
    phase = ["preflight"]
    try:
        verify(args, out, receipt, phase)
    except (GateError, OSError, RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure={"phase": phase[0],
                       "code": getattr(error, "code", "tool_or_io_error")})
        print(f"{phase[0]}: {error}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    with (out / "summary.json").open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(receipt, indent=2) + "\n")
    print(f"Modeled RS1 paired upload readback {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
