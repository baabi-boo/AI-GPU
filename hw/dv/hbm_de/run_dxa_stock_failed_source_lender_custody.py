#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh optional custody of one failed retained 128-byte source lender."""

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
RUNNER = f"{DV}/run_dxa_stock_failed_source_lender_custody.py"
ANCESTOR = f"{DV}/run_dxa_stock_failed_source_window_maintenance.py"
ANCESTOR_SHA = "ec739ae71ae76dcc720fc2f42f024dfe9b210167e63a6918ea8a8e91f45985aa"
ANCESTOR_GIT = "536cae8a15cabf587520d6dde14875dfadebb74b"
PARENT = "2edc9bb499127994c7d725df112c02cad695a8a7"
TARGET = "dxa_stock_failed_source_lender_custody"
MAKE_TARGET = "wave16-dxa-stock-failed-source-lender-custody"
TOP = "tb_" + TARGET + "_top"
MODEL = "V" + TOP
DIR = "p125"
LOWER_DIR = "p125-lender"
CPP_DIR = "p125-cpp"
CPP = "tb_stock_failed_source_lender_custody.cpp"
OWNER = f"{RTL}/VX_dxa_failed_source_lender_custody_owner.sv"
OLD_LOWER = f"{RTL}/VX_dxa_v2_guarded_host_fill_burst_owner.sv"
OLD_PAIR = f"{RTL}/VX_dxa_v2_guarded_host_fill_pair.sv"
GENERATORS = {
    "lender": "hw/scripts/derive_p125_failed_held_lender.py",
    "top": "hw/scripts/derive_p125_stock_lender_custody_top.py",
    "board": "hw/scripts/derive_p125_stock_lender_custody_board.py",
    "cpp": f"{DV}/derive_p125_stock_lender_custody_cpp.py",
}
OUTPUTS = {
    "owner": "VX_dxa_fill_burst_owner_failed_hold.sv", "pair": "VX_dxa_fill_pair_failed_hold.sv",
    "top": "VX_" + TARGET + ".sv", "board": TOP + ".sv", "cpp": CPP,
}
STEPS = tuple("derive-p125-" + name for name in GENERATORS)
EARLIER_MODES = {
    "mounted": (),
    "upper_b_audit_mismatch": ("--upper-b-audit-mismatch",),
    "upper_b_read_media_error": ("--upper-b-read-media-error",),
    "wrong_first": ("--wrong-first",),
    "p124_maintenance": ("--p124-maintenance",),
    "p124_upper_write_media_error": ("--p124-upper-write-media-error",),
}
CUSTODY_MODES = {
    "p125_custody": ("--p125-custody",),
    "p125_write_error_denied": ("--p125-write-error-denied",),
}
CUSTODY_LABELS = {"p125_custody": "mounted", "p125_write_error_denied": "write_error_denied"}
MODES = EARLIER_MODES | CUSTODY_MODES
SAFE = re.compile(r"/[A-Za-z0-9_./-]+")
HEX = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")
COUNTER = re.compile(r"([a-z][a-z0-9_]*)=(0|[1-9][0-9]*)")

