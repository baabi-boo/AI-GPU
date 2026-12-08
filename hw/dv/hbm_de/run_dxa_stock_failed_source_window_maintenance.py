#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh optional guarded c8 maintenance of one quarantined source window."""

import argparse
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
RUNNER = f"{DV}/run_dxa_stock_failed_source_window_maintenance.py"
ANCESTOR = f"{DV}/run_dxa_stock_failed_source_audit_revoke.py"
ANCESTOR_SHA = "0f19759750114506581ea03fc4e03d481417a2f82fd26738411692e0e7e2a44a"
ANCESTOR_GIT = "86360ef780929551ed6f1f02ffa08f5f81c54271"
PARENT = "645b35b210f1b61d2aec7ad866ecb78abce864fa"
TARGET = "dxa_stock_failed_source_window_maintenance"
MAKE_TARGET = "wave16-dxa-stock-failed-source-window-maintenance"
TOP = "tb_" + TARGET + "_top"
MODEL = "V" + TOP
DIR = "p124"
CPP_DIR = "p124-cpp"
CPP = "tb_stock_failed_source_window_maintenance.cpp"
OWNER = f"{RTL}/VX_dxa_failed_source_zero_maintenance_owner.sv"
GENERATORS = {
    "top": "hw/scripts/derive_p124_stock_window_maintenance_top.py",
    "board": "hw/scripts/derive_p124_stock_window_maintenance_board.py",
    "cpp": f"{DV}/derive_p124_stock_maintenance_cpp.py",
}
OUTPUTS = {"top": "VX_" + TARGET + ".sv", "board": TOP + ".sv", "cpp": CPP}
STEPS = tuple("derive-p124-" + name for name in GENERATORS)
LEGACY = {
    "mounted": (),
    "upper_b_audit_mismatch": ("--upper-b-audit-mismatch",),
    "upper_b_read_media_error": ("--upper-b-read-media-error",),
    "wrong_first": ("--wrong-first",),
}
MAINTENANCE = {
    "p124_maintenance": ("--p124-maintenance",),
    "p124_upper_write_media_error": ("--p124-upper-write-media-error",),
}
MAINTENANCE_LABEL = {
    "p124_maintenance": "mounted",
    "p124_upper_write_media_error": "upper_write_media_error",
}
MODES = LEGACY | MAINTENANCE
SAFE = re.compile(r"/[A-Za-z0-9_./-]+")
HEX = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")
COUNTER = re.compile(r"([a-z][a-z0-9_]*)=(0|[1-9][0-9]*)")

