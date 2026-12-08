#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh optional retained custody of one exact failed stock binder."""

import argparse
import ast
import json
import re
import subprocess
import sys
import tarfile
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DV = "hw/dv/hbm_de"
RTL = "hw/rtl/dxa/v2"
RUNNER = f"{DV}/run_dxa_stock_failed_source_binder_custody.py"
ANCESTOR = f"{DV}/run_dxa_stock_failed_source_lender_custody.py"
ANCESTOR_SHA = "3b62ea1e484e4b92f5204ee5d9cf34644cce8a08796d2d8a2436b016e5c83a8d"
ANCESTOR_GIT = "b48a1cbec4f90a911fd28032b48a8b990715a8bb"
PARENT = "0ac2454985dbbd15a3edc5b53116ddec340d410e"
TARGET = "dxa_stock_failed_source_binder_custody"
MAKE_TARGET = "wave16-dxa-stock-failed-source-binder-custody"
TOP = "tb_" + TARGET + "_top"
MODEL = "V" + TOP
DIR = "p126"
BINDER_DIR = "p126-binder"
CPP_DIR = "p126-cpp"
CPP = "tb_stock_failed_source_binder_custody.cpp"
OWNER = f"{RTL}/VX_dxa_failed_source_binder_custody_owner.sv"
OLD_BINDER = "p105-prod/VX_dxa_v2_guarded_host_loan_pair_bind_resident128.sv"
OLD_BINDER_SHA = "826d7521f3a399fdd6787fa850807f21b0dd8c9c5e047cbc00bdc6b98816da26"
GENERATORS = {
    "binder": "hw/scripts/derive_p126_failed_custody_binder.py",
    "top": "hw/scripts/derive_p126_stock_binder_custody_top.py",
    "board": "hw/scripts/derive_p126_stock_binder_custody_board.py",
    "cpp": f"{DV}/derive_p126_stock_binder_custody_cpp.py",
}
OUTPUTS = {"binder": "VX_dxa_host_loan_pair_bind_failed_custody.sv", "top": "VX_" + TARGET + ".sv",
           "board": TOP + ".sv", "cpp": CPP}
STEPS = tuple("derive-p126-" + name for name in GENERATORS)
EARLIER_MODES = {
    "mounted": (),
    "upper_b_audit_mismatch": ("--upper-b-audit-mismatch",),
    "upper_b_read_media_error": ("--upper-b-read-media-error",),
    "wrong_first": ("--wrong-first",),
    "p124_maintenance": ("--p124-maintenance",),
    "p124_upper_write_media_error": ("--p124-upper-write-media-error",),
    "p125_custody": ("--p125-custody",),
    "p125_write_error_denied": ("--p125-write-error-denied",),
}
BINDER_MODES = {"p126_binder_custody": ("--p126-binder-custody",),
                "p126_bad_p125_denied": ("--p126-bad-p125-denied",)}
BINDER_LABELS = {"p126_binder_custody": "mounted", "p126_bad_p125_denied": "bad_p125_denied"}
MODES = EARLIER_MODES | BINDER_MODES
SAFE = re.compile(r"/[A-Za-z0-9_./-]+")
HEX = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")
COUNTER = re.compile(r"([a-z][a-z0-9_]*)=(0|[1-9][0-9]*)")