# Exact active P125 native evidence only. The inactive compatibility run,
# old separate late-DCR, unit tests and causal mutations do not qualify.
DIRECT = json.loads(r'''{
  "source": "6f409eb836820089b0bfd1ec8aed9b2900fb0377",
  "tree": "a6efd01696ae0f7b19d5dbf33eb86d9c64750c43",
  "parent": "2edc9bb499127994c7d725df112c02cad695a8a7",
  "source_mapping": "Exact active direct model used measured private paths; the named gate freshly projects both lenders and the unchanged published P124 ancestry.",
  "assets": {
    "hw/scripts/derive_p125_failed_held_lender.py": [
      "e9ce65d4c15481fc00dc10265619e6d20cff3474",
      "e483b86220682228f43c9be594839a57b73da9fe421179f85ac8a27cf59d7bf9"
    ],
    "hw/scripts/derive_p125_stock_lender_custody_top.py": [
      "c27015c83176c2914038e2c0a894928b7586b043",
      "1fcfaf4f627fc1f58497da83c701e01425e7ba51a7d18bbd8afab54774b67f13"
    ],
    "hw/scripts/derive_p125_stock_lender_custody_board.py": [
      "0b1771a8230eca9ee38625bf529b1bf2a4242d27",
      "776699298090d71808cf3af8b3278a611a0c0843551ebd01f422830afcd210f7"
    ],
    "hw/dv/hbm_de/derive_p125_stock_lender_custody_cpp.py": [
      "aa0234d73b9d49ed6136385b06509c7e45ad73b3",
      "367bec1ecf7d76ec15dc3c20e6128285ddf4d468bdf23ccede745d3ad5d9f935"
    ],
    "hw/rtl/dxa/v2/VX_dxa_failed_source_lender_custody_owner.sv": [
      "50b8025eec02faf5e44f5ff76f26d08bad168124",
      "9d9ff6239825472a661b358ba30e45a07f76291dfd312e993ed463d920d7e36a"
    ]
  },
  "source_ledger": "86496eca22e375bc4d0488dbedffad579244d57175aba1b054ee82dcbcc22561",
  "ordered_hdl_sha256": "426647dc55e8ea285c2dc24cbd97298a8d711cd2f400b6a1f6185842c6012c45",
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
  "explicit_hdl": 66,
  "opened_count": 202,
  "role_counts": {
    "tool": 3,
    "git": 179,
    "generated": 20
  },
  "opened_ledger": "20c6cda6c136971d5e25b66d2605621f994504b8af3978ed0fea29090a3f715f",
  "active_generated_roles": [
    "configured/hw/VX_config.vh",
    "configured/hw/VX_types.vh",
    "p102-filter/VX_hbm3e_guarded_exchange_burst_write_filter.sv",
    "p105-prod/VX_dxa_v2_guarded_host_loan_pair_bind_resident128.sv",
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
    "p125/VX_dxa_stock_failed_source_lender_custody.sv",
    "p125/tb_dxa_stock_failed_source_lender_custody_top.sv",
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
  "header_sha256": "cf1937f3d28af813ee80baf75f672761909af8734ac3fc8d313b9c517698e677",
  "binary_sha256": "05387507858403e6cba59b071c48a5c65af60af4a3e35c5b28e3771d101251d5",
  "actual_verfiles_sha256": "ffe0df82038d2da7b5172fa3e67c4d0f703ab48b7e0c33c1901eea2a5ecbbaed",
  "direct_archive_sha256": "e61109b4e2a78e04f0dfc56f671f2a38e1368756a84cb5096073bd7ff8ab78cb",
  "direct_archive_member_count": 129,
  "direct_archive_members_sha256": "2229c2f86058d73dbaf4ca474c7a13fced5bbf380e6b132661d4b45f4c559f5b",
  "direct_archive_manifest_sha256": "35bfc9f62f7af40fc3c708553e9ec0b242ce475e211d85b93c26921ce935cb9b",
  "strict_driver_log_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "compile_log_sha256": "06dd70e227ed10ea4f05ea63ef61b60f0f640244a5d5d6e6c82c5c31a52b2078",
  "model_artifact_count": 104,
  "model_inventory_sha256": "248b3cc1226ec92c9c234254e1b2d76ab6f5de001016eed7812b7129cacb5f77",
  "min_sampled_free_bytes": 11102056448,
  "max_sampled_logical_bytes": 115463714,
  "direct_deps": {
    "driver": "fdc05925a4244842c115ccf0b2e406bfc43673c5bf5647d675dcc75523f6a160",
    "unity": "69a1a7e5b4c0955856b3172c7554174652dd0d8f7a41d8bae9ae39f988708bb5",
    "verilated": "0fad8fae103d7072c4431bd938c94893d6130cb73d76d8624fdca8b3616f26d3",
    "verilated_threads": "ab89d9f226068b3ec5f243c50939cfba18d1fe0532a6eb7e0b8e79951627928e"
  },
  "normalized_deps": {
    "driver": "ffeced5865d14ac7375715a7ec9dd95ced8f2f5818eb5539055acfd960cd4ee9",
    "unity": "9a40b90f191aa98e8e36df3698424d6db21f787fef7e4e9f405c2f1d38738e0b",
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
    "lender": {
      "stdout": {
        "owner": {
          "edits": 7,
          "file": "VX_dxa_fill_burst_owner_failed_hold.sv",
          "input": "4113fc5f768ad6d6099945933ec62253bae115dcad1063214c1e63adeccfcda6",
          "inverse": true,
          "output": "e5fdc8e816ba976bb1f5c100d021100d6af4af9447965a2eb9585bc9eae42619"
        },
        "pair": {
          "edits": 6,
          "file": "VX_dxa_fill_pair_failed_hold.sv",
          "input": "14bf14d78e0644e331792cc665f5ad47a70ac7b4dc2c6b0dd5de8dc5375631b6",
          "inverse": true,
          "output": "48e3cc4ea4904f0fc5390bc62757e435025a826c6a8916ad266814a0abb82a01"
        }
      },
      "stdout_sha256": "5e1b3db1d208523875fbd588170cd2cc64775c760da8fe0b3f5dac9bfbdb7fba"
    },
    "top": {
      "file": "VX_dxa_stock_failed_source_lender_custody.sv",
      "stdout": {
        "edits": 5,
        "input": "d5a0ae5ef1f2a304bb5462d88e8cbc1cd7847e10374a78251a17a50266d856c7",
        "inverse": true,
        "output": "9422f58634cdf0d4419d86439b2a3eddcf75df628850dec65de248f1d6d4eddc"
      },
      "stdout_sha256": "ee91d93388aa536b154ef4cbcbf35124f527a04f8b02dbe3a127b8413d4e871a"
    },
    "board": {
      "file": "tb_dxa_stock_failed_source_lender_custody_top.sv",
      "stdout": {
        "edits": 5,
        "input": "613bf708e5c3a90143a43e2c1214b7d069d4524d86efb1bdaf7acd4dfefc513f",
        "inverse": true,
        "output": "ca641f312fd64602acf1f04b0eab617f1e27e50d2e6f11e3194a839de8899b2a",
        "product_ports": 30
      },
      "stdout_sha256": "f3c091f0b4c0794236da919d0add7c672bf27c061dc41dc6735dd2d0195cbf8a"
    },
    "cpp": {
      "file": "tb_stock_failed_source_lender_custody.cpp",
      "stdout": {
        "bytes": 232562,
        "edits": 19,
        "filename": "tb_stock_failed_source_lender_custody.cpp",
        "input_sha256": "0147ef99dba6403fc87157b4e9cfc12485d65d34b094a3f121858b0205044799",
        "inverse_verified": true,
        "sha256": "4b8393caff9b2fb5dd01c25fad01b898f4fab8ff532613cbaac10213f5cc7cf8"
      },
      "stdout_sha256": "0b9599b6dd02a06debafa1473483164b4971eebcd6b49a337e6591c5e62891f3"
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
  "native_checks": 812835,
  "direct_exit_ledger_sha256": "69a6be6b630a500d69f15867454b6d28084de2a9891e556743224fa8f92e4c0f"
}''')
P125_WITNESSES = json.loads(r'''{
  "p125_custody": {
    "p124_status": 0,
    "p124_paid_at": 1847,
    "p124_writes": 2,
    "p124_reads": 2,
    "p124_errors": 0,
    "p124_write_paid": 3,
    "p124_write_confirmed": 3,
    "p124_verified": 3,
    "custody_proof_books": 1,
    "admin_predecessor_held": 8,
    "admin_command_at": 1848,
    "admin_commands": 1,
    "lender_take_at": 1849,
    "lender_takes": 1,
    "lender_transition_at": 1850,
    "lower_ack_at": 1851,
    "lower_acks": 1,
    "custody_result_at": 1860,
    "custody_results": 1,
    "custody_result_held": 8,
    "custody_status": 0,
    "bad_write_admin_safe_hold": 0,
    "denied_arm_at_cmd": 1,
    "denied_arm_at_take": 1,
    "denied_arm_at_transition": 1,
    "denied_arm_at_ack": 1,
    "lender_prepared_before": 3,
    "lender_prepared_after": 1,
    "lender_loaned_before": 2,
    "lender_loaned_after": 0,
    "failed_held_before": 0,
    "failed_held_after": 2,
    "retained_write_mask": 15,
    "retained_b_paid": 3,
    "retained_leases": 3,
    "peer_qualified": 1,
    "original_revoked": 2,
    "rearm_held": 8,
    "retry_held": 8,
    "release_a": 0,
    "release_b": 0
  },
  "p125_write_error_denied": {
    "p124_status": 3,
    "p124_paid_at": 1724,
    "p124_writes": 2,
    "p124_reads": 0,
    "p124_errors": 1,
    "p124_write_paid": 3,
    "p124_write_confirmed": 1,
    "p124_verified": 0,
    "custody_proof_books": 0,
    "admin_predecessor_held": 8,
    "admin_command_at": 0,
    "admin_commands": 0,
    "lender_take_at": 0,
    "lender_takes": 0,
    "lender_transition_at": 0,
    "lower_ack_at": 0,
    "lower_acks": 0,
    "custody_result_at": 0,
    "custody_results": 0,
    "custody_result_held": 0,
    "custody_status": 0,
    "bad_write_admin_safe_hold": 16,
    "denied_arm_at_cmd": 0,
    "denied_arm_at_take": 0,
    "denied_arm_at_transition": 0,
    "denied_arm_at_ack": 0,
    "lender_prepared_before": 3,
    "lender_prepared_after": 3,
    "lender_loaned_before": 2,
    "lender_loaned_after": 2,
    "failed_held_before": 0,
    "failed_held_after": 0,
    "retained_write_mask": 15,
    "retained_b_paid": 3,
    "retained_leases": 3,
    "peer_qualified": 1,
    "original_revoked": 2,
    "rearm_held": 8,
    "retry_held": 8,
    "release_a": 0,
    "release_b": 0
  }
}''')


