#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh optional retained custody of one exact failed stock route."""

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
RUNNER = f"{DV}/run_dxa_stock_failed_source_route_custody.py"
ANCESTOR = f"{DV}/run_dxa_stock_failed_source_binder_custody.py"
ANCESTOR_SHA = "241a1ffd296b0ba70c55d7c7123bdb31748b8e55ee89fdb309a5d09aa998e153"
ANCESTOR_GIT = "e74ce62a55a03aa1a90530923b9ded8930ff2fc0"
PARENT = "0b5e0269abb535c341b7318bd20e9531c859e14b"
TARGET = "dxa_stock_failed_source_route_custody"
MAKE_TARGET = "wave16-dxa-stock-failed-source-route-custody"
TOP = "tb_" + TARGET + "_top"
MODEL = "V" + TOP
DIR = "p127"
SELECTOR_DIR = "p127-selector"
CPP_DIR = "p127-cpp"
CPP = "tb_stock_failed_source_route_custody.cpp"
OWNER = f"{RTL}/VX_dxa_failed_source_route_custody_owner.sv"
OLD_SELECTOR = f"{RTL}/VX_dxa_v2_guarded_resident_source_select.sv"
OLD_SELECTOR_SHA = "ca1c5ed4ce52b3118a899b9ceefb936343779b1297d2627c71d78ce28a8080ff"
GENERATORS = {
    "selector": "hw/scripts/derive_p127_failed_route_custody_selector.py",
    "top": "hw/scripts/derive_p127_stock_route_custody_top.py",
    "board": "hw/scripts/derive_p127_stock_route_custody_board.py",
    "cpp": f"{DV}/derive_p127_stock_route_custody_cpp.py",
}
OUTPUTS = {"selector": "VX_dxa_resident_source_select_failed_custody.sv",
           "top": "VX_" + TARGET + ".sv", "board": TOP + ".sv", "cpp": CPP}
STEPS = tuple("derive-p127-" + name for name in GENERATORS)
EARLIER_MODES = {
    "mounted": (),
    "upper_b_audit_mismatch": ("--upper-b-audit-mismatch",),
    "upper_b_read_media_error": ("--upper-b-read-media-error",),
    "wrong_first": ("--wrong-first",),
    "p124_maintenance": ("--p124-maintenance",),
    "p124_upper_write_media_error": ("--p124-upper-write-media-error",),
    "p125_custody": ("--p125-custody",),
    "p125_write_error_denied": ("--p125-write-error-denied",),
    "p126_binder_custody": ("--p126-binder-custody",),
    "p126_bad_p125_denied": ("--p126-bad-p125-denied",),
}
ROUTE_MODES = {"p127_route_custody": ("--p127-route-custody",),
               "p127_bad_p126_denied": ("--p127-bad-p126-denied",)}
ROUTE_LABELS = {"p127_route_custody": "mounted", "p127_bad_p126_denied": "bad_p126_denied"}
MODES = EARLIER_MODES | ROUTE_MODES
SAFE = re.compile(r"/[A-Za-z0-9_./-]+")
HEX = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")
COUNTER = re.compile(r"([a-z][a-z0-9_]*)=(0|[1-9][0-9]*)")