# Only the exact active mounted capture can seal this profile. Inherited
# compatibility, isolated pin models and separate late-DCR are not substitutes.
DIRECT = json.loads(r'''{
  "source": "695134c7e1fc987e7b97ce05fce02c77ed80f47c",
  "tree": "e139073e8c9761702cce80c23aeb7f71abe716f6",
  "parent": "0ac2454985dbbd15a3edc5b53116ddec340d410e",
  "source_mapping": "Exact active direct model used measured private paths; the named gate freshly projects the optional binder and preserves exact published P125 preparation.",
  "assets": {
    "hw/scripts/derive_p126_failed_custody_binder.py": [
      "897cc022b917b95bf317beed9e67513e3c353214",
      "8e0323efdd6e64534b27a08596f0e977534c4b4628c95251b26ed3e696e25273"
    ],
    "hw/scripts/derive_p126_stock_binder_custody_top.py": [
      "233af7a52dbf58e7d4db8c6d8cd08db4b5e9ae33",
      "434cf741fde058876d9adcbe86b5031513dd4000ef1278062bfae9f8eb88bd42"
    ],
    "hw/scripts/derive_p126_stock_binder_custody_board.py": [
      "8e3948d793cf3bfff3f4f276783a536cbf4078c0",
      "4fef50ded5b63480aa2ef6faf8a36feabaad3b436e204d39bc09dd8995b0d54c"
    ],
    "hw/dv/hbm_de/derive_p126_stock_binder_custody_cpp.py": [
      "bcdaf0e84ce73d6567e42f22959f84d9c3abb65a",
      "b8f6c6ef2ca58db6348a966f09470145ee5d99de3a8cd7bb05b558b63d5eac41"
    ],
    "hw/rtl/dxa/v2/VX_dxa_failed_source_binder_custody_owner.sv": [
      "28e4770fc4c28ce88054b598702256afdc508941",
      "426cfb74b27e6fe9c9ef5e29ed8f8a0a8868e7cc0c4d3b268027d8421186ef07"
    ]
  },
  "source_ledger": "834e964edfaa0ec991ff4698457739b429c481a0af9dd5fbc20427f79650be6e",
  "ordered_hdl_sha256": "e80265f692f23df789d80d5d31cf6e0af5adb9234bba75b7abd674ee605af6db",
  "ordered_includes": [
    "configured/hw",
    "hw/rtl",
    "hw/rtl/libs",
    "hw/rtl/interfaces",
    "hw/rtl/mem",
    "hw/rtl/vm",
    "hw/rtl/cache",
    "hw/rtl/fpu",
    "hw/rtl/core",
    "hw/rtl/dxa",
    "hw/rtl/dxa/v2"
  ],
  "explicit_hdl": 67,
  "opened_count": 203,
  "role_counts": {
    "tool": 3,
    "git": 180,
    "generated": 20
  },
  "opened_ledger": "48b5168f36fffc1f63aad23d686c53e2d09df037423d4120bb3e2cb3b3d012f5",
  "active_generated_roles": [
    "configured/hw/VX_config.vh",
    "configured/hw/VX_types.vh",
    "p102-filter/VX_hbm3e_guarded_exchange_burst_write_filter.sv",
    "p120-lower/VX_bar_unit_reserved_discard.sv",
    "p120-lower/VX_warp_shared_unit_reserved_discard.sv",
    "p120-route/VX_core_guarded_role_failure_discard.sv",
    "p120-route/VX_dxa_v2_guarded_role_island_failure_discard.sv",
    "p120-route/VX_scheduler_failure_discard.sv",
    "p121/VX_dxa_v2_rv64_guarded_role_pair_service_abort_tombstone.sv",
    "p121/VX_dxa_v2_rv64_guarded_role_pair_tile_failure_discard_abort_tombstone.sv",
    "p121/VX_dxa_v2_rv64_guarded_role_txbar_endpoint_abort_tombstone.sv",
    "p122/VX_dxa_v2_guarded_source_read_buffer_abort_disposal.sv",
    "p123/VX_dxa_v2_guarded_resident_upload_verify_failed_revoke.sv",
    "p125-lender/VX_dxa_fill_burst_owner_failed_hold.sv",
    "p125-lender/VX_dxa_fill_pair_failed_hold.sv",
    "p126-binder/VX_dxa_host_loan_pair_bind_failed_custody.sv",
    "p126/VX_dxa_stock_failed_source_binder_custody.sv",
    "p126/tb_dxa_stock_failed_source_binder_custody_top.sv",
    "p91-prod/VX_hbm3e_banked_guarded_rs_span_service.sv",
    "p94-prod/VX_hbm3e_axi_u64_guarded_addr26.sv"
  ],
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
  "header_sha256": "f500af715ead20f5e75799e47beab2e54d1ec2363826138f1c073f52ef0adb8f",
  "binary_sha256": "26a0a8d272e7ed23f82f3d06c1bef59c6eabbff464d98d047c19b289703b4486",
  "actual_verfiles_sha256": "e5dee707b4267e0e77a184c4a7a564e24e63958d993f2c9edda1d8b827a5695d",
  "direct_archive_sha256": "5ffd01ffa379b3beb42edbada04a7b8d8116af3998e1849bd92d79a8f56d174b",
  "direct_archive_member_count": 133,
  "direct_archive_members_sha256": "0f416a8eb686ced49ddc4e4d069a2e0d06cd4eedd932dd4eb8201e05f5caafc4",
  "direct_archive_manifest_sha256": "3a30aa146674be300a079097b142a116afeb92e2141c756546950c46117a7041",
  "strict_driver_log_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "compile_log_sha256": "5c1687262cd116cab69faf7879d1e0b4fdca5918af980b8ef0a111148b5d496c",
  "model_artifact_count": 104,
  "model_inventory_sha256": "3ae22fa193bb9cb53047a90009739ad5fbbd4a9f788f958176e034e9b40e6f28",
  "min_sampled_free_bytes": 11104239616,
  "max_sampled_logical_bytes": 115998543,
  "direct_deps": {
    "driver": "cc79d7c7e494565149d5e40b284617affbb874893a2036fab82a1957fffc291d",
    "unity": "fb77a3c1104fc383eba5f6493d718f566ec26d960773ed78a59b44f276260901",
    "verilated": "0fad8fae103d7072c4431bd938c94893d6130cb73d76d8624fdca8b3616f26d3",
    "verilated_threads": "ab89d9f226068b3ec5f243c50939cfba18d1fe0532a6eb7e0b8e79951627928e"
  },
  "normalized_deps": {
    "driver": "4eed0067a5379e9fd02f23d7fc63db324e01a29ee75cc48ee47bcb3e14cae209",
    "unity": "ccb46cbb58d304a4e5353a5aeeee78fda486e2ba3e71f50deffa84ae2e60627b",
    "verilated": "dde37fc45e4baacc62b83d3ebda8d6657f2e85d5a06fd9479e8250fd701b4fd5",
    "verilated_threads": "31b08dbfcc3a7b02bbc27f98458de1f3b3e00d21f52fbc6a5e9534cee836d039"
  },
  "dep_count": {
    "driver": 7,
    "unity": 95,
    "verilated": 12,
    "verilated_threads": 7
  },
  "recipe": {
    "binder": {
      "file": "VX_dxa_host_loan_pair_bind_failed_custody.sv",
      "stdout": {
        "edits": 9,
        "file": "VX_dxa_host_loan_pair_bind_failed_custody.sv",
        "input": "826d7521f3a399fdd6787fa850807f21b0dd8c9c5e047cbc00bdc6b98816da26",
        "inverse": true,
        "output": "4481c22a2e9d41393d79cbf9da62dda4d7e9c3b0e6fa528a8d23997fd7beadae"
      },
      "stdout_sha256": "9dada0840c91c38bc15da00dd3c6dff3f8d7cd32a6e702c83ace928babd60435"
    },
    "top": {
      "file": "VX_dxa_stock_failed_source_binder_custody.sv",
      "stdout": {
        "edits": 5,
        "input": "9422f58634cdf0d4419d86439b2a3eddcf75df628850dec65de248f1d6d4eddc",
        "inverse": true,
        "output": "ee6bbab2d7deb93e72a477fce1ee892c7f5078dde2d596c7a7df92f6f44682d1"
      },
      "stdout_sha256": "7697f8726b3096244065132e9aebe7b97e3c0bc82a2105b6e6e079e40095efb3"
    },
    "board": {
      "file": "tb_dxa_stock_failed_source_binder_custody_top.sv",
      "stdout": {
        "edits": 5,
        "input": "ca641f312fd64602acf1f04b0eab617f1e27e50d2e6f11e3194a839de8899b2a",
        "inverse": true,
        "output": "aa2c9143b6448e227ed6b1d3da2d5d9433d4d8177edb60abf10f39ff5fc25d84",
        "product_ports": 34
      },
      "stdout_sha256": "2e9ed266de8f8d4fcb109d3d25d31933de76d02427e15db842e1444fbf5b0755"
    },
    "cpp": {
      "file": "tb_stock_failed_source_binder_custody.cpp",
      "stdout": {
        "bytes": 252692,
        "edits": 22,
        "filename": "tb_stock_failed_source_binder_custody.cpp",
        "input_sha256": "4b8393caff9b2fb5dd01c25fad01b898f4fab8ff532613cbaac10213f5cc7cf8",
        "inverse_verified": true,
        "sha256": "8bb83673b1feb9e98300558e2b165ce3d9ba7dc03f789f2e10006ad65e869967"
      },
      "stdout_sha256": "a3cb5f0e8e68842be319d1a40b3713a70e8c1d06f149ea2049d68f0ddf07225b"
    }
  },
  "modes": {
    "mounted": {
      "argv": [],
      "checks": 194103,
      "cycles": 3119,
      "exit_code": 0,
      "stdout_sha256": "fdd570f956082c43eab4a1d3984b6bc294c0582ca5c9df5d6222237dd25e8a2b"
    },
    "upper_b_audit_mismatch": {
      "argv": [
        "--upper-b-audit-mismatch"
      ],
      "checks": 114069,
      "cycles": 1886,
      "exit_code": 0,
      "stdout_sha256": "b44ba7d3be20f07d7ab5c991d84cb2021f81427c38532ca2a694791b1f33d54e"
    },
    "upper_b_read_media_error": {
      "argv": [
        "--upper-b-read-media-error"
      ],
      "checks": 97040,
      "cycles": 1596,
      "exit_code": 0,
      "stdout_sha256": "94007fe7791b1549ec258041995159ee1f286c6574ac6a2073f5788958143ef5"
    },
    "wrong_first": {
      "argv": [
        "--wrong-first"
      ],
      "checks": 3783,
      "cycles": 64,
      "exit_code": 0,
      "stdout_sha256": "8214548da7a05f606a9e8cc21da030278808dcfddafa76177c183e84915723a4"
    },
    "p124_maintenance": {
      "argv": [
        "--p124-maintenance"
      ],
      "checks": 102140,
      "cycles": 1856,
      "exit_code": 0,
      "stdout_sha256": "fd9d1923622676916125aabc0f6066b3186b3955eece424302aac9ce4089d64e"
    },
    "p124_upper_write_media_error": {
      "argv": [
        "--p124-upper-write-media-error"
      ],
      "checks": 99352,
      "cycles": 1733,
      "exit_code": 0,
      "stdout_sha256": "72b2eb6af994b1df959aac07092153d98f2ad74c1245cf6471e9828232f895cb"
    },
    "p125_custody": {
      "argv": [
        "--p125-custody"
      ],
      "checks": 102538,
      "cycles": 1869,
      "exit_code": 0,
      "stdout_sha256": "d95fc4a28b608e7f8b91c90b78325f44106daa96317aba836a8ad6012839e9ef"
    },
    "p125_write_error_denied": {
      "argv": [
        "--p125-write-error-denied"
      ],
      "checks": 99810,
      "cycles": 1749,
      "exit_code": 0,
      "stdout_sha256": "c2b42e878658fa2af7a3b223f0868c958715bb0e47cf50021f90923d8621ffe3"
    },
    "p126_binder_custody": {
      "argv": [
        "--p126-binder-custody"
      ],
      "checks": 102922,
      "cycles": 1882,
      "exit_code": 0,
      "stdout_sha256": "37e640a15ee35da86597995b933dfc57f341c7a297900fd0f7cd63e1e2c5ca38"
    },
    "p126_bad_p125_denied": {
      "argv": [
        "--p126-bad-p125-denied"
      ],
      "checks": 102880,
      "cycles": 1882,
      "exit_code": 0,
      "stdout_sha256": "114364f82e653d6f3d495f7f69cfbf224af37aecc64ebaed9890151d5b1996a6"
    }
  },
  "separate_p123_late_dcr": {
    "argv": [
      "--p123-late-dcr"
    ],
    "counts": {
      "checks": 94906,
      "cycles": 1581,
      "challenge_cycle": 1568,
      "original_p122_paid": 1,
      "actual_sealed_dcr_offer": 1,
      "control_takes": 0,
      "revoke_writes": 0,
      "revoke_ack": 0,
      "retained_audit_mask": 3,
      "retained_source": 1
    },
    "exit_code": 0,
    "stdout_sha256": "20722068124ecb9930260f8a01fe7607345ddbd7f179df5bfc256015f02be6d8",
    "counted_in_named": false
  },
  "native_checks": 1018637,
  "direct_exit_ledger_sha256": "6f8bfcf7756f9c2d404ac3481529caf84da1860a3ff38e6b558a227b94e0d4f5"
}''')
P126_WITNESSES = json.loads(r'''{
  "p126_binder_custody": {
    "p124_status": 0,
    "p125_status": 0,
    "p125_result_paid": 1,
    "p125_paid_at": 1860,
    "p125_takes": 1,
    "p125_acks": 1,
    "p125_held": 8,
    "binder_proof_books": 1,
    "admin_commands": 1,
    "admin_command_at": 1861,
    "binder_takes": 1,
    "binder_take_at": 1862,
    "binder_transition_at": 1863,
    "binder_acks": 1,
    "binder_ack_at": 1864,
    "binder_results": 1,
    "binder_result_at": 1873,
    "binder_result_held": 8,
    "binder_status": 0,
    "retained_owned_failure": 1,
    "binder_parked": 0,
    "binder_failed_custody": 1,
    "denied_bad_p125_hold": 0,
    "raw_prepared": 1,
    "raw_loaned": 0,
    "raw_failed_held": 2,
    "retained_lender_write_mask": 15,
    "retained_lender_b_paid": 3,
    "retained_lender_leases": 3,
    "retained_adapter_active": 1,
    "retained_adapter_quarantined": 1,
    "retained_group_epoch": 256,
    "retained_member_seq": 282166466510977,
    "retained_route_mask": 2,
    "peer_qualified": 1,
    "original_revoked": 2,
    "old_phy_writes": 2,
    "old_phy_reads": 2,
    "arm_held": 8,
    "retry_held": 8,
    "release_a": 0,
    "release_b": 0
  },
  "p126_bad_p125_denied": {
    "p124_status": 0,
    "p125_status": 1,
    "p125_result_paid": 1,
    "p125_paid_at": 1857,
    "p125_takes": 0,
    "p125_acks": 0,
    "p125_held": 8,
    "binder_proof_books": 0,
    "admin_commands": 0,
    "admin_command_at": 0,
    "binder_takes": 0,
    "binder_take_at": 0,
    "binder_transition_at": 0,
    "binder_acks": 0,
    "binder_ack_at": 0,
    "binder_results": 0,
    "binder_result_at": 0,
    "binder_result_held": 0,
    "binder_status": 0,
    "retained_owned_failure": 1,
    "binder_parked": 1,
    "binder_failed_custody": 0,
    "denied_bad_p125_hold": 16,
    "raw_prepared": 3,
    "raw_loaned": 2,
    "raw_failed_held": 0,
    "retained_lender_write_mask": 15,
    "retained_lender_b_paid": 3,
    "retained_lender_leases": 3,
    "retained_adapter_active": 1,
    "retained_adapter_quarantined": 1,
    "retained_group_epoch": 256,
    "retained_member_seq": 282166466510977,
    "retained_route_mask": 2,
    "peer_qualified": 1,
    "original_revoked": 2,
    "old_phy_writes": 2,
    "old_phy_reads": 2,
    "arm_held": 8,
    "retry_held": 8,
    "release_a": 0,
    "release_b": 0
  }
}''')