class GateError(RuntimeError):
    """A source, subprocess or actual result failed this bounded gate."""


def require(ok, why):
    if not ok:
        raise GateError(why)


def sha(body):
    return sha256(body).hexdigest()


def old_workflow():
    path = ROOT / ANCESTOR
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical published P124 policy")
    body = path.read_bytes()
    require(sha(body) == ANCESTOR_SHA, "published P124 runner changed")
    p124 = {"__file__": str(path), "__name__": "_p125_private_p124_workflow"}
    exec(compile(body, str(path), "exec", dont_inherit=True), p124)
    require(p124["ROOT"] == ROOT and p124["RUNNER"] == ANCESTOR and p124["MODES"] == EARLIER_MODES,
            "different exact published P124 profile")
    antecedent = p124["old_workflow"]()
    p123, p122, _, p120, _, _, p123_direct = antecedent
    require(p120["git_blob"](path) == ANCESTOR_GIT, "wrong exact P124 runner Git object")
    return p124, antecedent, p124["measured_seal"](p123, p122, p120, p123_direct), body


def active_roles(p124, previous):
    replaced = {f'{p124["DIR"]}/VX_{p124["TARGET"]}.sv', f'{p124["DIR"]}/{p124["TOP"]}.sv'}
    current = {f"{DIR}/{OUTPUTS[key]}" for key in ("top", "board")}
    current |= {f"{LOWER_DIR}/{OUTPUTS[key]}" for key in ("owner", "pair")}
    prior = set(previous["active_generated_roles"])
    require(replaced <= prior and current.isdisjoint(prior), "unbound P124 replaced generation")
    return sorted((prior - replaced) | current)