# Do not substitute maintenance-disabled smoke, late-DCR or causal controls.
# No file/argument can override the sealed actual six-mode direct reference.
DIRECT = json.loads(r'''{
  "source": "e85358484becd4eb2307c9de3f7b08fee64131c9",
  "tree": "6bc3f7c76ce3740cae63ab19d9d457f148d6f709",
  "parent": "645b35b210f1b61d2aec7ad866ecb78abce864fa",
  "source_mapping": "Exact active direct model used measured private paths; the named gate regenerates all tracked assets and the unchanged published P123 closure.",
  "assets": {
    "hw/scripts/derive_p124_stock_window_maintenance_top.py": [
      "b4d2e499944705a1fb13811e876f0ad12ca27826",
      "b7a37a86c518c5b3062d8142d3955661490a0590800080a703c9f8849691a341"
    ],
    "hw/scripts/derive_p124_stock_window_maintenance_board.py": [
      "93ce1b83f0ffa51320dcb890879686e8f1b97d62",
      "141a600ab47d124212082a9ada061bfccb201b6fb072c6256d13ea353321ad0b"
    ],
    "hw/dv/hbm_de/derive_p124_stock_maintenance_cpp.py": [
      "d7dc8fee5a057a18658b3e488db26754f7e714c9",
      "bc0819f324e7585e3000f88e19e6abdfb284267cc5df2485a72e29a59203ae3a"
    ],
    "hw/rtl/dxa/v2/VX_dxa_failed_source_zero_maintenance_owner.sv": [
      "f6702d2524786e6d056ff6251675963f89acce23",
      "7adeafe46f14728b8d540a30a43a9a31ac5418c553caea0a5bcf834f304d287e"
    ]
  },
  "source_ledger": "021051c7ce06f7f7ebc5bbbe65aa92736192d149637808894015cbba1d26853d",
  "ordered_hdl_sha256": "e03ead1944424012d8c371d6adfe6a31ecb7d48e5c26277687d79d0a4079ac18",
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
  "explicit_hdl": 65,
  "opened_count": 201,
  "role_counts": {
    "tool": 3,
    "git": 180,
    "generated": 18
  },
  "opened_ledger": "0779e365142898b63f990ec62732a61976a726d1141707b70b78dc46c28e20b7",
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
    "p124/VX_dxa_stock_failed_source_window_maintenance.sv",
    "p124/tb_dxa_stock_failed_source_window_maintenance_top.sv",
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
  "header_sha256": "46505e12d4201bdde5ac67a3db0c6c12f2b71c188738e636e6f67cbbe8bbcb0f",
  "binary_sha256": "3a223a92ec0d6e7ed2d67381cfea5c754eeadb1466ba057990a7abcc60c499a4",
  "actual_verfiles_sha256": "07619213379e597c9d5b16d1b5980d3875b80e3aeb04a1322881a8bf3c4f0d65",
  "direct_archive_sha256": "1b87df2b0fb4bb590405f42f2659397dd5695f2070c6a72a73e0d0464d7ea225",
  "direct_archive_member_count": 125,
  "direct_archive_members_sha256": "27008c36f08959eca9a22bc2bf45b2e725c9c27a2f783a2fd3a5c8d79b1a5e19",
  "direct_archive_manifest_sha256": "b8bf9f9f46f2a719b5de5271aa3e194d450f94c4722b19e88b9549dccf9db1cd",
  "strict_driver_log_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "compile_log_sha256": "12da3734f5badb3dc38b8ed76bdb99216ff1241b263897146c92a7b8cea45df6",
  "model_artifact_count": 104,
  "model_inventory_sha256": "e925f34d03111d9ae6b6e0725f023886ab1d9d6730d66978f26cf13112881b5f",
  "min_sampled_free_bytes": 11122872320,
  "max_sampled_logical_bytes": 115920169,
  "direct_deps": {
    "driver": "a9b281db6b3045a9323bf7b4c04f432d7d12b392c44638427531b9ecea37c76f",
    "unity": "91503b5276b2c7a1b5dc88e9269d33a30585f07e59f5872ce70259463dfde221",
    "verilated": "0fad8fae103d7072c4431bd938c94893d6130cb73d76d8624fdca8b3616f26d3",
    "verilated_threads": "ab89d9f226068b3ec5f243c50939cfba18d1fe0532a6eb7e0b8e79951627928e"
  },
  "normalized_deps": {
    "driver": "dc4bc6d7b0549db281580d5f38b735f62137c678c17a98b84e15230a1e4ac4a9",
    "unity": "c85fc9a098ed43aed84d3622bbcf99f791e2f44889ac8efd61e367bda9f8107d",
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
    "top": {
      "file": "VX_dxa_stock_failed_source_window_maintenance.sv",
      "stdout": {
        "edits": 7,
        "input": "b44bb29ce5e8c641773af1c40ad57b1e82eff5a0ac4990686898d2b2b986f897",
        "inverse": true,
        "output": "d5a0ae5ef1f2a304bb5462d88e8cbc1cd7847e10374a78251a17a50266d856c7"
      },
      "stdout_sha256": "2d364e6fcd25bf2e7f11f9b3c5ce4ec469315a86d2014049db0cca1a68d0b22c"
    },
    "board": {
      "file": "tb_dxa_stock_failed_source_window_maintenance_top.sv",
      "stdout": {
        "edits": 13,
        "input": "000fbd47a633ffcdecdf968bcc4e4a7350f85c4ab6db2bc2255c0095bbe58b7f",
        "inverse": true,
        "output": "613bf708e5c3a90143a43e2c1214b7d069d4524d86efb1bdaf7acd4dfefc513f",
        "product_ports": 28,
        "product_ports_sha256": "49fbc57a5c751975f8e920a9c95f693f9e5da10ef8b15f309300e5e24f9f8913"
      },
      "stdout_sha256": "e041181ceade2327ab0731b16ff1fb014588bc23bdcb5688d44f421da6065e38"
    },
    "cpp": {
      "file": "tb_stock_failed_source_window_maintenance.cpp",
      "stdout": {
        "bytes": 213232,
        "edits": 19,
        "filename": "tb_stock_failed_source_window_maintenance.cpp",
        "input_sha256": "93d50e658804e7b156bc8cf8bb2a87ae3dc4f3a390b80e6f7d8bc897af8ac6a7",
        "inverse_verified": true,
        "sha256": "0147ef99dba6403fc87157b4e9cfc12485d65d34b094a3f121858b0205044799"
      },
      "stdout_sha256": "cf71f46a6aa465dc6ab1b369e9e854170db65160613ce4aa67fc7ddb9f050d42"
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
  "native_checks": 610487,
  "direct_exit_ledger_sha256": "7039585fb0e60d7e7a9374610abf50cc352908fbc0324f447d0cbca410eda0b9"
}''')