class GateError(RuntimeError):
    """Exact provenance, fresh execution or retained-custody evidence refused."""


def require(ok, why):
    if not ok:
        raise GateError(why)


def sha(body):
    return sha256(body).hexdigest()


def old_workflow():
    path = ROOT / ANCESTOR
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical published P125 policy")
    body = path.read_bytes()
    require(sha(body) == ANCESTOR_SHA, "published P125 runner changed")
    p125 = {"__file__": str(path), "__name__": "_p126_published_p125_policy"}
    exec(compile(body, str(path), "exec", dont_inherit=True), p125)
    require(p125["ROOT"] == ROOT and p125["RUNNER"] == ANCESTOR and p125["MODES"] == EARLIER_MODES,
            "different exact published P125 source scope or ordered modes")
    old = p125["old_workflow"]()
    p120 = old[1][3]
    require(p120["git_blob"](path) == ANCESTOR_GIT, "wrong exact P125 runner Git object")
    return p125, old, p125["measured_seal"](old), body


def active_roles(p125, previous):
    replaced = {OLD_BINDER, f'{p125["DIR"]}/VX_{p125["TARGET"]}.sv', f'{p125["DIR"]}/{p125["TOP"]}.sv'}
    current = {f"{DIR}/{OUTPUTS[key]}" for key in ("top", "board")} | {f'{BINDER_DIR}/{OUTPUTS["binder"]}'}
    old = set(previous["active_generated_roles"])
    require(replaced <= old and current.isdisjoint(old), "wrong exact prior binder/top/board generated roles")
    return sorted((old - replaced) | current)