def measured_seal(lineage):
    p124, antecedent, previous, _ = lineage
    p120 = antecedent[3]
    d = DIRECT
    require(isinstance(d, dict), "P125 active eight-mode direct measurement is not sealed")
    hashes = ("source_ledger", "ordered_hdl_sha256", "opened_ledger", "header_sha256",
              "model_inventory_sha256", "binary_sha256", "actual_verfiles_sha256",
              "direct_archive_sha256", "direct_exit_ledger_sha256", "direct_archive_members_sha256",
              "direct_archive_manifest_sha256", "compile_log_sha256", "strict_driver_log_sha256")
    roles = previous["role_counts"] | {"git": previous["role_counts"]["git"] - 1,
                                     "generated": previous["role_counts"]["generated"] + 2}
    require(all(HEX.fullmatch(d.get(key, "")) for key in hashes)
            and all(OID.fullmatch(d.get(key, "")) for key in ("source", "tree", "parent"))
            and d["parent"] == PARENT and d["source"] != PARENT
            and d["explicit_hdl"] == previous["explicit_hdl"] + 1
            and d["role_counts"] == roles and d["opened_count"] == sum(roles.values())
            and d["active_generated_roles"] == active_roles(p124, previous)
            and d["ordered_includes"] == previous["ordered_includes"]
            and d["warning_blocks"] == list(p120["WARNING_BLOCKS"]) == previous["warning_blocks"]
            and d["min_sampled_free_bytes"] >= p120["POLL"][2]
            and 0 < d["max_sampled_logical_bytes"] <= p120["NATIVE_CAP"]
            and 0 < d["model_artifact_count"] < d["direct_archive_member_count"],
            "unbound active source/actual open/resource/warning reference")
    require(set(d["assets"]) == {OWNER, *GENERATORS.values()}
            and all(len(stamps) == 2 and OID.fullmatch(stamps[0]) and HEX.fullmatch(stamps[1])
                    for stamps in d["assets"].values())
            and set(d["recipe"]) == GENERATORS.keys()
            and all(HEX.fullmatch(entry["stdout_sha256"]) for entry in d["recipe"].values())
            and all(d[key].keys() == antecedent[1]["DEPS"] for key in ("dep_count", "direct_deps", "normalized_deps"))
            and all(HEX.fullmatch(stamp) for key in ("direct_deps", "normalized_deps") for stamp in d[key].values()),
            "unbound projected sources, inverse evidence or compiler inventory")
    require(tuple(d["modes"]) == tuple(MODES)
            and all(entry["argv"] == list(MODES[key]) and entry["exit_code"] == 0
                    and entry["checks"] > 0 and entry["cycles"] > 0 and HEX.fullmatch(entry["stdout_sha256"])
                    for key, entry in d["modes"].items())
            and sum(entry["checks"] for entry in d["modes"].values()) == d["native_checks"]
            and d["separate_p123_late_dcr"] == previous["separate_p123_late_dcr"]
            and d["separate_p123_late_dcr"]["counted_in_named"] is False,
            "unsealed primary mode reference or mixed separate late-DCR evidence")
    require(isinstance(P125_WITNESSES, dict) and tuple(P125_WITNESSES) == tuple(CUSTODY_MODES)
            and all(witness and all(COUNTER.fullmatch(f"{key}={value}") for key, value in witness.items())
                    for witness in P125_WITNESSES.values()), "unsealed dedicated custody observations")
    for mode, witness in P125_WITNESSES.items():
        check_custody_receipt(mode, witness)
    return d