# Exact dedicated C++ counter names and meanings are sealed after observing
# the new active direct run, not inferred from the older disabled c8 fixture.
P124_WITNESSES = json.loads(r'''{
  "p124_maintenance": {
    "original_reads": 8,
    "original_writes": 6,
    "original_errors": 1,
    "original_native": 14,
    "original_guard": 14,
    "original_decoded": 37,
    "original_role0_bytes": 32,
    "original_role2_bytes": 32,
    "p123_paid": 1,
    "snapshot_dispose": 1,
    "snapshot_dispose_ack": 1,
    "snapshot_dispose_held": 9,
    "release_a": 0,
    "release_b": 0,
    "p123_paid_at": 1579,
    "maintenance_cmd_at": 1580,
    "maintenance_predecessor_held": 8,
    "maintenance_commands": 1,
    "maintenance_phy_writes": 2,
    "maintenance_phy_reads": 2,
    "maintenance_phy_errors": 0,
    "maintenance_native": 4,
    "maintenance_guard": 4,
    "held_w0": 8,
    "held_w1": 8,
    "held_r0": 8,
    "held_r1": 8,
    "typed_status": 0,
    "write_issued_mask": 3,
    "write_paid_mask": 3,
    "write_confirmed_mask": 3,
    "read_issued_mask": 3,
    "read_paid_mask": 3,
    "verified_mask": 3,
    "typed_results": 1,
    "typed_held": 8,
    "retry_held": 8,
    "peer_qualified": 1,
    "retained_leases": 3,
    "original_revoked": 2
  },
  "p124_upper_write_media_error": {
    "original_reads": 8,
    "original_writes": 6,
    "original_errors": 1,
    "original_native": 14,
    "original_guard": 14,
    "original_decoded": 37,
    "original_role0_bytes": 32,
    "original_role2_bytes": 32,
    "p123_paid": 1,
    "snapshot_dispose": 1,
    "snapshot_dispose_ack": 1,
    "snapshot_dispose_held": 9,
    "release_a": 0,
    "release_b": 0,
    "p123_paid_at": 1579,
    "maintenance_cmd_at": 1580,
    "maintenance_predecessor_held": 8,
    "maintenance_commands": 1,
    "maintenance_phy_writes": 2,
    "maintenance_phy_reads": 0,
    "maintenance_phy_errors": 1,
    "maintenance_native": 2,
    "maintenance_guard": 2,
    "held_w0": 8,
    "held_w1": 8,
    "held_r0": 0,
    "held_r1": 0,
    "typed_status": 3,
    "write_issued_mask": 3,
    "write_paid_mask": 3,
    "write_confirmed_mask": 1,
    "read_issued_mask": 0,
    "read_paid_mask": 0,
    "verified_mask": 0,
    "typed_results": 1,
    "typed_held": 8,
    "retry_held": 8,
    "peer_qualified": 1,
    "retained_leases": 3,
    "original_revoked": 2
  }
}''')


class GateError(RuntimeError):
    """A frozen input or current result is outside the verified scope."""


def require(ok, why):
    if not ok:
        raise GateError(why)


def sha(body):
    return sha256(body).hexdigest()


def old_workflow():
    path = ROOT / ANCESTOR
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical published P123 policy")
    body = path.read_bytes()
    require(sha(body) == ANCESTOR_SHA, "published P123 runner changed")
    p123 = {"__file__": str(path), "__name__": "_p124_private_p123_workflow"}
    exec(compile(body, str(path), "exec", dont_inherit=True), p123)
    require(p123["ROOT"] == ROOT and p123["RUNNER"] == ANCESTOR and p123["MODES"] == LEGACY,
            "different published P123 profile")
    p122, p121, p120, p121_direct, p122_direct = p123["old_workflow"]()
    require(p120["git_blob"](path) == ANCESTOR_GIT, "wrong exact P123 runner Git object")
    p123_direct = p123["measured_seal"](p122, p120, p122_direct)
    return p123, p122, p121, p120, p121_direct, p122_direct, p123_direct