def measured_seal(lineage):
    p125, old, previous, _ = lineage
    p120 = old[1][3]
    d = DIRECT
    require(isinstance(d, dict), "P126 exact active ten-mode direct measurement is not sealed")
    keys = ("source_ledger", "ordered_hdl_sha256", "opened_ledger", "header_sha256", "model_inventory_sha256",
            "binary_sha256", "actual_verfiles_sha256", "direct_archive_sha256", "direct_exit_ledger_sha256",
            "direct_archive_members_sha256", "direct_archive_manifest_sha256", "compile_log_sha256",
            "strict_driver_log_sha256")
    expected = previous["role_counts"] | {"git": previous["role_counts"]["git"] + 1}
    require(all(HEX.fullmatch(d.get(key, "")) for key in keys)
            and all(OID.fullmatch(d.get(key, "")) for key in ("source", "tree", "parent"))
            and d["parent"] == PARENT and d["source"] != PARENT
            and d["explicit_hdl"] == previous["explicit_hdl"] + 1
            and d["role_counts"] == expected and d["opened_count"] == sum(expected.values())
            and d["active_generated_roles"] == active_roles(p125, previous)
            and d["ordered_includes"] == previous["ordered_includes"]
            and d["warning_blocks"] == list(p120["WARNING_BLOCKS"]) == previous["warning_blocks"]
            and d["min_sampled_free_bytes"] >= p120["POLL"][2]
            and 0 < d["max_sampled_logical_bytes"] <= p120["NATIVE_CAP"]
            and 0 < d["model_artifact_count"] < d["direct_archive_member_count"],
            "unbound exact active sources, files opened, diagnostics or resource receipts")
    require(set(d["assets"]) == {OWNER, *GENERATORS.values()}
            and all(len(pair) == 2 and OID.fullmatch(pair[0]) and HEX.fullmatch(pair[1])
                    for pair in d["assets"].values())
            and set(d["recipe"]) == GENERATORS.keys()
            and all(HEX.fullmatch(entry["stdout_sha256"]) for entry in d["recipe"].values())
            and all(d[name].keys() == old[1][1]["DEPS"] for name in ("dep_count", "direct_deps", "normalized_deps"))
            and all(HEX.fullmatch(pin) for key in ("direct_deps", "normalized_deps") for pin in d[key].values()),
            "unbound source entries, projector inverse receipts or observed compiler dependencies")
    require(tuple(d["modes"]) == tuple(MODES)
            and all(entry["argv"] == list(MODES[key]) and entry["exit_code"] == 0
                    and entry["checks"] > 0 and entry["cycles"] > 0 and HEX.fullmatch(entry["stdout_sha256"])
                    for key, entry in d["modes"].items())
            and all(d["modes"][name] == previous["modes"][name] for name in EARLIER_MODES)
            and sum(entry["checks"] for entry in d["modes"].values()) == d["native_checks"]
            and d["separate_p123_late_dcr"] == previous["separate_p123_late_dcr"]
            and d["separate_p123_late_dcr"]["counted_in_named"] is False,
            "unqualified primary mode/order or mixed separate old late-DCR")
    require(isinstance(P126_WITNESSES, dict) and tuple(P126_WITNESSES) == tuple(BINDER_MODES)
            and all(witness and all(COUNTER.fullmatch(f"{key}={value}") for key, value in witness.items())
                    for witness in P126_WITNESSES.values()), "unsealed actual dedicated binder observations")
    for mode, row in P126_WITNESSES.items():
        check_binder_receipt(mode, row)
    return d