def check_custody_receipt(mode, row):
    accepted = mode == "p125_custody"
    common = {
        "p124_status": 0 if accepted else 3, "p124_writes": 2, "p124_reads": 2 if accepted else 0,
        "p124_errors": 0 if accepted else 1, "p124_write_paid": 3,
        "p124_write_confirmed": 3 if accepted else 1, "p124_verified": 3 if accepted else 0,
        "retained_write_mask": 15, "retained_b_paid": 3, "retained_leases": 3,
        "peer_qualified": 1, "original_revoked": 2, "release_a": 0, "release_b": 0,
    }
    stages = ("custody_proof_books", "admin_commands", "lender_takes", "lower_acks", "custody_results",
              "denied_arm_at_cmd", "denied_arm_at_take", "denied_arm_at_transition", "denied_arm_at_ack")
    require(all(row.get(key) == value for key, value in common.items())
            and all(row.get(stage) == int(accepted) for stage in stages)
            and all(row.get(key, 0) > 0 for key in (
                "p124_paid_at", "admin_predecessor_held", "rearm_held", "retry_held")),
            f"{mode}: wrong P124 prerequisite, lender payment, denied ARM, or retained peer/lease")
    edges = ("admin_command_at", "lender_take_at", "lender_transition_at", "lower_ack_at", "custody_result_at")
    times = [row.get(key, -1) for key in edges]
    if accepted:
        begin = [row["p124_paid_at"], *times]
        require(all(begin[i] < begin[i+1] for i in range(len(begin)-1))
                and row.get("admin_predecessor_held", 0) > 0 and row.get("custody_result_held", 0) > 0
                and row.get("custody_status") == 0
                and all(row.get(key) == value for key, value in {
                    "lender_prepared_before": 3, "lender_prepared_after": 1,
                    "lender_loaned_before": 2, "lender_loaned_after": 0,
                    "failed_held_before": 0, "failed_held_after": 2,
                }.items()), "custody: missing distinct actual selected-only apply/transition/ACK/order")
    else:
        require(times == [0] * len(edges) and row.get("custody_result_held") == 0
                and row.get("bad_write_admin_safe_hold", 0) > 0
                and all(row.get(key) == value for key, value in {
                    "lender_prepared_before": 3, "lender_prepared_after": 3,
                    "lender_loaned_before": 2, "lender_loaned_after": 2,
                    "failed_held_before": 0, "failed_held_after": 0,
                }.items()),
                "failed upper WRITE authorized custody, changed real records, or lacked current-safe denial")


def source_inventory(lineage, p112, p106, p105, direct):
    p124, antecedent, _, _ = lineage
    p120 = antecedent[3]
    policies, _, old_files, old_seen = p124["source_inventory"](antecedent, p112, p106, p105, lineage[2])
    additions = direct["assets"]
    require(len(old_seen) == len(old_files) == 282 and RUNNER not in old_seen
            and old_seen.keys().isdisjoint(additions), "unbound exact P124 source scope")
    pins = old_seen | {key: stamp[1] for key, stamp in additions.items()}
    files = old_files | {key: p105["canonical"](ROOT / key) for key in (*additions, RUNNER)}
    seen = p105["stable_paths"](files)
    require(len(pins) == 287 and len(seen) == len(files) == 288
            and seen == {**pins, RUNNER: seen[RUNNER]}
            and all(p120["git_blob"](files[key]) == stamp[0] for key, stamp in additions.items())
            and p105["ledger"](pins) == direct["source_ledger"], "new or inherited tracked source changed")
    return policies, pins, files, seen