def active_roles(p123, previous):
    replaced = {f'{p123["DIR"]}/VX_{p123["TARGET"]}.sv', f'{p123["DIR"]}/{p123["TOP"]}.sv'}
    current = {f"{DIR}/{OUTPUTS[key]}" for key in ("top", "board")}
    prior = set(previous["active_generated_roles"])
    require(replaced <= prior and current.isdisjoint(prior), "unbound P123 replacement set")
    return sorted((prior - replaced) | current)


def measured_seal(p123, p122, p120, previous):
    d = DIRECT
    require(isinstance(d, dict), "P124 active six-mode direct measurement is not sealed")
    hashes = ("source_ledger", "ordered_hdl_sha256", "opened_ledger", "header_sha256",
              "model_inventory_sha256", "binary_sha256", "actual_verfiles_sha256",
              "direct_archive_sha256", "direct_exit_ledger_sha256", "direct_archive_members_sha256",
              "direct_archive_manifest_sha256", "compile_log_sha256", "strict_driver_log_sha256")
    roles = previous["role_counts"] | {"git": previous["role_counts"]["git"] + 1}
    require(all(HEX.fullmatch(d.get(key, "")) for key in hashes)
            and all(OID.fullmatch(d.get(key, "")) for key in ("source", "tree", "parent"))
            and d["parent"] == PARENT and d["source"] != PARENT
            and d["explicit_hdl"] == previous["explicit_hdl"] + 1
            and d["role_counts"] == roles and d["opened_count"] == sum(roles.values())
            and d["active_generated_roles"] == active_roles(p123, previous)
            and d["ordered_includes"] == previous["ordered_includes"]
            and d["warning_blocks"] == list(p120["WARNING_BLOCKS"]) == previous["warning_blocks"]
            and d["min_sampled_free_bytes"] >= p120["POLL"][2]
            and 0 < d["max_sampled_logical_bytes"] <= p120["NATIVE_CAP"]
            and 0 < d["model_artifact_count"] < d["direct_archive_member_count"],
            "unbound direct source/actual open/resource/warning evidence")
    require(set(d["assets"]) == {OWNER, *GENERATORS.values()}
            and all(len(stamps) == 2 and OID.fullmatch(stamps[0]) and HEX.fullmatch(stamps[1])
                    for stamps in d["assets"].values())
            and set(d["recipe"]) == GENERATORS.keys()
            and all(HEX.fullmatch(entry["stdout_sha256"]) for entry in d["recipe"].values())
            and all(d[key].keys() == p122["DEPS"] for key in ("dep_count", "direct_deps", "normalized_deps"))
            and all(HEX.fullmatch(stamp) for key in ("direct_deps", "normalized_deps") for stamp in d[key].values()),
            "unbound projected sources/inverses or compiler dependency closure")
    require(tuple(d["modes"]) == tuple(MODES)
            and all(entry["argv"] == list(MODES[key]) and entry["exit_code"] == 0
                    and entry["checks"] > 0 and entry["cycles"] > 0 and HEX.fullmatch(entry["stdout_sha256"])
                    for key, entry in d["modes"].items())
            and sum(entry["checks"] for entry in d["modes"].values()) == d["native_checks"],
            "unsealed or incomplete exact six mounted mode receipts")
    require(isinstance(P124_WITNESSES, dict) and tuple(P124_WITNESSES) == tuple(MAINTENANCE)
            and all(witness and all(COUNTER.fullmatch(f"{key}={value}") for key, value in witness.items())
                    for witness in P124_WITNESSES.values()), "unsealed dedicated typed maintenance observations")
    for mode, witness in P124_WITNESSES.items():
        check_typed_receipt(mode, witness)
    return d