def check_binder_receipt(mode, row):
    success = mode == "p126_binder_custody"
    common = {
        "p124_status": 0, "p125_status": 0 if success else 1, "p125_result_paid": 1,
        "retained_owned_failure": 1, "binder_parked": int(not success), "binder_failed_custody": int(success),
        "raw_prepared": 1 if success else 3, "raw_loaned": 0 if success else 2,
        "raw_failed_held": 2 if success else 0, "retained_lender_write_mask": 15, "retained_lender_b_paid": 3,
        "retained_lender_leases": 3, "retained_adapter_active": 1, "retained_adapter_quarantined": 1,
        "retained_route_mask": 2, "peer_qualified": 1, "original_revoked": 2,
        "old_phy_writes": 2, "old_phy_reads": 2, "release_a": 0, "release_b": 0,
    }
    paid = ("p125_takes", "p125_acks", "binder_proof_books", "admin_commands", "binder_takes",
            "binder_acks", "binder_results")
    require(all(row.get(k) == v for k, v in common.items())
            and all(row.get(k) == int(success) for k in paid)
            and row.get("p125_paid_at", 0) > 0 and row.get("retained_group_epoch", 0) > 0
            and row.get("retained_member_seq", 0) > 0
            and all(row.get(k, 0) >= 8 for k in ("p125_held", "arm_held", "retry_held")),
            f"{mode}: bad prior status, missing true paid stages, lost raw retained owner or per-source scope")
    at = ("admin_command_at", "binder_take_at", "binder_transition_at", "binder_ack_at", "binder_result_at")
    times = [row.get(key, -1) for key in at]
    if success:
        edges = [row["p125_paid_at"], *times]
        require(all(lhs < rhs for lhs, rhs in zip(edges, edges[1:]))
                and row.get("binder_result_held", 0) >= 8 and row.get("binder_status") == 0
                and row.get("denied_bad_p125_hold") == 0,
                "binder did not pay ordered actual new class, typed lower ACK and held administrator result")
    else:
        require(times == [0] * len(at) and row.get("binder_result_held") == 0
                and row.get("denied_bad_p125_hold", 0) > 0,
                "a real paid P125 BAD_COMMAND was promoted into binder proof, action or a typed receipt")