# The immutable unrun draft fails before touching a requested output.
# Only exact active physical ancestry and all twelve actual rows may seal it.
DIRECT = json.loads(r'''{
  "source": "9d46014415cc14351fc1866efad2e93a98594f08",
  "tree": "a61ff5d861acd7ce8a5371f408a65d0ce47db8d6",
  "parent": "0b5e0269abb535c341b7318bd20e9531c859e14b",
  "source_mapping": "Exact active direct model used measured private paths; the named gate freshly projects the optional selector and preserves exact published P126 preparation.",
  "assets": {
    "hw/scripts/derive_p127_failed_route_custody_selector.py": [
      "04426cfb449bc820e0ffbd08951ab86eb4563fb3",
      "a702c20bf88ab0630893ff4a2d9be13755f03b5850be33d53d3630859bd1b88a"
    ],
    "hw/scripts/derive_p127_stock_route_custody_top.py": [
      "0efc530f26d28327a2c499fd42d1763d64ee324c",
      "b132d55d7736362c49a612d85729a3e62967e442a22587e985c2af8b3c85ec4e"
    ],
    "hw/scripts/derive_p127_stock_route_custody_board.py": [
      "dd051c1cc497dc2e9861e9deab565ab5fe5851e8",
      "7f7ad0e8a7c67c96373ff62b010124dbc961e7fac78fe7ef050e6099f4bf5296"
    ],
    "hw/dv/hbm_de/derive_p127_stock_route_custody_cpp.py": [
      "7a888aa124e9a19609c889c43df5f00b84031a5b",
      "61ee73488776fdd40837abb611d782273764d647f2b8c8625e46fded393bc9f8"
    ],
    "hw/rtl/dxa/v2/VX_dxa_failed_source_route_custody_owner.sv": [
      "f421d600687e820967c0f8c0af85a0654d82e813",
      "18fdb481cd3fca711f1933bc1f470a4336b143ed7ca63cb82015317fd6e29dcb"
    ]
  },
  "source_ledger": "871654729c3bafe7941e4771bcdea8dc121aa7d1bc94453d9ecd2beab53de132",
  "ordered_hdl_sha256": "d2b378bdc75d6013c7ff84388a1a33d9ac73c770bd93d0cc1058c95938fb0c4d",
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
  "explicit_hdl": 68,
  "opened_count": 204,
  "role_counts": {
    "tool": 3,
    "git": 180,
    "generated": 21
  },
  "opened_ledger": "2d212266eae52ab50dab310467b9bc11f535969932a5c3e99417301be00a1627",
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
    "p127-selector/VX_dxa_resident_source_select_failed_custody.sv",
    "p127/VX_dxa_stock_failed_source_route_custody.sv",
    "p127/tb_dxa_stock_failed_source_route_custody_top.sv",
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
  "header_sha256": "03b1fb731d270ba70524ee718c22e86dd62a1d4b7d3129ed011d40f53e602dc3",
  "binary_sha256": "4c3b202b693460401835275e6a1af96274e1ce7074b897bf85e93c39834feb2e",
  "actual_verfiles_sha256": "3cf4e94da194f32a4975a5304fedaf7a562f9a4bccb9c9ec8dc237af579351e3",
  "direct_archive_sha256": "a01c8f35ab9c92e7b0c3d6afd4f440d78b233884cb607535e76c8c69f12cd964",
  "direct_archive_member_count": 140,
  "direct_archive_members_sha256": "7098b7f796fae2d53867db2dab3cd0535b7f6800ba2118d4bca32573f4e8f506",
  "direct_archive_manifest_sha256": "c0af6be7fbbc49e26379ecc6fa4e39cb51cb52172a262b060ec25c4f5c5122f1",
  "strict_driver_log_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "compile_log_sha256": "51021aafe98e7c2a2746a2a747099013a0c7e26fbf8a562aaa86f8a90fe72fc5",
  "strict_driver_argv_sha256": "4344fcbd013a59d2c804b5be2c49e2421119e36d7191af7fd1b2f3a9c50fc624",
  "strict_driver_exit_sha256": "9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa",
  "strict_driver_inputs_sha256": "b3ab1e6e53a9ebf85adb1f78f61230b979581fa2f7ad855c4a3a82e79c2001ac",
  "original_unconsolidated_archive_sha256": "7eac7a9fd61bca697d9794ad5eaddce1dbbff4222940827dae8fac05229424c0",
  "model_artifact_count": 104,
  "model_inventory_sha256": "b2d4001d21b4a212a131186f477d0dda3a685a74ed21a5e0c935f1383a459837",
  "min_sampled_free_bytes": 11217154048,
  "max_sampled_logical_bytes": 116319173,
  "direct_deps": {
    "driver": "7cf64e4665ce695cfc63726fa8b6a15458341707562be995ce99338109c73980",
    "unity": "8fde78be6eb18eb611b02c7ef6ca300f811f726cb21bf0dabffc188acd5e0711",
    "verilated": "0fad8fae103d7072c4431bd938c94893d6130cb73d76d8624fdca8b3616f26d3",
    "verilated_threads": "ab89d9f226068b3ec5f243c50939cfba18d1fe0532a6eb7e0b8e79951627928e"
  },
  "normalized_deps": {
    "driver": "b37cec8a9a125db84bf62926a89362fb0b38fa416eb0851a9309b139fb01177f",
    "unity": "a49893e4ab8ef86ea6f59367b5def408d38684d9570639a6666c929bb8da8fc0",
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
    "selector": {
      "file": "VX_dxa_resident_source_select_failed_custody.sv",
      "stdout": {
        "edits": 9,
        "file": "VX_dxa_resident_source_select_failed_custody.sv",
        "input": "ca1c5ed4ce52b3118a899b9ceefb936343779b1297d2627c71d78ce28a8080ff",
        "inverse": true,
        "output": "8749cc545b4e0b517f1f372e2436bb200f9ffc32a65737ae70435c58181f7275"
      },
      "stdout_sha256": "e0787e85438e9351efb956926a9f76057f93e8710ee1953d07da3b8862ec8e08"
    },
    "top": {
      "file": "VX_dxa_stock_failed_source_route_custody.sv",
      "stdout": {
        "input_sha256": "ee6bbab2d7deb93e72a477fce1ee892c7f5078dde2d596c7a7df92f6f44682d1",
        "output_sha256": "5967db41e5916e2d3a352023c3f7302643a88ca5e69ec2651e93315d4fd8a5e4",
        "inverse_sites": 6,
        "added_pins": 38
      },
      "stdout_sha256": "7289fa3a316161f59de208d39df97f6084c082256e38744e9372c474d00200f1"
    },
    "board": {
      "file": "tb_dxa_stock_failed_source_route_custody_top.sv",
      "stdout": {
        "edits": 5,
        "input": "aa2c9143b6448e227ed6b1d3da2d5d9433d4d8177edb60abf10f39ff5fc25d84",
        "inverse": true,
        "output": "8d40522ecfd16cdd3bd0328b921d14e8dcaf8ba5d31aa125a0653b899510cc64",
        "product_ports": 38
      },
      "stdout_sha256": "0294d635adb005c94ee6c7f057c724e799404f8fe57908684066737dde5f819c"
    },
    "cpp": {
      "file": "tb_stock_failed_source_route_custody.cpp",
      "stdout": {
        "bytes": 275043,
        "edits": 23,
        "filename": "tb_stock_failed_source_route_custody.cpp",
        "input_sha256": "8bb83673b1feb9e98300558e2b165ce3d9ba7dc03f789f2e10006ad65e869967",
        "inverse_verified": true,
        "sha256": "358e3b772b39d350231cab541ee8f5c3bcbb537cc0df88aea87e117945d256ab"
      },
      "stdout_sha256": "ed067114db9b6b6bc77b867cf41cbec142e4c698d9d3aa2251dca13a9d56a56d"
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
    },
    "p127_route_custody": {
      "argv": [
        "--p127-route-custody"
      ],
      "checks": 103294,
      "cycles": 1895,
      "exit_code": 0,
      "stdout_sha256": "0d25a288a2ed5a4f6e19b0115f57fe829e584a448eca60b3a163612f4cad81f2"
    },
    "p127_bad_p126_denied": {
      "argv": [
        "--p127-bad-p126-denied"
      ],
      "checks": 103286,
      "cycles": 1895,
      "exit_code": 0,
      "stdout_sha256": "a1fae851d842510bfb9d1e9b6fc4a8dc27f2bf3a95561b0cbdf8d6770308990b"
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
  "native_checks": 1225217,
  "direct_exit_ledger_sha256": "e0ec97e7a1c1f42f2cf80a6235ff5eb243b98f2f9b2b776274d6e73a833b3fba"
}''')
P127_WITNESSES = json.loads(r'''{
  "p127_route_custody": {
    "p124_status": 0,
    "p125_status": 0,
    "p126_status": 0,
    "p126_result_paid": 1,
    "p126_paid_at": 1873,
    "p126_held": 8,
    "p126_takes": 1,
    "p126_acks": 1,
    "route_proof_books": 1,
    "admin_commands": 1,
    "admin_command_at": 1874,
    "route_takes": 1,
    "route_take_at": 1875,
    "route_transition_at": 1876,
    "route_acks": 1,
    "route_ack_at": 1877,
    "route_results": 1,
    "route_result_at": 1886,
    "route_result_held": 8,
    "route_status": 0,
    "denied_bad_p126_hold": 0,
    "route_failed": 1,
    "retained_route_mask": 2,
    "retained_scope_live": 1,
    "retained_slot": 1,
    "retained_source_epoch": 32,
    "retained_group_epoch": 256,
    "retained_member_seq": 282166466510977,
    "retained_source_base": 12416,
    "retained_source_end": 12544,
    "retained_meta_base": 12800,
    "retained_meta_end": 12928,
    "retained_binder_failed": 1,
    "retained_binder_parked": 0,
    "retained_adapter_active": 1,
    "retained_adapter_quarantined": 1,
    "retained_lender_prepared": 1,
    "retained_lender_loaned": 0,
    "retained_lender_failed_held": 2,
    "retained_lender_write_mask": 15,
    "retained_lender_b_paid": 3,
    "retained_lender_leases": 3,
    "peer_qualified": 1,
    "original_revoked": 2,
    "old_phy_writes": 2,
    "old_phy_reads": 2,
    "arm_held": 8,
    "retry_held": 8,
    "release_a": 0,
    "release_b": 0
  },
  "p127_bad_p126_denied": {
    "p124_status": 0,
    "p125_status": 0,
    "p126_status": 1,
    "p126_result_paid": 1,
    "p126_paid_at": 1870,
    "p126_held": 8,
    "p126_takes": 0,
    "p126_acks": 0,
    "route_proof_books": 0,
    "admin_commands": 0,
    "admin_command_at": 0,
    "route_takes": 0,
    "route_take_at": 0,
    "route_transition_at": 0,
    "route_acks": 0,
    "route_ack_at": 0,
    "route_results": 0,
    "route_result_at": 0,
    "route_result_held": 0,
    "route_status": 0,
    "denied_bad_p126_hold": 16,
    "route_failed": 0,
    "retained_route_mask": 2,
    "retained_scope_live": 1,
    "retained_slot": 1,
    "retained_source_epoch": 32,
    "retained_group_epoch": 256,
    "retained_member_seq": 282166466510977,
    "retained_source_base": 12416,
    "retained_source_end": 12544,
    "retained_meta_base": 12800,
    "retained_meta_end": 12928,
    "retained_binder_failed": 0,
    "retained_binder_parked": 1,
    "retained_adapter_active": 1,
    "retained_adapter_quarantined": 1,
    "retained_lender_prepared": 1,
    "retained_lender_loaned": 0,
    "retained_lender_failed_held": 2,
    "retained_lender_write_mask": 15,
    "retained_lender_b_paid": 3,
    "retained_lender_leases": 3,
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
    """Exact provenance, fresh execution or retained-route evidence refused."""


def require(ok, why):
    if not ok:
        raise GateError(why)


def sha(body):
    return sha256(body).hexdigest()


def old_workflow():
    path = ROOT / ANCESTOR
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical published P126 policy")
    body = path.read_bytes()
    require(sha(body) == ANCESTOR_SHA, "published P126 runner changed")
    p126 = {"__file__": str(path), "__name__": "_p127_published_p126_policy"}
    exec(compile(body, str(path), "exec", dont_inherit=True), p126)
    require(p126["ROOT"] == ROOT and p126["RUNNER"] == ANCESTOR and p126["MODES"] == EARLIER_MODES,
            "different exact published P126 source scope or ordered modes")
    old = p126["old_workflow"]()
    p120 = old[1][1][3]
    require(p120["git_blob"](path) == ANCESTOR_GIT, "wrong exact P126 runner Git object")
    return p126, old, p126["measured_seal"](old), body


def active_roles(p126, previous):
    replaced = {f'{p126["DIR"]}/VX_{p126["TARGET"]}.sv', f'{p126["DIR"]}/{p126["TOP"]}.sv'}
    current = {f"{DIR}/{OUTPUTS[key]}" for key in ("top", "board")} | {f'{SELECTOR_DIR}/{OUTPUTS["selector"]}'}
    old = set(previous["active_generated_roles"])
    require(replaced <= old and current.isdisjoint(old), "wrong previous generated top/board roles")
    return sorted((old - replaced) | current)


def measured_seal(lineage):
    p126, old, previous, _ = lineage
    p120 = old[1][1][3]
    d = DIRECT
    require(isinstance(d, dict), "P127 exact active twelve-mode direct measurement is not sealed")
    keys = ("source_ledger", "ordered_hdl_sha256", "opened_ledger", "header_sha256", "model_inventory_sha256",
            "binary_sha256", "actual_verfiles_sha256", "direct_archive_sha256", "direct_exit_ledger_sha256",
            "direct_archive_members_sha256", "direct_archive_manifest_sha256", "compile_log_sha256",
            "strict_driver_log_sha256", "strict_driver_argv_sha256", "strict_driver_exit_sha256",
            "strict_driver_inputs_sha256", "original_unconsolidated_archive_sha256")
    expected = previous["role_counts"] | {"generated": previous["role_counts"]["generated"] + 1}
    require(all(HEX.fullmatch(d.get(key, "")) for key in keys)
            and all(OID.fullmatch(d.get(key, "")) for key in ("source", "tree", "parent"))
            and d["parent"] == PARENT and d["source"] != PARENT
            and d["explicit_hdl"] == previous["explicit_hdl"] + 1
            and d["role_counts"] == expected and d["opened_count"] == sum(expected.values())
            and d["active_generated_roles"] == active_roles(p126, previous)
            and d["ordered_includes"] == previous["ordered_includes"]
            and d["warning_blocks"] == list(p120["WARNING_BLOCKS"]) == previous["warning_blocks"]
            and d["min_sampled_free_bytes"] >= p120["POLL"][2]
            and 0 < d["max_sampled_logical_bytes"] <= p120["NATIVE_CAP"]
            and 0 < d["model_artifact_count"] < d["direct_archive_member_count"]
            and d["strict_driver_log_sha256"] == sha(b"")
            and d["strict_driver_exit_sha256"] == sha(b"0\n")
            and d["direct_archive_sha256"] != d["original_unconsolidated_archive_sha256"],
            "unbound exact active sources, files opened, diagnostics or resource receipts")
    require(set(d["assets"]) == {OWNER, *GENERATORS.values()}
            and all(len(pair) == 2 and OID.fullmatch(pair[0]) and HEX.fullmatch(pair[1])
                    for pair in d["assets"].values())
            and set(d["recipe"]) == GENERATORS.keys()
            and all(HEX.fullmatch(entry["stdout_sha256"]) for entry in d["recipe"].values())
            and all(d[name].keys() == old[1][1][1]["DEPS"] for name in ("dep_count", "direct_deps", "normalized_deps"))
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
    require(isinstance(P127_WITNESSES, dict) and tuple(P127_WITNESSES) == tuple(ROUTE_MODES)
            and all(witness and all(COUNTER.fullmatch(f"{key}={value}") for key, value in witness.items())
                    for witness in P127_WITNESSES.values()), "unsealed actual dedicated selector observations")
    for mode, row in P127_WITNESSES.items():
        check_route_receipt(mode, row)
    return d


def check_route_receipt(mode, row):
    success = mode == "p127_route_custody"
    common = {
        "p124_status": 0, "p125_status": 0, "p126_status": 0 if success else 1, "p126_result_paid": 1,
        "route_failed": int(success), "retained_route_mask": 2, "retained_scope_live": 1, "retained_slot": 1,
        "retained_binder_failed": int(success), "retained_binder_parked": int(not success),
        "retained_adapter_active": 1, "retained_adapter_quarantined": 1, "retained_lender_prepared": 1,
        "retained_lender_loaned": 0, "retained_lender_failed_held": 2, "retained_lender_write_mask": 15,
        "retained_lender_b_paid": 3, "retained_lender_leases": 3, "peer_qualified": 1, "original_revoked": 2,
        "old_phy_writes": 2, "old_phy_reads": 2, "release_a": 0, "release_b": 0,
    }
    paid = ("p126_takes", "p126_acks", "route_proof_books", "admin_commands", "route_takes",
            "route_acks", "route_results")
    require(all(row.get(k) == v for k, v in common.items()) and all(row.get(k) == int(success) for k in paid)
            and all(row.get(k, 0) > 0 for k in ("p126_paid_at", "retained_group_epoch", "retained_source_epoch"))
            and all(row.get(k, 0) >= 8 for k in ("p126_held", "arm_held", "retry_held")),
            f"{mode}: lost actual predecessor distinction, protected route, lender or peer")
    sb, se, mb, me = (row.get(k, -1) for k in ("retained_source_base", "retained_source_end",
                     "retained_meta_base", "retained_meta_end"))
    seq = row.get("retained_member_seq", 0)
    lo, hi = seq & ((1 << 32) - 1), seq >> 32
    require(0 < lo < (1 << 32) and 0 < hi < (1 << 32) and lo != hi
            and 0 <= sb < se <= (1 << 31) and 0 <= mb < me <= (1 << 31)
            and (sb & 127) == 0 and (mb & 63) == 0 and se - sb == me - mb == 128
            and (se <= mb or me <= sb), "actual retained scope lost exact role membership or legal paired windows")
    at = ("admin_command_at", "route_take_at", "route_transition_at", "route_ack_at", "route_result_at")
    times = [row.get(key, -1) for key in at]
    if success:
        edges = [row["p126_paid_at"], *times]
        require(all(lhs < rhs for lhs, rhs in zip(edges, edges[1:]))
                and row.get("route_result_held", 0) >= 8 and row.get("route_status") == 0
                and row.get("denied_bad_p126_hold") == 0,
                "missing ordered actual route take, raw transition, typed ACK, or held public result")
    else:
        require(times == [0] * len(at) and row.get("route_result_held") == 0
                and row.get("denied_bad_p126_hold", 0) > 0,
                "real previously paid P126 BAD_COMMAND was credited as selector authority")


def source_inventory(lineage, p112, p106, p105, direct):
    p126, old, previous, _ = lineage
    p120 = old[1][1][3]
    policies, _, old_files, old_seen = p126["source_inventory"](old, p112, p106, p105, previous)
    additions = direct["assets"]
    require(len(old_seen) == len(old_files) == 294 and RUNNER not in old_seen
            and old_seen.keys().isdisjoint(additions), "unbound exact published P126 path closure")
    pins = old_seen | {key: stamp[1] for key, stamp in additions.items()}
    files = old_files | {key: p105["canonical"](ROOT / key) for key in (*additions, RUNNER)}
    seen = p105["stable_paths"](files)
    require(len(pins) == 299 and len(seen) == len(files) == 300 and seen == {**pins, RUNNER: seen[RUNNER]}
            and all(p120["git_blob"](files[key]) == stamp[0] for key, stamp in additions.items())
            and p105["ledger"](pins) == direct["source_ledger"],
            "new P127 or inherited exact tracked sources changed")
    return policies, pins, files, seen


def probes(lineage, p112, p106, p105, p103, out, rs, receipt, phase):
    p126, old, _, _ = lineage
    probe, before = p126["probes"](old, p112, p106, p105, p103, out, rs, receipt, phase)
    split = before.index("lint")
    baseline = tuple("simulate-" + mode.replace("_", "-") for mode in EARLIER_MODES)
    tail = ("git-root-after", "git-head-after", "git-status-after", "git-index-after")
    require(len(before) == 110 and split == 92 and before[split-len(p126["STEPS"]):split] == p126["STEPS"]
            and before[split:] == ("lint", "translate", "strict-driver", "compile", *baseline, *tail),
            "inexact published P126 fresh prepare/actual native envelope")
    new = tuple("simulate-" + mode.replace("_", "-") for mode in ROUTE_MODES)
    plan = (*before[:split], *STEPS, *before[split:-len(tail)], *new, *tail)
    require(len(plan) == len(set(plan)) == 116, "ambiguous twelve-mode fresh subprocess schedule")
    probe.plan = plan
    return probe, plan


def prepare(lineage, p112, p106, p105, project, pins, policies, direct):
    p126, old, previous, _ = lineage
    p123 = old[1][1][0]
    base, includes, old_cpp, inherited, wsu, core = p126["prepare"](
        old, p112, p106, p105, project, pins, policies, previous)
    require(len(base) == len(set(base)) == previous["explicit_hdl"]
            and len(inherited) == len(previous["active_generated_roles"])
            and (len(project.generated), len(project.generated_ledger())) == (55, 98),
            "wrong exact freshly generated P126 prerequisite preparations")
    ancestor = project.out / p126["DIR"]
    old_top = ancestor / ("VX_" + p126["TARGET"] + ".sv")
    old_board = ancestor / (p126["TOP"] + ".sv")
    old_selector = ROOT / OLD_SELECTOR
    require(p105["digest"](p105["canonical"](old_selector)) == OLD_SELECTOR_SHA,
            "missing exact tracked P105 resident source selector")
    require(project.probe.env.get("PYTHONDONTWRITEBYTECODE") == "1"
            and "PYTHONPATH" not in project.probe.env, "unexpected projector import environment")
    outdir, selectdir, cppdir = (project.out / name for name in (DIR, SELECTOR_DIR, CPP_DIR))
    outdir.mkdir()
    selectdir.mkdir()
    expected, fresh = {}, {}
    top_generator = p105["canonical"](ROOT / GENERATORS["top"])
    require(top_generator.parent == ROOT / "hw/scripts", "noncanonical exact board import scope")
    for role, source in (("selector", old_selector), ("top", old_top), ("board", old_board), ("cpp", old_cpp)):
        producer = p105["canonical"](ROOT / GENERATORS[role])
        source = p105["canonical"](source)
        require(p105["digest"](producer) == pins[GENERATORS[role]], "changed pinned P127 generator")
        pin, name = direct["recipe"][role], OUTPUTS[role]
        record = pin["stdout"]
        count_key = "inverse_sites" if role == "top" else "edits"
        require(pin["file"] == name and type(record[count_key]) is int and record[count_key] > 0,
                "changed projected filename or exact inverse count")
        if role == "top":
            require(set(record) == {"input_sha256", "output_sha256", "inverse_sites", "added_pins"}
                    and type(record["added_pins"]) is int and record["added_pins"] > 0
                    and record["added_pins"] == direct["recipe"]["board"]["stdout"]["product_ports"],
                    "unbound exact top inverse and matching passive board ports")
            incoming, outgoing, destination = record["input_sha256"], record["output_sha256"], outdir / name
        elif role == "cpp":
            require(set(record) == {"bytes", "edits", "filename", "input_sha256", "inverse_verified", "sha256"}
                    and record["filename"] == name and type(record["bytes"]) is int and record["bytes"] > 0
                    and record["inverse_verified"] is True and not cppdir.exists(), "unbound C++ inverse")
            incoming, outgoing, destination = record["input_sha256"], record["sha256"], cppdir
        else:
            require(record["inverse"] is True and (role != "selector" or record["file"] == name),
                    "unbound HDL inverse")
            incoming, outgoing = record["input"], record["output"]
            destination = (selectdir if role == "selector" else outdir) / name
        require(HEX.fullmatch(outgoing) and p105["digest"](source) == incoming,
                "changed exact predecessor projection input")
        if role == "board":
            command = (project.python, "-I", "-S", "-B", "-c", p123["ISOLATED_DV"],
                       top_generator.parent, top_generator.stem, pins[GENERATORS["top"]], producer,
                       pins[GENERATORS["board"]], source, destination)
        else:
            command = (project.python, "-I", "-S", "-B", producer, source, destination)
        raw = project.probe.step("derive-p127-" + role, command, timeout=35, exact_stdout=pin["stdout_sha256"])
        require(json.loads(raw) == record, "changed exact inverse-projector receipt")
        expected[name] = outgoing
    selector = project.remember(selectdir, {OUTPUTS["selector"]: expected.pop(OUTPUTS["selector"])})[OUTPUTS["selector"]]
    cpp = project.remember(cppdir, {CPP: expected.pop(CPP)})[CPP]
    require(cpp.stat().st_size == direct["recipe"]["cpp"]["stdout"]["bytes"], "changed compiled C++ byte count")
    fresh = project.remember(outdir, expected)

    swaps = {old_selector: selector, old_top: fresh[OUTPUTS["top"]], old_board: fresh[OUTPUTS["board"]]}
    require(len(swaps) == 3 and swaps.keys() <= set(base) and swaps.keys() & set(inherited) == {old_top, old_board}
            and (base[45], base[55], base[58]) == (old_selector, old_top, old_board)
            and ROOT / p126["OWNER"] in base, "unbound old selector/top/board ordinals or missing P126 real owner")
    hdl = (*(swaps.get(path, path) for path in base), ROOT / OWNER)
    opened = (*(swaps.get(path, path) for path in inherited), selector)
    actual_roles = sorted(path.relative_to(project.out).as_posix() for path in opened)
    require(len(hdl) == len(set(hdl)) == direct["explicit_hdl"] and len(includes) == 11
            and len(opened) == len(set(opened)) == direct["role_counts"]["generated"]
            and actual_roles == direct["active_generated_roles"]
            and (len(project.generated), len(project.generated_ledger())) == (58, 102)
            and all(SAFE.fullmatch(str(path)) for path in (*hdl, *includes, cpp)),
            "inexact actual projected selector source or fresh preparation envelope")
    return hdl, includes, cpp, opened, wsu, core


def model_helpers(lineage, direct):
    p126, old, _, _ = lineage
    # Keep the P126 compiler/tool/open/dependency controls exactly; only the
    # actual active top, generated fixture and replacement presence are new.
    local, prior_results = p126["model_helpers"](old, direct)
    local.update(TOP=TOP, MODEL=MODEL, DRIVER_ROLE=f"{CPP_DIR}/{CPP}")
    prior_opens = local["opened_inputs"]

    def opened_inputs(p105, raw, argv, pins, generated, tool_paths, rs, proof):
        found, stamps = prior_opens(p105, raw, argv, pins, generated, tool_paths, rs, proof)
        required = {"repository/" + OWNER, "repository/" + p126["OWNER"], f'{SELECTOR_DIR}/{OUTPUTS["selector"]}'}
        stale = {"repository/" + OLD_SELECTOR, f'{p126["DIR"]}/VX_{p126["TARGET"]}.sv', f'{p126["DIR"]}/{p126["TOP"]}.sv'}
        require(required <= found.keys() and stale.isdisjoint(found), "stale P105/P126 composition or absent real selector owner")
        return found, stamps

    def results(p112, mode, raw, proof):
        if mode in EARLIER_MODES:
            return prior_results(p112, mode, raw, proof)
        prefix = f"PASS {TARGET}_{ROUTE_LABELS[mode]} "
        require(raw.startswith(prefix) and raw.endswith("\n") and len(raw.splitlines()) == 1,
                f"{mode}: malformed actual selector receipt")
        row = {}
        for token in raw[len(prefix):-1].split(" "):
            field = COUNTER.fullmatch(token)
            require(field and field[1] not in row, f"{mode}: invalid or duplicate result field")
            row[field[1]] = int(field[2])
        expected = proof["modes"][mode]
        require((row["checks"], row["cycles"]) == (expected["checks"], expected["cycles"])
                and sha(raw.encode("ascii")) == expected["stdout_sha256"]
                and all(row.get(k) == v for k, v in P127_WITNESSES[mode].items()),
                f"{mode}: changed actual measured selector custody or refusal")
        check_route_receipt(mode, row)
        return row

    local["opened_inputs"] = opened_inputs
    return local, results


def actual_modes(p126, p125, probe, p112, p105, binary, before, results, direct):
    p126["actual_modes"](p125, probe, p112, p105, binary, before, results, direct)
    for mode, argv in ROUTE_MODES.items():
        label = "simulate-" + mode.replace("_", "-")
        require(p105["digest"](binary) == before["binary"], "different executable before actual native run")
        raw = probe.step(label, (binary, *argv), timeout=30)
        row = results(p112, mode, raw, direct)
        changed = {"duplicate_pass": raw + raw}
        for key in P127_WITNESSES[mode]:
            token = f" {key}={row[key]}"
            changed["changed_" + key] = raw.replace(token, token + "1", 1)
        require(all(body != raw for body in changed.values()), "unexercised selector receipt parser control")
        controls = p105["parse_controls"](lambda body: results(p112, mode, body, direct), changed)
        require(p105["digest"](binary) == before["binary"], "different executable after actual native run")
        probe.receipt["modes"][mode] = {
            "argv": list(argv), "counts": row, "binary_sha256": before["binary"],
            "stdout_sha256": probe.steps[label]["log_sha256"], "rejected_result_controls": controls,
        }


def verify(args, out, receipt, phase, lineage, direct):
    p126, old, _, _ = lineage
    p125, p125_args, _, _ = old
    p124, inherited_args, _, raw = p125_args
    # The original P124 configured I/O/safety/compile body is authenticated
    # by the authenticated P125 lineage. Carry through its earlier two
    # reversible archive cardinalities, substituting only the new 102.
    text = raw.decode("ascii")
    nodes = [node for node in ast.parse(text).body if isinstance(node, ast.FunctionDef) and node.name == "verify"]
    require(len(nodes) == 1, "missing exact inherited configured-build body")
    source = ast.get_source_segment(text, nodes[0])
    stamps = tuple(f'    count = direct["model_artifact_count"] + {n}' for n in (89, 94, 98, 102))
    require(source.count(stamps[0]) == 1 and all(mark not in source for mark in stamps[1:]),
            "different actual configured generated archive cardinality")
    projected = [source]
    for before, after in zip(stamps, stamps[1:]):
        body = projected[-1].replace(before, after, 1)
        require(body.count(after) == 1 and body.replace(after, before, 1) == projected[-1],
                "inexact inverse of configured archive count step")
        projected.append(body)
    prior_source, bound_source = projected[-2:]
    receipt["configured_policy_projection"] = {
        "parent_sha256": ANCESTOR_SHA, "base_policy_sha256": p125["ANCESTOR_SHA"],
        "before_sha256": sha(prior_source.encode("ascii")), "after_sha256": sha(bound_source.encode("ascii")),
        "inverse_verified": True,
    }
    model, results = model_helpers(lineage, direct)
    bound = dict(p124, TOP=TOP, TARGET=TARGET, MODEL=MODEL, DIR=DIR, CPP_DIR=CPP_DIR, CPP=CPP,
        MODES=MODES, ANCESTOR_SHA=ANCESTOR_SHA, actual_modes=lambda *params: actual_modes(p126, p125, *params),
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
               "scope": "Optional transition of one retained failed selector route, with no source or group release.",
               "steps": {}, "modes": {}, "outcome": "fail", "separate_unit_and_causal_control_checks_counted": False,
               "separate_late_dcr_control_counted": False}
    try:
        lineage = old_workflow()
        direct = measured_seal(lineage)
        if args.verify_seal_only:
            print("P127 active direct evidence SEALED")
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
        print(f"P127 failed-source route custody [{phase[0]}]: {exc}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    if out is not None:
        with (out / "summary.json").open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    print(f"P127 failed-source route custody {receipt['outcome'].upper()}")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