def check_typed_receipt(mode, row):
    clean = mode == "p124_maintenance"
    reads = 2 if clean else 0
    require(all(row.get(name) == n for name, n in {
        "p123_paid": 1, "snapshot_dispose": 1, "snapshot_dispose_ack": 1,
        "original_reads": 8, "original_writes": 6, "original_errors": 1,
        "original_native": 14, "original_guard": 14, "original_decoded": 37,
        "original_role0_bytes": 32, "original_role2_bytes": 32,
        "peer_qualified": 1, "retained_leases": 3, "original_revoked": 2,
        "release_a": 0, "release_b": 0, "maintenance_commands": 1,
        "maintenance_phy_writes": 2, "maintenance_phy_reads": reads,
        "maintenance_phy_errors": 0 if clean else 1, "maintenance_native": 2 + reads,
        "maintenance_guard": 2 + reads, "typed_results": 1,
        "typed_status": 0 if clean else 3, "write_issued_mask": 3, "write_paid_mask": 3,
        "write_confirmed_mask": 3 if clean else 1, "read_issued_mask": 3 if clean else 0,
        "read_paid_mask": 3 if clean else 0, "verified_mask": 3 if clean else 0,
    }.items()), f"{mode}: wrong accepted P123 debt, release, c8 physical or exact typed receipt")
    require(0 < row.get("p123_paid_at", 0) < row.get("maintenance_cmd_at", 0)
            and row.get("maintenance_predecessor_held", 0) > 0
            and row.get("snapshot_dispose_held", 0) > 0
            and row.get("typed_held", 0) > 0 and row.get("retry_held", 0) > 0
            and row.get("held_w0", 0) > 0 and row.get("held_w1", 0) > 0
            and all((row.get(key, -1) > 0 if clean else row.get(key) == 0) for key in ("held_r0", "held_r1")),
            f"{mode}: missing earlier paid revoke, held physical debt or separately held typed outcome")


def source_inventory(lineage, p112, p106, p105, direct):
    p123, p122, p121, p120, p121_direct, p122_direct, p123_direct = lineage
    policies, _, old_files, old_seen = p123["source_inventory"](
        p122, p122_direct, p121, p120, p121_direct, p112, p106, p105, p123_direct
    )
    additions = direct["assets"]
    require(len(old_seen) == len(old_files) == 277 and RUNNER not in old_seen
            and old_seen.keys().isdisjoint(additions), "unbound exact P123 source scope")
    pins = old_seen | {key: stamp[1] for key, stamp in additions.items()}
    files = old_files | {key: p105["canonical"](ROOT / key) for key in (*additions, RUNNER)}
    seen = p105["stable_paths"](files)
    require(len(pins) == 281 and len(seen) == len(files) == 282
            and seen == {**pins, RUNNER: seen[RUNNER]}
            and all(p120["git_blob"](files[key]) == stamp[0] for key, stamp in additions.items())
            and p105["ledger"](pins) == direct["source_ledger"], "new or inherited tracked source changed")
    return policies, pins, files, seen


def probes(lineage, p112, p106, p105, p103, out, rs, receipt, phase):
    p123, p122, p121, p120, _, _, _ = lineage
    probe, before = p123["probes"](p122, p121, p120, p112, p106, p105, p103, out, rs, receipt, phase)
    split = before.index("lint")
    baseline = tuple("simulate-" + mode.replace("_", "-") for mode in LEGACY)
    after = ("git-root-after", "git-head-after", "git-status-after", "git-index-after")
    require(len(before) == 93 and split == 81
            and before[split-len(p123["STEPS"]):split] == p123["STEPS"]
            and before[split:] == ("lint", "translate", "strict-driver", "compile", *baseline, *after),
            "changed inherited prepared or native subprocess scope")
    new_modes = tuple("simulate-" + mode.replace("_", "-") for mode in MAINTENANCE)
    plan = (*before[:split], *STEPS, *before[split:-len(after)], *new_modes, *after)
    require(len(plan) == len(set(plan)) == 98, "ambiguous six-mode subprocess plan")
    probe.plan = plan
    return probe, plan