def probes(lineage, p112, p106, p105, p103, out, rs, receipt, phase):
    p124, antecedent, _, _ = lineage
    probe, before = p124["probes"](antecedent, p112, p106, p105, p103, out, rs, receipt, phase)
    split = before.index("lint")
    baseline = tuple("simulate-" + mode.replace("_", "-") for mode in EARLIER_MODES)
    after = ("git-root-after", "git-head-after", "git-status-after", "git-index-after")
    require(len(before) == 98 and split == 84
            and before[split-len(p124["STEPS"]):split] == p124["STEPS"]
            and before[split:] == ("lint", "translate", "strict-driver", "compile", *baseline, *after),
            "changed inherited generator/native subprocess envelope")
    added = tuple("simulate-" + mode.replace("_", "-") for mode in CUSTODY_MODES)
    plan = (*before[:split], *STEPS, *before[split:-len(after)], *added, *after)
    require(len(plan) == len(set(plan)) == 104, "ambiguous primary eight-mode subprocess plan")
    probe.plan = plan
    return probe, plan


def require_projection(p105, record, source):
    require(record["inverse"] is True and type(record["edits"]) is int and record["edits"] > 0
            and HEX.fullmatch(record["output"])
            and p105["digest"](p105["canonical"](source)) == record["input"], "unbound exact inverse source")


def prepare(lineage, p112, p106, p105, project, pins, policies, direct):
    p124, antecedent, previous, _ = lineage
    p123 = antecedent[0]
    base, includes, old_cpp, inherited, wsu, core = p124["prepare"](
        antecedent, p112, p106, p105, project, pins, policies, previous
    )
    require(len(base) == len(set(base)) == previous["explicit_hdl"]
            and len(inherited) == len(previous["active_generated_roles"])
            and (len(project.generated), len(project.generated_ledger())) == (49, 89),
            "wrong actual freshly generated P124 preparation")
    ancestor = project.out / p124["DIR"]
    old_top, old_board = ancestor / ("VX_" + p124["TARGET"] + ".sv"), ancestor / (p124["TOP"] + ".sv")
    lowerdir, outdir, cppdir = (project.out / dirname for dirname in (LOWER_DIR, DIR, CPP_DIR))
    require(project.probe.env.get("PYTHONDONTWRITEBYTECODE") == "1"
            and "PYTHONPATH" not in project.probe.env, "unexpected generator import environment")
    recipe = direct["recipe"]
    lender = recipe["lender"]["stdout"]
    old_lowers = {"owner": ROOT / OLD_LOWER, "pair": ROOT / OLD_PAIR}
    require(set(lender) == old_lowers.keys(), "wrong exact joint lender inverse")
    for role, path in old_lowers.items():
        require(lender[role]["file"] == OUTPUTS[role], "wrong generated lender basename")
        require_projection(p105, lender[role], path)
    raw = project.probe.step("derive-p125-lender", (project.python, "-I", "-S", "-B",
        ROOT / GENERATORS["lender"], old_lowers["owner"], old_lowers["pair"], lowerdir),
        timeout=35, exact_stdout=recipe["lender"]["stdout_sha256"])
    require(json.loads(raw) == lender, "changed actual joint lender inverse receipt")
    fresh_lower = project.remember(lowerdir, {pin["file"]: pin["output"] for pin in lender.values()})

    outdir.mkdir()
    expected = {}
    top_projector = p105["canonical"](ROOT / GENERATORS["top"])
    require(top_projector.parent == ROOT / "hw/scripts", "noncanonical exact board import scope")
    for role, source in (("top", old_top), ("board", old_board)):
        record, name = recipe[role]["stdout"], OUTPUTS[role]
        require(recipe[role]["file"] == name, "different projected top/board basename")
        require_projection(p105, record, source)
        emitter = p105["canonical"](ROOT / GENERATORS[role])
        if role == "board":
            invocation = (project.python, "-I", "-S", "-B", "-c", p123["ISOLATED_DV"],
                top_projector.parent, top_projector.stem, pins[GENERATORS["top"]], emitter,
                pins[GENERATORS["board"]], source, outdir / name)
        else:
            invocation = (project.python, "-I", "-S", "-B", emitter, source, outdir / name)
        text = project.probe.step("derive-p125-" + role, invocation, timeout=35,
                                  exact_stdout=recipe[role]["stdout_sha256"])
        require(json.loads(text) == record, "changed actual top/board inverse projection receipt")
        expected[name] = record["output"]
    fresh = project.remember(outdir, expected)

    cpp_pin = recipe["cpp"]
    record = cpp_pin["stdout"]
    require(cpp_pin["file"] == CPP and record["filename"] == CPP and record["inverse_verified"] is True
            and type(record["bytes"]) is int and record["bytes"] > 0
            and type(record["edits"]) is int and record["edits"] > 0 and HEX.fullmatch(record["sha256"])
            and p105["digest"](p105["canonical"](old_cpp)) == record["input_sha256"] and not cppdir.exists(),
            "unbound exact C++ projection input, inverse or fresh output")
    text = project.probe.step("derive-p125-cpp", (project.python, "-I", "-S", "-B",
        ROOT / GENERATORS["cpp"], old_cpp, cppdir), timeout=35, exact_stdout=cpp_pin["stdout_sha256"])
    require(json.loads(text) == record, "changed actual C++ inverse projection receipt")
    cpp = project.remember(cppdir, {CPP: record["sha256"]})[CPP]
    require(cpp.stat().st_size == record["bytes"], "actual generated C++ bytes differ")

    swaps = {old_lowers[key]: fresh_lower[OUTPUTS[key]] for key in old_lowers}
    swaps.update({old_top: fresh[OUTPUTS["top"]], old_board: fresh[OUTPUTS["board"]]})
    require(len(swaps) == 4 and swaps.keys() <= set(base) and swaps.keys() & set(inherited) == {old_top, old_board}
            and (base[41], base[44], base[55], base[58]) == (ROOT / OLD_LOWER, ROOT / OLD_PAIR, old_top, old_board)
            and ROOT / p124["OWNER"] in base, "wrong fresh P124 replaced ordinals or missing older actual owner")
    hdl = (*(swaps.get(path, path) for path in base), ROOT / OWNER)
    opened = (*(swaps.get(path, path) for path in inherited), fresh_lower[OUTPUTS["owner"]], fresh_lower[OUTPUTS["pair"]])
    require(len(hdl) == len(set(hdl)) == direct["explicit_hdl"] and len(includes) == 11
            and sorted(path.relative_to(project.out).as_posix() for path in opened) == direct["active_generated_roles"]
            and len(opened) == len(set(opened)) == direct["role_counts"]["generated"]
            and (len(project.generated), len(project.generated_ledger())) == (52, 94)
            and all(SAFE.fullmatch(str(path)) for path in (*hdl, *includes, cpp)),
            "wrong actual P125 active physical source or generation envelope")
    return hdl, includes, cpp, opened, wsu, core