def source_inventory(lineage, p112, p106, p105, direct):
    p125, old, previous, _ = lineage
    p120 = old[1][3]
    policies, _, old_files, old_seen = p125["source_inventory"](old, p112, p106, p105, previous)
    additions = direct["assets"]
    require(len(old_seen) == len(old_files) == 288 and RUNNER not in old_seen
            and old_seen.keys().isdisjoint(additions), "unbound exact published P125 path closure")
    pins = old_seen | {key: stamp[1] for key, stamp in additions.items()}
    files = old_files | {key: p105["canonical"](ROOT / key) for key in (*additions, RUNNER)}
    seen = p105["stable_paths"](files)
    require(len(pins) == 293 and len(seen) == len(files) == 294 and seen == {**pins, RUNNER: seen[RUNNER]}
            and all(p120["git_blob"](files[key]) == stamp[0] for key, stamp in additions.items())
            and p105["ledger"](pins) == direct["source_ledger"],
            "new P126 or inherited exact tracked sources changed")
    return policies, pins, files, seen


def probes(lineage, p112, p106, p105, p103, out, rs, receipt, phase):
    p125, old, _, _ = lineage
    probe, before = p125["probes"](old, p112, p106, p105, p103, out, rs, receipt, phase)
    split = before.index("lint")
    baseline = tuple("simulate-" + mode.replace("_", "-") for mode in EARLIER_MODES)
    tail = ("git-root-after", "git-head-after", "git-status-after", "git-index-after")
    require(len(before) == 104 and split == 88 and before[split-len(p125["STEPS"]):split] == p125["STEPS"]
            and before[split:] == ("lint", "translate", "strict-driver", "compile", *baseline, *tail),
            "inexact published P125 fresh prepare/actual native envelope")
    new = tuple("simulate-" + mode.replace("_", "-") for mode in BINDER_MODES)
    plan = (*before[:split], *STEPS, *before[split:-len(tail)], *new, *tail)
    require(len(plan) == len(set(plan)) == 110, "ambiguous ten-mode fresh subprocess schedule")
    probe.plan = plan
    return probe, plan