def prepare(lineage, p112, p106, p105, project, pins, policies, direct):
    p123, p122, p121, p120, p121_direct, p122_direct, p123_direct = lineage
    base, includes, old_cpp, inherited, wsu, core = p123["prepare"](
        p122, p122_direct, p121, p120, p121_direct, p112, p106, p105, project, pins, policies, p123_direct
    )
    require(len(base) == len(set(base)) == p123_direct["explicit_hdl"]
            and len(inherited) == len(p123_direct["active_generated_roles"])
            and (len(project.generated), len(project.generated_ledger())) == (47, 86),
            "wrong actual freshly generated P123 preparation")
    ancestor = project.out / p123["DIR"]
    old_top, old_board = ancestor / ("VX_" + p123["TARGET"] + ".sv"), ancestor / (p123["TOP"] + ".sv")
    outdir, cppdir = project.out / DIR, project.out / CPP_DIR
    outdir.mkdir()
    require("PYTHONPATH" not in project.probe.env and project.probe.env.get("PYTHONDONTWRITEBYTECODE") == "1",
            "unexpected generator import or cache environment")
    recipe, expected = direct["recipe"], {}
    for role, source in (("top", old_top), ("board", old_board), ("cpp", old_cpp)):
        emitter = p105["canonical"](ROOT / GENERATORS[role])
        source = p105["canonical"](source)
        bound = recipe[role]
        record, filename = bound["stdout"], OUTPUTS[role]
        require(bound["file"] == filename, "wrong P124 projection filename")
        if role == "cpp":
            require(set(record) == {"bytes", "edits", "filename", "input_sha256", "inverse_verified", "sha256"}
                    and record["filename"] == filename and type(record["bytes"]) is int and record["bytes"] > 0
                    and record["inverse_verified"] is True and not cppdir.exists(),
                    "unbound exact C++ inverse producer")
            input_sha, output_sha, dest = record["input_sha256"], record["sha256"], cppdir
        else:
            require(record["inverse"] is True and set(record) >= {"input", "output", "edits", "inverse"},
                    "unbound exact HDL inverse producer")
            input_sha, output_sha, dest = record["input"], record["output"], outdir / filename
        require(type(record["edits"]) is int and record["edits"] > 0 and HEX.fullmatch(output_sha)
                and p105["digest"](source) == input_sha and p105["digest"](emitter) == pins[GENERATORS[role]],
                "changed exact preceding input/projector or unbound inverse")
        raw = project.probe.step("derive-p124-" + role,
            (project.python, "-I", "-S", "-B", emitter, source, dest),
            timeout=35, exact_stdout=bound["stdout_sha256"])
        require(json.loads(raw) == record, "changed actual P124 inverse projection receipt")
        expected[filename] = output_sha
    cpp = project.remember(cppdir, {CPP: expected.pop(CPP)})[CPP]
    require(cpp.stat().st_size == recipe["cpp"]["stdout"]["bytes"], "different exact compiled C++ byte count")
    fresh = project.remember(outdir, expected)
    swaps = {old_top: fresh[OUTPUTS["top"]], old_board: fresh[OUTPUTS["board"]]}
    require(len(swaps) == 2 and swaps.keys() <= set(base) and swaps.keys() <= set(inherited)
            and ROOT / p123["OWNER"] in base and ROOT / p122["OWNER"] in base,
            "unbound P123 composition or dropped historical typed owner")
    hdl = (*(swaps.get(path, path) for path in base), ROOT / OWNER)
    opened = tuple(swaps.get(path, path) for path in inherited)
    require(len(hdl) == len(set(hdl)) == direct["explicit_hdl"] and len(includes) == 11
            and len(opened) == len(set(opened)) == direct["role_counts"]["generated"]
            and sorted(path.relative_to(project.out).as_posix() for path in opened) == direct["active_generated_roles"]
            and (len(project.generated), len(project.generated_ledger())) == (49, 89)
            and all(SAFE.fullmatch(str(path)) for path in (*hdl, *includes, cpp)),
            "wrong exact P124 active physical source or fresh generation")
    return hdl, includes, cpp, opened, wsu, core