def model_helpers(lineage, direct):
    p124, antecedent, _, _ = lineage
    p123, p122, p121, p120, _, _, _ = antecedent
    rebind = p122["rebind"]
    scoped = dict(p122, TARGET=TARGET, TOP=TOP, MODEL=MODEL, DIR=DIR, CPP=CPP, OWNER=OWNER,
                  OLD_OWNER=p122["OWNER"], EXPECTED_OPENS=direct["role_counts"])
    local, _ = rebind(p122, scoped, "model_helpers")(p121, p120)
    local["DRIVER_ROLE"] = f"{CPP_DIR}/{CPP}"
    prior_opens = local["opened_inputs"]
    _, prior_results = p124["model_helpers"](antecedent, direct)

    def opened_inputs(p105, raw, argv, pins, generated, tool_paths, rs, proof):
        found, stamps = prior_opens(p105, raw, argv, pins, generated, tool_paths, rs, proof)
        required = {"repository/" + name for name in (OWNER, p124["OWNER"], p123["OWNER"], p122["OWNER"], p121["OWNER"])}
        required |= {f"{LOWER_DIR}/{OUTPUTS[key]}" for key in ("owner", "pair")}
        stale = {"repository/" + OLD_LOWER, "repository/" + OLD_PAIR,
                 f'{p124["DIR"]}/VX_{p124["TARGET"]}.sv', f'{p124["DIR"]}/{p124["TOP"]}.sv'}
        require(required <= found.keys() and stale.isdisjoint(found),
                "old lender/composition opened or actual retained custody cone incomplete")
        return found, stamps

    def results(p112, mode, raw, proof):
        if mode in EARLIER_MODES:
            return prior_results(p112, mode, raw, proof)
        prefix = f"PASS {TARGET}_{CUSTODY_LABELS[mode]} "
        require(raw.startswith(prefix) and raw.endswith("\n") and len(raw.splitlines()) == 1,
                f"{mode}: malformed actual custody receipt")
        row = {}
        for text in raw[len(prefix):-1].split(" "):
            field = COUNTER.fullmatch(text)
            require(field and field[1] not in row, f"{mode}: duplicate or invalid actual result field")
            row[field[1]] = int(field[2])
        expected = proof["modes"][mode]
        require((row["checks"], row["cycles"]) == (expected["checks"], expected["cycles"])
                and sha(raw.encode("ascii")) == expected["stdout_sha256"]
                and all(row.get(key) == value for key, value in P125_WITNESSES[mode].items()),
                f"{mode}: different measured primary custody/refusal receipt")
        check_custody_receipt(mode, row)
        return row

    local["opened_inputs"] = opened_inputs
    return local, results