def prepare(lineage, p112, p106, p105, project, pins, policies, direct):
    p125, old, previous, _ = lineage
    p123 = old[1][0]
    base, includes, old_cpp, inherited, wsu, core = p125["prepare"](
        old, p112, p106, p105, project, pins, policies, previous)
    require(len(base) == len(set(base)) == previous["explicit_hdl"]
            and len(inherited) == len(previous["active_generated_roles"])
            and (len(project.generated), len(project.generated_ledger())) == (52, 94),
            "wrong exact freshly generated P125 prerequisite preparations")
    ancestor = project.out / p125["DIR"]
    old_top = ancestor / ("VX_" + p125["TARGET"] + ".sv")
    old_board = ancestor / (p125["TOP"] + ".sv")
    old_binder = project.out / OLD_BINDER
    require(p105["digest"](p105["canonical"](old_binder)) == OLD_BINDER_SHA,
            "missing exact freshly generated mounted P105 128-byte binder")
    require(project.probe.env.get("PYTHONDONTWRITEBYTECODE") == "1"
            and "PYTHONPATH" not in project.probe.env, "unexpected projector import environment")
    outdir, binddir, cppdir = (project.out / name for name in (DIR, BINDER_DIR, CPP_DIR))
    outdir.mkdir()
    binddir.mkdir()
    expected, fresh = {}, {}
    top_generator = p105["canonical"](ROOT / GENERATORS["top"])
    require(top_generator.parent == ROOT / "hw/scripts", "noncanonical exact board import scope")
    for role, source in (("binder", old_binder), ("top", old_top), ("board", old_board), ("cpp", old_cpp)):
        producer = p105["canonical"](ROOT / GENERATORS[role])
        source = p105["canonical"](source)
        require(p105["digest"](producer) == pins[GENERATORS[role]], "changed pinned P126 generator")
        pin, name = direct["recipe"][role], OUTPUTS[role]
        record = pin["stdout"]
        require(pin["file"] == name and type(record["edits"]) is int and record["edits"] > 0,
                "changed projected filename or exact inverse count")
        if role == "cpp":
            require(set(record) == {"bytes", "edits", "filename", "input_sha256", "inverse_verified", "sha256"}
                    and record["filename"] == name and type(record["bytes"]) is int and record["bytes"] > 0
                    and record["inverse_verified"] is True and not cppdir.exists(), "unbound C++ inverse")
            incoming, outgoing, destination = record["input_sha256"], record["sha256"], cppdir
        else:
            require(record["inverse"] is True and (role != "binder" or record["file"] == name),
                    "unbound HDL inverse")
            incoming, outgoing = record["input"], record["output"]
            destination = (binddir if role == "binder" else outdir) / name
        require(HEX.fullmatch(outgoing) and p105["digest"](source) == incoming,
                "changed exact predecessor projection input")
        if role == "board":
            command = (project.python, "-I", "-S", "-B", "-c", p123["ISOLATED_DV"],
                       top_generator.parent, top_generator.stem, pins[GENERATORS["top"]], producer,
                       pins[GENERATORS["board"]], source, destination)
        else:
            command = (project.python, "-I", "-S", "-B", producer, source, destination)
        raw = project.probe.step("derive-p126-" + role, command, timeout=35, exact_stdout=pin["stdout_sha256"])
        require(json.loads(raw) == record, "changed exact inverse-projector receipt")
        expected[name] = outgoing
    binder = project.remember(binddir, {OUTPUTS["binder"]: expected.pop(OUTPUTS["binder"])})[OUTPUTS["binder"]]
    cpp = project.remember(cppdir, {CPP: expected.pop(CPP)})[CPP]
    require(cpp.stat().st_size == direct["recipe"]["cpp"]["stdout"]["bytes"], "changed compiled C++ byte count")
    fresh = project.remember(outdir, expected)

    swaps = {old_binder: binder, old_top: fresh[OUTPUTS["top"]], old_board: fresh[OUTPUTS["board"]]}
    require(len(swaps) == 3 and swaps.keys() <= set(base) and swaps.keys() <= set(inherited)
            and (base[47], base[55], base[58]) == (old_binder, old_top, old_board)
            and ROOT / p125["OWNER"] in base, "unbound old binder/top/board ordinals or missing P125 real owner")
    hdl = (*(swaps.get(path, path) for path in base), ROOT / OWNER)
    opened = tuple(swaps.get(path, path) for path in inherited)
    actual_roles = sorted(path.relative_to(project.out).as_posix() for path in opened)
    require(len(hdl) == len(set(hdl)) == direct["explicit_hdl"] and len(includes) == 11
            and len(opened) == len(set(opened)) == direct["role_counts"]["generated"]
            and actual_roles == direct["active_generated_roles"]
            and (len(project.generated), len(project.generated_ledger())) == (55, 98)
            and all(SAFE.fullmatch(str(path)) for path in (*hdl, *includes, cpp)),
            "inexact actual projected binder source or fresh preparation envelope")
    return hdl, includes, cpp, opened, wsu, core


def model_helpers(lineage, direct):
    p125, old, _, _ = lineage
    # Keep the P125 compiler/tool/open/dependency controls exactly; only the
    # actual active top, generated fixture and replacement presence are new.
    local, prior_results = p125["model_helpers"](old, direct)
    local.update(TOP=TOP, MODEL=MODEL, DRIVER_ROLE=f"{CPP_DIR}/{CPP}")
    prior_opens = local["opened_inputs"]

    def opened_inputs(p105, raw, argv, pins, generated, tool_paths, rs, proof):
        found, stamps = prior_opens(p105, raw, argv, pins, generated, tool_paths, rs, proof)
        required = {"repository/" + OWNER, "repository/" + p125["OWNER"], f'{BINDER_DIR}/{OUTPUTS["binder"]}'}
        stale = {OLD_BINDER, f'{p125["DIR"]}/VX_{p125["TARGET"]}.sv', f'{p125["DIR"]}/{p125["TOP"]}.sv'}
        require(required <= found.keys() and stale.isdisjoint(found), "stale P105/P125 composition or absent real bind owner")
        return found, stamps

    def results(p112, mode, raw, proof):
        if mode in EARLIER_MODES:
            return prior_results(p112, mode, raw, proof)
        prefix = f"PASS {TARGET}_{BINDER_LABELS[mode]} "
        require(raw.startswith(prefix) and raw.endswith("\n") and len(raw.splitlines()) == 1,
                f"{mode}: malformed actual binder receipt")
        row = {}
        for token in raw[len(prefix):-1].split(" "):
            field = COUNTER.fullmatch(token)
            require(field and field[1] not in row, f"{mode}: invalid or duplicate result field")
            row[field[1]] = int(field[2])
        expected = proof["modes"][mode]
        require((row["checks"], row["cycles"]) == (expected["checks"], expected["cycles"])
                and sha(raw.encode("ascii")) == expected["stdout_sha256"]
                and all(row.get(k) == v for k, v in P126_WITNESSES[mode].items()),
                f"{mode}: changed actual measured binder custody or refusal")
        check_binder_receipt(mode, row)
        return row

    local["opened_inputs"] = opened_inputs
    return local, results