def model_helpers(lineage, direct):
    p123, p122, p121, p120, _, _, _ = lineage
    rebind = p122["rebind"]
    scoped = dict(p122, TARGET=TARGET, TOP=TOP, MODEL=MODEL, DIR=DIR, CPP=CPP,
                  OWNER=OWNER, OLD_OWNER=p122["OWNER"], EXPECTED_OPENS=direct["role_counts"])
    local, _ = rebind(p122, scoped, "model_helpers")(p121, p120)
    local["DRIVER_ROLE"] = f"{CPP_DIR}/{CPP}"
    prior_opens = local["opened_inputs"]
    _, prior_results = p123["model_helpers"](p122, p121, p120, direct)

    def opened_inputs(p105, raw, argv, pins, generated, tool_paths, rs, proof):
        found, stamps = prior_opens(p105, raw, argv, pins, generated, tool_paths, rs, proof)
        require({"repository/" + n for n in (OWNER, p123["OWNER"], p122["OWNER"], p121["OWNER"])} <= found.keys()
                and f'{p123["DIR"]}/{p123["AUDITOR"]}' in found
                and "repository/" + p123["OLD_AUDITOR"] not in found
                and f'{p123["DIR"]}/VX_{p123["TARGET"]}.sv' not in found
                and f'{p123["DIR"]}/{p123["TOP"]}.sv' not in found,
                "old composition opened or exact prior source/maintenance owner missing")
        return found, stamps

    def results(p112, mode, raw, proof):
        if mode in LEGACY:
            return prior_results(p112, mode, raw, proof)
        prefix = f"PASS {TARGET}_{MAINTENANCE_LABEL[mode]} "
        require(raw.startswith(prefix) and raw.endswith("\n") and len(raw.splitlines()) == 1,
                f"{mode}: malformed dedicated native receipt")
        row = {}
        for part in raw[len(prefix):-1].split(" "):
            field = COUNTER.fullmatch(part)
            require(field is not None and field[1] not in row, f"{mode}: bad or duplicate receipt field")
            row[field[1]] = int(field[2])
        expected = proof["modes"][mode]
        require((row["checks"], row["cycles"]) == (expected["checks"], expected["cycles"])
                and sha(raw.encode("ascii")) == expected["stdout_sha256"]
                and all(row.get(key) == value for key, value in P124_WITNESSES[mode].items()),
                f"{mode}: exact dedicated actual receipt or maintenance evidence changed")
        check_typed_receipt(mode, row)
        return row

    local["opened_inputs"] = opened_inputs
    return local, results


def actual_modes(probe, p112, p105, binary, before, results, direct):
    for mode, argv in MODES.items():
        label = "simulate-" + mode.replace("_", "-")
        require(p105["digest"](binary) == before["binary"], "different executable before actual native run")
        raw = probe.step(label, (binary, *argv), timeout=30)
        row = results(p112, mode, raw, direct)
        keys = (("release_b", "snapshot_dispose", "snapshot_dispose_ack", "audit_revoke_writes")
                if mode in LEGACY else tuple(P124_WITNESSES[mode]))
        changed = {"duplicate_pass": raw + raw}
        for key in keys:
            field = f" {key}={row[key]}"
            changed["changed_" + key] = raw.replace(field, field + "1", 1)
        require(all(body != raw for body in changed.values()), "unexercised exact native receipt counterfactual")
        controls = p105["parse_controls"](lambda body: results(p112, mode, body, direct), changed)
        require(p105["digest"](binary) == before["binary"], "different executable after actual native run")
        probe.receipt["modes"][mode] = {
            "argv": list(argv), "counts": row, "binary_sha256": before["binary"],
            "stdout_sha256": probe.steps[label]["log_sha256"], "rejected_result_controls": controls,
        }