def actual_modes(probe, p112, p105, binary, before, results, direct):
    for mode, argv in MODES.items():
        label = "simulate-" + mode.replace("_", "-")
        require(p105["digest"](binary) == before["binary"], "different executable before actual native run")
        raw = probe.step(label, (binary, *argv), timeout=30)
        row = results(p112, mode, raw, direct)
        if mode in EARLIER_MODES:
            keys = ("release_b", "snapshot_dispose", "snapshot_dispose_ack") if "snapshot_dispose" in row else ("checks",)
        else:
            keys = tuple(P125_WITNESSES[mode])
        changed = {"duplicate_pass": raw + raw}
        for key in keys:
            token = f" {key}={row[key]}"
            changed["changed_" + key] = raw.replace(token, token + "1", 1)
        require(all(body != raw for body in changed.values()), "unexercised result parser control")
        controls = p105["parse_controls"](lambda body: results(p112, mode, body, direct), changed)
        require(p105["digest"](binary) == before["binary"], "different executable after actual native run")
        probe.receipt["modes"][mode] = {
            "argv": list(argv), "counts": row, "binary_sha256": before["binary"],
            "stdout_sha256": probe.steps[label]["log_sha256"], "rejected_result_controls": controls,
        }


def verify(args, out, receipt, phase, lineage, direct):
    p124, antecedent, _, raw = lineage
    # The authenticated verify io/safety/compile/archive body stays exact
    # except its fixed fresh generated-member inventory. The callbacks
    # below provide P125's verified preparation, slots and actual modes.
    text = raw.decode("ascii")
    nodes = [node for node in ast.parse(text).body if isinstance(node, ast.FunctionDef) and node.name == "verify"]
    require(len(nodes) == 1, "missing exact inherited configured-build body")
    source = ast.get_source_segment(text, nodes[0])
    before, after = ('    count = direct["model_artifact_count"] + 89',
                     '    count = direct["model_artifact_count"] + 94')
    require(source.count(before) == 1 and after not in source, "different inherited generated archive count")
    bound_source = source.replace(before, after, 1)
    require(bound_source.count(after) == 1 and bound_source.replace(after, before, 1) == source,
            "inexact inverse of inherited archive count projection")
    receipt["configured_policy_projection"] = {
        "parent_sha256": ANCESTOR_SHA, "before_sha256": sha(source.encode("ascii")),
        "after_sha256": sha(bound_source.encode("ascii")), "inverse_verified": True,
    }
    model, results = model_helpers(lineage, direct)
    bound = dict(p124, TOP=TOP, TARGET=TARGET, MODEL=MODEL, DIR=DIR, CPP_DIR=CPP_DIR, CPP=CPP,
        MODES=MODES, ANCESTOR_SHA=ANCESTOR_SHA, actual_modes=actual_modes,
        source_inventory=lambda _old, *params: source_inventory(lineage, *params),
        probes=lambda _old, *params: probes(lineage, *params),
        prepare=lambda _old, *params: prepare(lineage, *params),
        model_helpers=lambda _old, _direct: (model, results))
    exec(compile(bound_source, p124["__file__"], "exec", dont_inherit=True), bound)
    bound["verify"](args, out, receipt, phase, antecedent, direct)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    phase, out = ["preflight"], None
    receipt = {"schema_version": 1, "target": MAKE_TARGET,
               "scope": "Optional selected failed lender held in custody; no source release, allocation or reuse.",
               "steps": {}, "modes": {}, "outcome": "fail", "separate_unit_and_causal_control_checks_counted": False,
               "separate_late_dcr_control_counted": False}
    try:
        lineage = old_workflow()
        direct = measured_seal(lineage)
        target = args.out_dir.resolve()
        require(target == args.out_dir.absolute() and SAFE.fullmatch(str(target))
                and not target.is_relative_to(ROOT), "requires a canonical out-of-checkout path")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "requires a fresh empty output directory")
        out = target
        verify(args, out, receipt, phase, lineage, direct)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError,
            tarfile.TarError) as exc:
        receipt["failure"] = {"phase": phase[0], "reason": str(exc), "code": getattr(exc, "code", "unqualified")}
        print(f"P125 failed-source lender custody [{phase[0]}]: {exc}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    if out is not None:
        with (out / "summary.json").open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    print(f"P125 failed-source lender custody {receipt['outcome'].upper()}")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