def actual_modes(p125, probe, p112, p105, binary, before, results, direct):
    p125["actual_modes"](probe, p112, p105, binary, before, results, direct)
    for mode, argv in BINDER_MODES.items():
        label = "simulate-" + mode.replace("_", "-")
        require(p105["digest"](binary) == before["binary"], "different executable before actual native run")
        raw = probe.step(label, (binary, *argv), timeout=30)
        row = results(p112, mode, raw, direct)
        changed = {"duplicate_pass": raw + raw}
        for key in P126_WITNESSES[mode]:
            token = f" {key}={row[key]}"
            changed["changed_" + key] = raw.replace(token, token + "1", 1)
        require(all(body != raw for body in changed.values()), "unexercised binder receipt parser control")
        controls = p105["parse_controls"](lambda body: results(p112, mode, body, direct), changed)
        require(p105["digest"](binary) == before["binary"], "different executable after actual native run")
        probe.receipt["modes"][mode] = {
            "argv": list(argv), "counts": row, "binary_sha256": before["binary"],
            "stdout_sha256": probe.steps[label]["log_sha256"], "rejected_result_controls": controls,
        }


def verify(args, out, receipt, phase, lineage, direct):
    p125, old, _, _ = lineage
    p124, inherited_args, _, raw = old
    # P125 authenticates this P124 I/O/safety/compile body and projects only
    # its fresh archive cardinality from 89 to 94. Replay that single edit
    # provenance and advance the count from 94 to 98 for our four new files.
    text = raw.decode("ascii")
    nodes = [node for node in ast.parse(text).body if isinstance(node, ast.FunctionDef) and node.name == "verify"]
    require(len(nodes) == 1, "missing exact inherited configured-build body")
    source = ast.get_source_segment(text, nodes[0])
    stamps = tuple(f'    count = direct["model_artifact_count"] + {n}' for n in (89, 94, 98))
    before, inherited, after = stamps
    require(source.count(before) == 1 and inherited not in source and after not in source,
            "different exact configured generated archive count")
    prior_source = source.replace(before, inherited, 1)
    bound_source = prior_source.replace(inherited, after, 1)
    require(prior_source.count(inherited) == bound_source.count(after) == 1
            and prior_source.replace(inherited, before, 1) == source
            and bound_source.replace(after, inherited, 1) == prior_source, "inexact inherited configured count inverse")
    receipt["configured_policy_projection"] = {
        "parent_sha256": ANCESTOR_SHA, "base_policy_sha256": p125["ANCESTOR_SHA"],
        "before_sha256": sha(prior_source.encode("ascii")), "after_sha256": sha(bound_source.encode("ascii")),
        "inverse_verified": True,
    }
    model, results = model_helpers(lineage, direct)
    bound = dict(p124, TOP=TOP, TARGET=TARGET, MODEL=MODEL, DIR=DIR, CPP_DIR=CPP_DIR, CPP=CPP,
        MODES=MODES, ANCESTOR_SHA=ANCESTOR_SHA, actual_modes=lambda *params: actual_modes(p125, *params),
        source_inventory=lambda _old, *params: source_inventory(lineage, *params),
        probes=lambda _old, *params: probes(lineage, *params),
        prepare=lambda _old, *params: prepare(lineage, *params),
        model_helpers=lambda _old, _direct: (model, results))
    exec(compile(bound_source, p124["__file__"], "exec", dont_inherit=True), bound)
    bound["verify"](args, out, receipt, phase, inherited_args, direct)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--out-dir", type=Path)
    choice.add_argument("--verify-seal-only", action="store_true")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    phase, out = ["preflight"], None
    receipt = {"schema_version": 1, "target": MAKE_TARGET,
               "scope": "Optional transition of one retained failed binder, with no source or group release.",
               "steps": {}, "modes": {}, "outcome": "fail", "separate_unit_and_causal_control_checks_counted": False,
               "separate_late_dcr_control_counted": False}
    try:
        lineage = old_workflow()
        direct = measured_seal(lineage)
        if args.verify_seal_only:
            print("P126 active direct evidence SEALED")
            return 0
        target = args.out_dir.resolve()
        require(target == args.out_dir.absolute() and SAFE.fullmatch(str(target)) and not target.is_relative_to(ROOT),
                "requires a canonical out-of-checkout path")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "requires a fresh empty output directory")
        out = target
        verify(args, out, receipt, phase, lineage, direct)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError, tarfile.TarError) as exc:
        receipt["failure"] = {"phase": phase[0], "reason": str(exc), "code": getattr(exc, "code", "unqualified")}
        print(f"P126 failed-source binder custody [{phase[0]}]: {exc}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    if out is not None:
        with (out / "summary.json").open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    print(f"P126 failed-source binder custody {receipt['outcome'].upper()}")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