def verify(args, out, receipt, phase, lineage, direct):
    _, _, _, p120, _, _, _ = lineage
    receipt["bound_direct"] = direct
    p112, p106, p105 = p120["load_workflow"]()
    policies, pins, files, sources = source_inventory(lineage, p112, p106, p105, direct)
    p103, _, host, stock, rs = policies
    tools, tool_paths, tool_sha = p120["configured_tools"](rs, args, p105)
    rs["CAP"] = p120["NATIVE_CAP"]
    receipt.update(source_sha256=sources, source_ledger_sha256=direct["source_ledger"],
                   source_policy_sha256=ANCESTOR_SHA, tool_sha256=tool_sha,
                   warning_policy={"count": 11, "bodies": direct["warning_blocks"]},
                   verilator_version=rs["VERILATOR_VERSION"], assertion_flags=["-DASSERTIONS", "--assert"],
                   stock_config_flags=list(stock["CONFIG_FLAGS"]),
                   configured_header_sha256=stock["CONFIGURED_HEADER_SHA256"],
                   storage={"free_floor_bytes": rs["FLOOR"], "required_initial_free_bytes": rs["START"],
                            "sampled_abort_bytes": rs["ABORT"], "artifact_cap_bytes": rs["CAP"],
                            "sample_interval_seconds": rs["POLL_SECONDS"]},
                   native_make_controls=["-j1", "OBJCACHE=", "VM_PARALLEL_BUILDS=0", "OPT_FAST=-O0", "OPT_SLOW=-O0"])
    probe, plan = probes(lineage, p112, p106, p105, p103, out, rs, receipt, phase)
    verilator, _, _, git, python = tools
    probe.env["VERILATOR_ROOT"] = str(verilator.parent.parent / "share/verilator")
    head = p103["clean_head"](probe, git, "before")
    tracked = probe.step("git-tracked", (git, "--no-optional-locks", "-C", ROOT, "ls-files",
                        "--error-unmatch", "--", *sorted(files)), timeout=15).splitlines()
    require(len(tracked) == len(set(tracked)) == len(files) and set(tracked) == set(files), "untracked source role")
    index = p120["checked_index"](probe, git, files, "before")
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) ==
            rs["VERILATOR_VERSION"] + "\n", "different actual Verilator version")
    project = host["Project"](probe, python)
    hdl, includes, cpp, active, wsu, core = prepare(lineage, p112, p106, p105, project, pins, policies, direct)
    generated = project.generated_ledger()
    ordered = p120["manifest_row"](hdl, out, pins, generated)
    include_roles = [p.relative_to(ROOT if p.is_relative_to(ROOT) else out).as_posix() for p in includes]
    require(sha("".join(f"{role}\t{stamp}\n" for role, stamp in ordered.items()).encode("ascii"))
            == direct["ordered_hdl_sha256"] and include_roles == direct["ordered_includes"],
            "different explicit HDL or include order")
    active = {p: (p.relative_to(out).as_posix(), generated[p.relative_to(out).as_posix()]) for p in active}
    lint, translate = p105["native_commands"](rs, stock, hdl, includes, cpp, TOP, False)
    receipt.update(checkout_head=head, tracked_blobs=index, generated_source_sha256=generated,
                   source_binding={"ordered_hdl": list(ordered), "ordered_hdl_sha256": direct["ordered_hdl_sha256"],
                                   "ordered_includes": include_roles, "fixture": f"{CPP_DIR}/{CPP}",
                                   "hdl_top": TOP, "cpp_standard": "c++17"},
                   rejected_warning_controls={})
    model, results = model_helpers(lineage, direct)
    exact_diagnostic, reject = model["diagnostics"](stock, p105, rs, wsu, core)
    for step, command, timeout in (("lint", lint, 90), ("translate", translate, 100)):
        raw = probe.step(step, (verilator, *command), timeout=timeout, stock_policy=exact_diagnostic)
        receipt["rejected_warning_controls"][step] = reject(raw)
    binary, watched, before, artifacts = model["compile_native"](
        p105, probe, receipt, tools, tool_paths, rs, cpp, translate, pins, active, direct
    )
    actual_modes(probe, p112, p105, binary, before, results, direct)
    require(tuple(receipt["modes"]) == tuple(MODES)
            and p103["clean_head"](probe, git, "after") == head
            and p120["checked_index"](probe, git, files, "after") == index, "changed checkout or mode scope")

    phase[0] = "postflight"
    project.postflight()
    count = direct["model_artifact_count"] + 89
    members = {**artifacts, **{role: p105["canonical"](out / role) for role in generated}}
    require(len(members) == count and not artifacts.keys() & generated.keys(), "ambiguous native/archive roles")
    archive, archived = p120["retained_archive"](probe, p105, members)
    require(len(archived) == count and probe.call_index == len(plan) and tuple(probe.steps) == plan
            and all(probe.steps[name]["exit_code"] == 0 for name in plan)
            and p105["stable_paths"](files) == sources and rs["fingerprints"](tool_paths) == tool_sha
            and p105["stable_paths"](watched) == before and project.generated_ledger() == generated
            and all(p105["digest"](out / row["log"]) == row["log_sha256"] for row in probe.steps.values()),
            "changed source, tool, actual subprocess, or retained artifact bytes")
    total = sum(row["counts"]["checks"] for row in receipt["modes"].values())
    require(total == direct["native_checks"], "different actual six-mode check total")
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
    receipt = {"schema_version": 1, "target": MAKE_TARGET,
               "scope": "Optional selected modeled post-failure zero-write/readback; no erase, release or reuse.",
               "steps": {}, "modes": {}, "outcome": "fail", "separate_unit_and_causal_control_checks_counted": False,
               "separate_late_dcr_control_counted": False}
    try:
        lineage = old_workflow()
        p123, p122, _, p120, _, _, previous = lineage
        direct = measured_seal(p123, p122, p120, previous)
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
        print(f"P124 failed-source window maintenance [{phase[0]}]: {exc}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    if out is not None:
        with (out / "summary.json").open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    print(f"P124 failed-source window maintenance {receipt['outcome'].upper()}")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
