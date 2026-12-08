#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh opt-in detachment of one failed pair's real completed collector."""

import argparse
import ast
import inspect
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
RUNNER = f"{DV}/run_dxa_stock_failed_pair_receipt_detachment.py"
ANCESTOR = f"{DV}/run_dxa_stock_failed_source_route_custody.py"
ANCESTOR_SHA = "fd9c3d07818b606074c6e461b47dcfae13bcd4b369617d3a193f97d10c2297fe"
ANCESTOR_GIT = "c6abfb1707d939d7dea3c1944b8eb00b935eaec9"
PARENT = "c0dec95c53c30a62995091683f0feb30251c44cb"
TARGET = "dxa_stock_failed_pair_receipt_detachment"
MAKE_TARGET = "wave16-dxa-stock-failed-pair-receipt-detachment"
TOP = "tb_" + TARGET + "_top"
MODEL = "V" + TOP
DIR = "p128"
LOWER_DIR = "p128-lower"
CPP_DIR = "p128-cpp"
CPP = "tb_stock_failed_pair_receipt_detachment.cpp"
OWNER = f"{RTL}/VX_dxa_failed_pair_receipt_detach_owner.sv"
OLD_LOWER = {
    "pair": "p121/VX_dxa_v2_rv64_guarded_role_pair_service_abort_tombstone.sv",
    "tile": "p121/VX_dxa_v2_rv64_guarded_role_pair_tile_failure_discard_abort_tombstone.sv",
}
OLD_LOWER_SHA = {
    "pair": "2ff958a7dd6aea6cdd1415795354c76056b694be99b5571d09fef3e9c90a628d",
    "tile": "09d1286977c80ca03c63c848957b25720e3656eabab8272c08633f32c4e43749",
}
GENERATORS = {
    "pair": "hw/scripts/derive_p128_detach_group_receipts_pair.py",
    "tile": "hw/scripts/derive_p128_detach_tile.py",
    "top": "hw/scripts/derive_p128_stock_receipt_detachment_top.py",
    "board": "hw/scripts/derive_p128_stock_receipt_detachment_board.py",
    "cpp": f"{DV}/derive_p128_stock_receipt_detachment_cpp.py",
}
OUTPUTS = {"pair": "VX_dxa_rv64_guarded_pair_detach_receipts.sv",
           "tile": "VX_dxa_rv64_guarded_tile_detach_receipts.sv",
           "top": "VX_" + TARGET + ".sv", "board": TOP + ".sv", "cpp": CPP}
STEPS = tuple("derive-p128-" + name for name in GENERATORS)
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
    "p127_route_custody": ("--p127-route-custody",),
    "p127_bad_p126_denied": ("--p127-bad-p126-denied",),
}
DETACH_MODES = {"p128_receipt_detachment": ("--p128-receipt-detachment",),
                "p128_bad_p127_denied": ("--p128-bad-p127-denied",)}
DETACH_LABELS = {"p128_receipt_detachment": "mounted", "p128_bad_p127_denied": "bad_p127_denied"}
MODES = EARLIER_MODES | DETACH_MODES
SAFE = re.compile(r"/[A-Za-z0-9_./-]+")
HEX = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")
COUNTER = re.compile(r"([a-z][a-z0-9_]*)=(0|[1-9][0-9]*)")
MODE_ARGS = ("probe", "p112", "p105", "binary", "before", "results", "direct")

# Only exact active physical ancestry and all fourteen actual rows may
# seal this draft. Isolated, causal, or late-DCR modes never count here.
DIRECT = json.loads(r'''{
  "source": "b6877b96a5d2fc10a5c43181bd9857bc42435704",
  "tree": "91f036e6443efa7980b928cef7e4b34c960e7abb",
  "parent": "c0dec95c53c30a62995091683f0feb30251c44cb",
  "source_mapping": "Exact active direct model used measured private paths; the named gate freshly projects the real optional pair/tile and preserves the corrected published P127 preparation.",
  "assets": {
    "hw/scripts/derive_p128_detach_group_receipts_pair.py": [
      "036197f8c14d8d8d6ea08fc5a084e5c9268b2039",
      "f30acf717cb30543ff945b551671594cd0fa98b9d9845f56582272b94ba7dd10"
    ],
    "hw/scripts/derive_p128_detach_tile.py": [
      "41c63d981f63e780c55fb81fbc5a18ac4d05ff6c",
      "1039c8ed75e9c940a096da1893a9318d625535d29db7fdef9da99892a47881aa"
    ],
    "hw/scripts/derive_p128_stock_receipt_detachment_top.py": [
      "b84e2648b0737ab6eca1b475c74bc027d450e2cf",
      "e3e24453dcc345ba76e799c04c1d34a8ba438e37a091bf3adaac4accd8095fb7"
    ],
    "hw/scripts/derive_p128_stock_receipt_detachment_board.py": [
      "52adff588655e483ad0eb786a38fe296a84be8f8",
      "c23701b02421a1c52929e24f159b43be98a7897864ee94a09fc5288d587aea05"
    ],
    "hw/dv/hbm_de/derive_p128_stock_receipt_detachment_cpp.py": [
      "75f2b0f1000d43f93ab191080f947b56a8d74025",
      "f0cf676417302b032efb8f4fe8c0ad2e47220042379bf946e1a38529a656e84e"
    ],
    "hw/rtl/dxa/v2/VX_dxa_failed_pair_receipt_detach_owner.sv": [
      "3c4fbe394d2a494af03f2222b9264218d6c70b14",
      "54a8256c6303aa03e48e95e7c5d69c6c6a47c8cc128f974ea6cfe1faa053ee5d"
    ]
  },
  "source_ledger": "ed14e7c124c22769e4e06b5b2f5c7cd4f0d4df29d03c1db263e5a1f8ccf68930",
  "ordered_hdl_sha256": "766dc202b4e24ca625a92538f2d9c76b2138c3e007c9ac9eba5cb93baf9cb027",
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
  "explicit_hdl": 69,
  "opened_count": 205,
  "role_counts": {
    "tool": 3,
    "git": 181,
    "generated": 21
  },
  "opened_ledger": "376ef02f4f3ffe57d5d25aee074dc1bc19eafac905eac7e4d13263d77fa77ea7",
  "active_generated_roles": [
    "configured/hw/VX_config.vh",
    "configured/hw/VX_types.vh",
    "p102-filter/VX_hbm3e_guarded_exchange_burst_write_filter.sv",
    "p120-lower/VX_bar_unit_reserved_discard.sv",
    "p120-lower/VX_warp_shared_unit_reserved_discard.sv",
    "p120-route/VX_core_guarded_role_failure_discard.sv",
    "p120-route/VX_dxa_v2_guarded_role_island_failure_discard.sv",
    "p120-route/VX_scheduler_failure_discard.sv",
    "p121/VX_dxa_v2_rv64_guarded_role_txbar_endpoint_abort_tombstone.sv",
    "p122/VX_dxa_v2_guarded_source_read_buffer_abort_disposal.sv",
    "p123/VX_dxa_v2_guarded_resident_upload_verify_failed_revoke.sv",
    "p125-lender/VX_dxa_fill_burst_owner_failed_hold.sv",
    "p125-lender/VX_dxa_fill_pair_failed_hold.sv",
    "p126-binder/VX_dxa_host_loan_pair_bind_failed_custody.sv",
    "p127-selector/VX_dxa_resident_source_select_failed_custody.sv",
    "p128-lower/VX_dxa_rv64_guarded_pair_detach_receipts.sv",
    "p128-lower/VX_dxa_rv64_guarded_tile_detach_receipts.sv",
    "p128/VX_dxa_stock_failed_pair_receipt_detachment.sv",
    "p128/tb_dxa_stock_failed_pair_receipt_detachment_top.sv",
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
  "header_sha256": "62b6c5be96fbcf0fc846a1274bcd0ffdd52e75b39a40244d6e3b3d1c2bd8df8e",
  "binary_sha256": "0d684862685d25b85a386f2939f51f75af4a7f51cb5a9ec9984681fd1c83ed93",
  "actual_verfiles_sha256": "b4c4ea3c3c65cdd2dd5206dee39e38936ae728e2148f963fc451d973dd32779a",
  "direct_archive_sha256": "60075129c44da5cdb6877be5c9c910c975fcc207ebc3b33353dff239617c99b0",
  "direct_archive_member_count": 144,
  "direct_archive_members_sha256": "02ff95c65039a3baa9e9ffc636ca783e9c4df68f570ab35ff9e199e4c46d20d5",
  "direct_archive_manifest_sha256": "03e029795ef46ec45f1e30e2d5cc3fd2a50b729d74670f0dd96205f9585b8a50",
  "strict_driver_log_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "compile_log_sha256": "12bd19c5215dd2f31e8b696796b3719caef38a6c952b8edd3fee23f7fc959bb1",
  "strict_driver_argv_sha256": "39cfc5129b3c8f6df01bc50bdd9c8f63280ee150779a7cf5ced73a54f7060f2b",
  "strict_driver_exit_sha256": "9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa",
  "strict_driver_inputs_sha256": "77b0d5a6444afb4020b914a3f17011d7b724cf47da062c4616e72487f8ad629b",
  "model_artifact_count": 104,
  "model_inventory_sha256": "2ba945b5963b075f67ee2989b06fa69f46ebe801be64635d8db1e9b39a969357",
  "min_sampled_free_bytes": 11216035840,
  "max_sampled_logical_bytes": 117889635,
  "direct_deps": {
    "driver": "8ba5826527472e613a2e7313e6f2d2127b71e823f34f935a90622e25113c0399",
    "unity": "1e3d67f4ada12cf03957d2dd0a4c8463ad5b4bd3405b1f0d4aa12bff323dce72",
    "verilated": "0fad8fae103d7072c4431bd938c94893d6130cb73d76d8624fdca8b3616f26d3",
    "verilated_threads": "ab89d9f226068b3ec5f243c50939cfba18d1fe0532a6eb7e0b8e79951627928e"
  },
  "normalized_deps": {
    "driver": "c396edddba5e2cef694a5dbbedc83b6ef200be26de31f7b464d6629b5a93f7e1",
    "unity": "64fde24f8de5eb9205fa333cb7ab2c6d1f0e9f198225dda9a4616764cc0efd79",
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
    "pair": {
      "file": "VX_dxa_rv64_guarded_pair_detach_receipts.sv",
      "stdout": {
        "edits": 12,
        "file": "VX_dxa_rv64_guarded_pair_detach_receipts.sv",
        "input": "2ff958a7dd6aea6cdd1415795354c76056b694be99b5571d09fef3e9c90a628d",
        "inverse": true,
        "output": "42e1f9b3062633cd9bdd060b675f7f9da05f323513dbf5616fa34f2f410e00a2"
      },
      "stdout_sha256": "2f7155fde2243eba25c28663244fd58c9f27fced93c29d5e210114035991badc"
    },
    "tile": {
      "file": "VX_dxa_rv64_guarded_tile_detach_receipts.sv",
      "stdout": {
        "input": "09d1286977c80ca03c63c848957b25720e3656eabab8272c08633f32c4e43749",
        "output": "b7df4ed38bd5bf5a1be6beff0a2577202a8d120c4d72c00a357faa6d224b0f2b",
        "edits": 5,
        "ports": 33,
        "inverse": true
      },
      "stdout_sha256": "de6e144f1edc96e462a7186daa7daa5d133b8a1aa1af78e715604c20989ff5b5"
    },
    "top": {
      "file": "VX_dxa_stock_failed_pair_receipt_detachment.sv",
      "stdout": {
        "input": "5967db41e5916e2d3a352023c3f7302643a88ca5e69ec2651e93315d4fd8a5e4",
        "output": "b838ca530b7924818456ddb59a7e640570df196797d3090a7935bb6f0d2a6998",
        "edits": 5,
        "ports": 46,
        "inverse": true
      },
      "stdout_sha256": "4989921cdad9bd0d75c886829ca4d4b136f09b37cb034286ad094fed0c68924f"
    },
    "board": {
      "file": "tb_dxa_stock_failed_pair_receipt_detachment_top.sv",
      "stdout": {
        "input": "8d40522ecfd16cdd3bd0328b921d14e8dcaf8ba5d31aa125a0653b899510cc64",
        "output": "bbf13783a25030050f17f329bead15c8c486182c8330e07eb59ea07243125dec",
        "edits": 6,
        "ports": 46,
        "passive_taps": 5,
        "inverse": true
      },
      "stdout_sha256": "83c9983a79676651ca98f658410fbc7be937d0bd36b9277a5a2ea2d15a2683a2"
    },
    "cpp": {
      "file": "tb_stock_failed_pair_receipt_detachment.cpp",
      "stdout": {
        "bytes": 302984,
        "edits": 22,
        "filename": "tb_stock_failed_pair_receipt_detachment.cpp",
        "input_sha256": "358e3b772b39d350231cab541ee8f5c3bcbb537cc0df88aea87e117945d256ab",
        "inverse_verified": true,
        "sha256": "1c5e0d2ecc28edc6ee1c46d0b12b8a97e040d81c37a350f6736c7ccbf04e83b5"
      },
      "stdout_sha256": "f9341b7e03dd0fb47fd8841dddd04683aa84008d006806d57e0561a108fdbe11"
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
    },
    "p128_receipt_detachment": {
      "argv": [
        "--p128-receipt-detachment"
      ],
      "checks": 103821,
      "cycles": 1908,
      "exit_code": 0,
      "stdout_sha256": "9e3f7370e57be276cf0601f62e89dac3e21033539ae21250f20017a7a08263ad"
    },
    "p128_bad_p127_denied": {
      "argv": [
        "--p128-bad-p127-denied"
      ],
      "checks": 103820,
      "cycles": 1908,
      "exit_code": 0,
      "stdout_sha256": "059a5d8d9bd5a1d2a54f19079ca3cb6e0f287b4be082f2de7f97e3e7aa72f96a"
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
  "native_checks": 1432858,
  "direct_exit_ledger_sha256": "ab104cbb5ec7b8cb37b0fba0a6156c257bd8055acc7ddca9b854e00c753d11d8"
}''')
P128_WITNESSES = json.loads(r'''{
  "p128_receipt_detachment": {
    "original_raw_capture_at": 1304,
    "original_role0_capture_at": 1451,
    "original_role2_capture_at": 1507,
    "original_host_pay_at": 1517,
    "original_inner_pay_at": 1518,
    "original_inner_withdraw_at": 1519,
    "original_abort_at": 1542,
    "tombstones_at": 1543,
    "p127_status": 0,
    "p127_result_paid": 1,
    "p127_paid_at": 1886,
    "p127_held": 8,
    "p127_takes": 1,
    "p127_acks": 1,
    "detach_proof_books": 1,
    "admin_commands": 1,
    "admin_command_at": 1887,
    "detach_takes": 1,
    "detach_take_at": 1888,
    "collector_change_at": 1889,
    "detach_acks": 1,
    "detach_ack_at": 1890,
    "detach_results": 1,
    "detach_result_at": 1899,
    "detach_result_held": 8,
    "detach_status": 0,
    "denied_bad_p127_hold": 0,
    "capture_before": 7,
    "capture_after": 0,
    "settled_before": 3,
    "settled_after": 0,
    "collector_detached": 1,
    "retained_tombstones": 3,
    "retained_raw_outcome": 2,
    "retained_raw_status": 3,
    "retained_raw_bytes0": 32,
    "retained_raw_bytes2": 32,
    "retained_role0_bytes": 32,
    "retained_role2_bytes": 32,
    "retained_role0_status": 3,
    "retained_role2_status": 3,
    "retained_route_failed": 1,
    "retained_route_mask": 2,
    "retained_slot": 1,
    "retained_source_epoch": 32,
    "retained_group_epoch": 256,
    "retained_member_seq": 282166466510977,
    "retained_source_base": 12416,
    "retained_source_end": 12544,
    "retained_meta_base": 12800,
    "retained_meta_end": 12928,
    "retained_binder_failed": 1,
    "retained_adapter_active": 1,
    "retained_adapter_quarantined": 1,
    "retained_lender_prepared": 1,
    "retained_lender_loaned": 0,
    "retained_lender_failed_held": 2,
    "retained_lender_leases": 3,
    "peer_qualified": 1,
    "original_revoked": 2,
    "old_phy_writes": 2,
    "old_phy_reads": 2,
    "retry_held": 8,
    "release_a": 0,
    "release_b": 0
  },
  "p128_bad_p127_denied": {
    "original_raw_capture_at": 1304,
    "original_role0_capture_at": 1451,
    "original_role2_capture_at": 1507,
    "original_host_pay_at": 1517,
    "original_inner_pay_at": 1518,
    "original_inner_withdraw_at": 1519,
    "original_abort_at": 1542,
    "tombstones_at": 1543,
    "p127_status": 1,
    "p127_result_paid": 1,
    "p127_paid_at": 1883,
    "p127_held": 8,
    "p127_takes": 0,
    "p127_acks": 0,
    "detach_proof_books": 0,
    "admin_commands": 0,
    "admin_command_at": 0,
    "detach_takes": 0,
    "detach_take_at": 0,
    "collector_change_at": 0,
    "detach_acks": 0,
    "detach_ack_at": 0,
    "detach_results": 0,
    "detach_result_at": 0,
    "detach_result_held": 0,
    "detach_status": 0,
    "denied_bad_p127_hold": 16,
    "capture_before": 7,
    "capture_after": 7,
    "settled_before": 3,
    "settled_after": 3,
    "collector_detached": 0,
    "retained_tombstones": 3,
    "retained_raw_outcome": 2,
    "retained_raw_status": 3,
    "retained_raw_bytes0": 32,
    "retained_raw_bytes2": 32,
    "retained_role0_bytes": 32,
    "retained_role2_bytes": 32,
    "retained_role0_status": 3,
    "retained_role2_status": 3,
    "retained_route_failed": 0,
    "retained_route_mask": 2,
    "retained_slot": 1,
    "retained_source_epoch": 32,
    "retained_group_epoch": 256,
    "retained_member_seq": 282166466510977,
    "retained_source_base": 12416,
    "retained_source_end": 12544,
    "retained_meta_base": 12800,
    "retained_meta_end": 12928,
    "retained_binder_failed": 1,
    "retained_adapter_active": 1,
    "retained_adapter_quarantined": 1,
    "retained_lender_prepared": 1,
    "retained_lender_loaned": 0,
    "retained_lender_failed_held": 2,
    "retained_lender_leases": 3,
    "peer_qualified": 1,
    "original_revoked": 2,
    "old_phy_writes": 2,
    "old_phy_reads": 2,
    "retry_held": 8,
    "release_a": 0,
    "release_b": 0
  }
}''')

# Both sibling imports are preloaded from their exact authenticated bytes.
# No ambient import path or pyc. Order for board: tile, then top.
ISOLATED = """import sys, types
from hashlib import sha256
from pathlib import Path
entry, entry_sha, source, out, *deps = sys.argv[1:]
if len(deps) not in (2, 4):
    raise SystemExit('wrong exact P128 projector dependency arity')
def exact(file, stamp):
    body = Path(file).read_bytes()
    if sha256(body).hexdigest() != stamp:
        raise SystemExit('P128 projector bytes changed during execution')
    return compile(body, file, 'exec', dont_inherit=True)
for file, stamp in zip(deps[::2], deps[1::2], strict=True):
    name = Path(file).stem
    if not name.isidentifier() or name in sys.modules:
        raise SystemExit('duplicate or noncanonical P128 projector module')
    module = types.ModuleType(name)
    module.__file__ = file
    sys.modules[name] = module
    exec(exact(file, stamp), module.__dict__)
sys.argv = [entry, source, out]
exec(exact(entry, entry_sha), {'__name__': '__main__', '__file__': entry})
"""


class GateError(RuntimeError):
    """Exact provenance, fresh execution or physical collector receipt refused."""


def require(ok, why):
    if not ok:
        raise GateError(why)


def sha(body):
    return sha256(body).hexdigest()


def old_workflow():
    path = ROOT / ANCESTOR
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical published P127 R2 policy")
    body = path.read_bytes()
    require(sha(body) == ANCESTOR_SHA, "published corrected P127 runner changed")
    p127 = {"__file__": str(path), "__name__": "_p128_published_p127_policy"}
    exec(compile(body, str(path), "exec", dont_inherit=True), p127)
    require(p127["ROOT"] == ROOT and p127["RUNNER"] == ANCESTOR and p127["MODES"] == EARLIER_MODES
            and tuple(inspect.signature(p127["actual_modes"]).parameters) == ("p126", "p125", *MODE_ARGS),
            "wrong published P127 source scope, corrected mode ABI, or ordered modes")
    old = p127["old_workflow"]()
    p120 = old[1][1][1][3]
    require(p120["git_blob"](path) == ANCESTOR_GIT, "wrong exact corrected P127 runner Git object")
    return p127, old, p127["measured_seal"](old), body


def active_roles(p127, previous):
    replaced = {*OLD_LOWER.values(), f'{p127["DIR"]}/VX_{p127["TARGET"]}.sv', f'{p127["DIR"]}/{p127["TOP"]}.sv'}
    current = {f"{DIR}/{OUTPUTS[key]}" for key in ("top", "board")}
    current |= {f"{LOWER_DIR}/{OUTPUTS[key]}" for key in OLD_LOWER}
    old = set(previous["active_generated_roles"])
    require(replaced <= old and current.isdisjoint(old) and len(replaced) == len(current) == 4,
            "wrong exact replaced old physical pair/tile/top/board roles")
    return sorted((old - replaced) | current)


def measured_seal(lineage):
    p127, old, previous, _ = lineage
    p120 = old[1][1][1][3]
    d = DIRECT
    require(isinstance(d, dict), "P128 exact active fourteen-mode direct measurement is not sealed")
    keys = ("source_ledger", "ordered_hdl_sha256", "opened_ledger", "header_sha256", "model_inventory_sha256",
            "binary_sha256", "actual_verfiles_sha256", "direct_archive_sha256", "direct_exit_ledger_sha256",
            "direct_archive_members_sha256", "direct_archive_manifest_sha256", "compile_log_sha256",
            "strict_driver_log_sha256", "strict_driver_argv_sha256", "strict_driver_exit_sha256",
            "strict_driver_inputs_sha256")
    expected = previous["role_counts"] | {"git": previous["role_counts"]["git"] + 1}
    require(all(HEX.fullmatch(d.get(key, "")) for key in keys)
            and all(OID.fullmatch(d.get(key, "")) for key in ("source", "tree", "parent"))
            and d["parent"] == PARENT and d["source"] != PARENT
            and d["explicit_hdl"] == previous["explicit_hdl"] + 1
            and d["role_counts"] == expected and d["opened_count"] == sum(expected.values())
            and d["active_generated_roles"] == active_roles(p127, previous)
            and d["ordered_includes"] == previous["ordered_includes"]
            and d["warning_blocks"] == list(p120["WARNING_BLOCKS"]) == previous["warning_blocks"]
            and d["min_sampled_free_bytes"] >= p120["POLL"][2]
            and 0 < d["max_sampled_logical_bytes"] <= p120["NATIVE_CAP"]
            and 0 < d["model_artifact_count"] < d["direct_archive_member_count"]
            and d["strict_driver_log_sha256"] == sha(b"")
            and d["strict_driver_exit_sha256"] == sha(b"0\n"),
            "unbound exact active sources, files opened, diagnostics or resource receipts")
    require(set(d["assets"]) == {OWNER, *GENERATORS.values()}
            and all(len(pair) == 2 and OID.fullmatch(pair[0]) and HEX.fullmatch(pair[1])
                    for pair in d["assets"].values())
            and set(d["recipe"]) == GENERATORS.keys()
            and all(HEX.fullmatch(entry["stdout_sha256"]) for entry in d["recipe"].values())
            and all(d[name].keys() == old[1][1][1][1]["DEPS"] for name in ("dep_count", "direct_deps", "normalized_deps"))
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
    require(isinstance(P128_WITNESSES, dict) and tuple(P128_WITNESSES) == tuple(DETACH_MODES)
            and all(witness and all(COUNTER.fullmatch(f"{key}={value}") for key, value in witness.items())
                    for witness in P128_WITNESSES.values()), "unsealed actual dedicated pair observations")
    for mode, row in P128_WITNESSES.items():
        check_detach_receipt(mode, row)
    return d


def source_inventory(lineage, p112, p106, p105, direct):
    p127, old, previous, _ = lineage
    p120 = old[1][1][1][3]
    policies, _, old_files, old_seen = p127["source_inventory"](old, p112, p106, p105, previous)
    additions = direct["assets"]
    require(len(old_seen) == len(old_files) == 300 and RUNNER not in old_seen
            and old_seen.keys().isdisjoint(additions), "unbound exact published P127 path closure")
    pins = old_seen | {key: stamp[1] for key, stamp in additions.items()}
    files = old_files | {key: p105["canonical"](ROOT / key) for key in (*additions, RUNNER)}
    seen = p105["stable_paths"](files)
    require(len(pins) == 306 and len(seen) == len(files) == 307 and seen == {**pins, RUNNER: seen[RUNNER]}
            and all(p120["git_blob"](files[key]) == stamp[0] for key, stamp in additions.items())
            and p105["ledger"](pins) == direct["source_ledger"],
            "new P128 or inherited exact tracked sources changed")
    return policies, pins, files, seen


def probes(lineage, p112, p106, p105, p103, out, rs, receipt, phase):
    p127, old, _, _ = lineage
    probe, before = p127["probes"](old, p112, p106, p105, p103, out, rs, receipt, phase)
    split = before.index("lint")
    baseline = tuple("simulate-" + mode.replace("_", "-") for mode in EARLIER_MODES)
    tail = ("git-root-after", "git-head-after", "git-status-after", "git-index-after")
    require(len(before) == 116 and split == 96 and before[split-len(p127["STEPS"]):split] == p127["STEPS"]
            and before[split:] == ("lint", "translate", "strict-driver", "compile", *baseline, *tail),
            "inexact published P127 fresh prepare/actual native envelope")
    new = tuple("simulate-" + mode.replace("_", "-") for mode in DETACH_MODES)
    plan = (*before[:split], *STEPS, *before[split:-len(tail)], *new, *tail)
    require(len(plan) == len(set(plan)) == 123, "ambiguous fourteen-mode fresh subprocess schedule")
    probe.plan = plan
    return probe, plan


def check_detach_receipt(mode, row):
    success = mode == "p128_receipt_detachment"
    common = {
        "p127_status": 0 if success else 1, "p127_result_paid": 1,
        "capture_before": 7, "capture_after": 0 if success else 7,
        "settled_before": 3, "settled_after": 0 if success else 3,
        "collector_detached": int(success), "retained_tombstones": 3,
        "retained_raw_outcome": 2, "retained_raw_status": 3,
        "retained_role0_status": 3, "retained_role2_status": 3,
        "retained_route_failed": int(success), "retained_route_mask": 2, "retained_slot": 1,
        "retained_binder_failed": 1, "retained_adapter_active": 1, "retained_adapter_quarantined": 1,
        "retained_lender_prepared": 1, "retained_lender_loaned": 0, "retained_lender_failed_held": 2,
        "retained_lender_leases": 3, "peer_qualified": 1, "original_revoked": 2,
        "old_phy_writes": 2, "old_phy_reads": 2, "release_a": 0, "release_b": 0,
    }
    paid = ("p127_takes", "p127_acks", "detach_proof_books", "admin_commands",
            "detach_takes", "detach_acks", "detach_results")
    require(all(row.get(k) == v for k, v in common.items()) and all(row.get(k) == int(success) for k in paid)
            and all(row.get(k, 0) > 0 for k in ("retained_group_epoch", "retained_source_epoch"))
            and all(row.get(k, 0) >= 8 for k in ("p127_held", "retry_held"))
            and all(row.get(f"retained_raw_bytes{r}", -1) >= 0
                    and row.get(f"retained_raw_bytes{r}") == row.get(f"retained_role{r}_bytes") for r in (0, 2)),
            f"{mode}: wrong retained record, actual capture occupancy, predecessor or lease")
    pre = ("original_host_pay_at", "original_inner_pay_at", "original_inner_withdraw_at", "original_abort_at",
           "tombstones_at", "p127_paid_at")
    prev = [row.get(key, 0) for key in pre]
    require(all(0 < row.get(key, 0) < prev[0] for key in (
                "original_raw_capture_at", "original_role0_capture_at", "original_role2_capture_at"))
            and all(a < b for a, b in zip(prev, prev[1:])),
            "old actual capture, separate public/private payment, withdraw or dual tombstones not proved")
    sb, se, mb, me = (row.get(k, -1) for k in ("retained_source_base", "retained_source_end",
                     "retained_meta_base", "retained_meta_end"))
    seq = row.get("retained_member_seq", 0)
    lo, hi = seq & ((1 << 32) - 1), seq >> 32
    require(0 < lo < (1 << 32) and 0 < hi < (1 << 32) and lo != hi
            and 0 <= sb < se <= (1 << 31) and 0 <= mb < me <= (1 << 31)
            and (sb & 127) == 0 and (mb & 63) == 0 and se - sb == me - mb == 128
            and (se <= mb or me <= sb), "actual retained scope lost exact role membership or stored windows")
    stages = ("admin_command_at", "detach_take_at", "collector_change_at", "detach_ack_at", "detach_result_at")
    times = [row.get(key, -1) for key in stages]
    if success:
        edges = [prev[-1], *times]
        require(all(a < b for a, b in zip(edges, edges[1:]))
                and row.get("detach_result_held", 0) >= 8 and row.get("detach_status") == 0
                and row.get("denied_bad_p127_hold") == 0,
                "missing ordered separate command, true capture-cell change, ACK or held public result")
    else:
        require(times == [0] * len(stages) and row.get("detach_result_held") == 0
                and row.get("denied_bad_p127_hold", 0) > 0,
                "real paid P127 BAD_COMMAND altered actual collector or earned a new result")


def prepare(lineage, p112, p106, p105, project, pins, policies, direct):
    p127, old, previous, _ = lineage
    base, includes, old_cpp, inherited, wsu, core = p127["prepare"](
        old, p112, p106, p105, project, pins, policies, previous)
    require(len(base) == len(set(base)) == previous["explicit_hdl"]
            and len(inherited) == len(previous["active_generated_roles"])
            and (len(project.generated), len(project.generated_ledger())) == (58, 102),
            "wrong exact freshly generated P127 preparation")
    ancestor = project.out / p127["DIR"]
    sources = {name: p105["canonical"](project.out / role) for name, role in OLD_LOWER.items()}
    require(all(p105["digest"](sources[key]) == stamp for key, stamp in OLD_LOWER_SHA.items()),
            "missing exact freshly generated P121 pair and tile")
    sources.update(top=ancestor / ("VX_" + p127["TARGET"] + ".sv"), board=ancestor / (p127["TOP"] + ".sv"), cpp=old_cpp)
    require(project.probe.env.get("PYTHONDONTWRITEBYTECODE") == "1"
            and "PYTHONPATH" not in project.probe.env, "unexpected projector import environment")
    outdir, lowerdir, cppdir = (project.out / name for name in (DIR, LOWER_DIR, CPP_DIR))
    outdir.mkdir()
    lowerdir.mkdir()
    emitters = {key: p105["canonical"](ROOT / name) for key, name in GENERATORS.items()}
    require(all(p105["digest"](path) == pins[GENERATORS[key]] for key, path in emitters.items())
            and emitters["top"].parent == emitters["tile"].parent == ROOT / "hw/scripts",
            "changed exact P128 projector or noncanonical sibling import path")
    wanted = direct["recipe"]
    require(wanted["top"]["stdout"]["ports"] == wanted["board"]["stdout"]["ports"]
            and type(wanted["board"]["stdout"]["passive_taps"]) is int and wanted["board"]["stdout"]["passive_taps"] > 0,
            "different exact authored top/board port balance or passive evidence")
    expected = {}
    for role, path in sources.items():
        producer, source = emitters[role], p105["canonical"](path)
        pin, name = wanted[role], OUTPUTS[role]
        record = pin["stdout"]
        require(pin["file"] == name and type(record["edits"]) is int and record["edits"] > 0,
                "different measured projected P128 filename or inverse count")
        if role == "cpp":
            require(set(record) == {"bytes", "edits", "filename", "input_sha256", "inverse_verified", "sha256"}
                    and record["filename"] == name and type(record["bytes"]) is int and record["bytes"] > 0
                    and record["inverse_verified"] is True and not cppdir.exists(), "unbound exact compiled C++ inverse")
            incoming, outgoing, destination = record["input_sha256"], record["sha256"], cppdir
        else:
            require(record["inverse"] is True and (role != "pair" or record["file"] == name),
                    "unbound HDL inverse")
            incoming, outgoing = record["input"], record["output"]
            destination = (lowerdir if role in OLD_LOWER else outdir) / name
        require(HEX.fullmatch(outgoing) and p105["digest"](source) == incoming,
                "changed exact predecessor input")
        prefix = (project.python, "-I", "-S", "-B")
        if role in ("top", "board"):
            deps = ("tile", "top") if role == "board" else ("tile",)
            auth = tuple(token for key in deps for token in (emitters[key], pins[GENERATORS[key]]))
            command = (*prefix, "-c", ISOLATED, producer, pins[GENERATORS[role]], source, destination, *auth)
        else:
            command = (*prefix, producer, source, destination)
        raw = project.probe.step("derive-p128-" + role, command, timeout=35, exact_stdout=pin["stdout_sha256"])
        require(json.loads(raw) == record, "changed exact inverse-projector receipt")
        expected[name] = outgoing
    lower = project.remember(lowerdir, {OUTPUTS[role]: expected.pop(OUTPUTS[role]) for role in OLD_LOWER})
    cpp = project.remember(cppdir, {CPP: expected.pop(CPP)})[CPP]
    require(cpp.stat().st_size == wanted["cpp"]["stdout"]["bytes"], "wrong actual compiled C++ bytes")
    fresh = project.remember(outdir, expected)
    swaps = {sources[key]: lower[OUTPUTS[key]] for key in OLD_LOWER}
    swaps.update({sources[key]: fresh[OUTPUTS[key]] for key in ("top", "board")})
    require(len(swaps) == 4 and swaps.keys() <= set(base) and swaps.keys() <= set(inherited)
            and (base[25], base[56], base[55], base[58]) == tuple(sources[key] for key in ("pair", "tile", "top", "board"))
            and ROOT / p127["OWNER"] in base, "unbound exact old pair/tile/top/board ordinals or missing actual P127 owner")
    hdl = (*(swaps.get(path, path) for path in base), ROOT / OWNER)
    opened = tuple(swaps.get(path, path) for path in inherited)
    actual_roles = sorted(path.relative_to(project.out).as_posix() for path in opened)
    require(len(hdl) == len(set(hdl)) == direct["explicit_hdl"] and len(includes) == 11
            and len(opened) == len(set(opened)) == direct["role_counts"]["generated"]
            and actual_roles == direct["active_generated_roles"]
            and (len(project.generated), len(project.generated_ledger())) == (61, 107)
            and all(SAFE.fullmatch(str(path)) for path in (*hdl, *includes, cpp)),
            "inexact actual projected carrier or fresh generated-source scope")
    return hdl, includes, cpp, opened, wsu, core


def model_helpers(lineage, direct):
    p127, old, _, _ = lineage
    # Keep the P127 compiler/tool/open/dependency controls exactly; only the
    # actual active top, generated fixture and replacement presence are new.
    local, prior_results = p127["model_helpers"](old, direct)
    local.update(TOP=TOP, MODEL=MODEL, DRIVER_ROLE=f"{CPP_DIR}/{CPP}")
    prior_opens = local["opened_inputs"]

    def opened_inputs(p105, raw, argv, pins, generated, tool_paths, rs, proof):
        found, stamps = prior_opens(p105, raw, argv, pins, generated, tool_paths, rs, proof)
        required = {"repository/" + OWNER, "repository/" + p127["OWNER"], *(f"{LOWER_DIR}/{OUTPUTS[key]}" for key in OLD_LOWER)}
        stale = {*OLD_LOWER.values(), f'{p127["DIR"]}/VX_{p127["TARGET"]}.sv', f'{p127["DIR"]}/{p127["TOP"]}.sv'}
        require(required <= found.keys() and stale.isdisjoint(found), "stale P121/P127 composition or absent real collector owner")
        return found, stamps

    def results(p112, mode, raw, proof):
        if mode in EARLIER_MODES:
            return prior_results(p112, mode, raw, proof)
        prefix = f"PASS {TARGET}_{DETACH_LABELS[mode]} "
        require(raw.startswith(prefix) and raw.endswith("\n") and len(raw.splitlines()) == 1,
                f"{mode}: malformed actual collector receipt")
        row = {}
        for token in raw[len(prefix):-1].split(" "):
            field = COUNTER.fullmatch(token)
            require(field and field[1] not in row, f"{mode}: invalid or duplicate result field")
            row[field[1]] = int(field[2])
        expected = proof["modes"][mode]
        require((row["checks"], row["cycles"]) == (expected["checks"], expected["cycles"])
                and sha(raw.encode("ascii")) == expected["stdout_sha256"]
                and all(row.get(k) == v for k, v in P128_WITNESSES[mode].items()),
                f"{mode}: changed actual measured collector detachment or refusal")
        check_detach_receipt(mode, row)
        return row

    local["opened_inputs"] = opened_inputs
    return local, results


def actual_modes(p127, p126, p125, probe, p112, p105, binary, before, results, direct):
    p127["actual_modes"](p126, p125, probe, p112, p105, binary, before, results, direct)
    for mode, argv in DETACH_MODES.items():
        label = "simulate-" + mode.replace("_", "-")
        require(p105["digest"](binary) == before["binary"], "different executable before actual native run")
        raw = probe.step(label, (binary, *argv), timeout=30)
        row = results(p112, mode, raw, direct)
        changed = {"duplicate_pass": raw + raw}
        for key in P128_WITNESSES[mode]:
            token = f" {key}={row[key]}"
            changed["changed_" + key] = raw.replace(token, token + "1", 1)
        require(all(body != raw for body in changed.values()), "unexercised collector receipt parser control")
        controls = p105["parse_controls"](lambda body: results(p112, mode, body, direct), changed)
        require(p105["digest"](binary) == before["binary"], "different executable after actual native run")
        probe.receipt["modes"][mode] = {
            "argv": list(argv), "counts": row, "binary_sha256": before["binary"],
            "stdout_sha256": probe.steps[label]["log_sha256"], "rejected_result_controls": controls,
        }


def verify(args, out, receipt, phase, lineage, direct):
    p127, r127, _, _ = lineage
    p126, old, _, _ = r127
    p125, p125_args, _, _ = old
    p124, inherited_args, _, raw = p125_args
    # The original P124 configured I/O/safety/compile body is authenticated
    # by the authenticated P125 lineage. Preserve its intervening exact
    # reversible archive cardinalities, advancing only 102 to 107.
    text = raw.decode("ascii")
    nodes = [node for node in ast.parse(text).body if isinstance(node, ast.FunctionDef) and node.name == "verify"]
    require(len(nodes) == 1, "missing exact inherited configured-build body")
    source = ast.get_source_segment(text, nodes[0])
    stamps = tuple(f'    count = direct["model_artifact_count"] + {n}' for n in (89, 94, 98, 102, 107))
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

    def dispatch(probe, p112, p105, binary, before, results, direct):
        return actual_modes(p127, p126, p125, probe, p112, p105, binary, before, results, direct)

    require(tuple(inspect.signature(dispatch).parameters) == MODE_ARGS, "wrong configured dispatch arguments")
    bound = dict(p124, TOP=TOP, TARGET=TARGET, MODEL=MODEL, DIR=DIR, CPP_DIR=CPP_DIR, CPP=CPP,
        MODES=MODES, ANCESTOR_SHA=ANCESTOR_SHA, actual_modes=dispatch,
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
               "scope": "Optional detachment of already paid failed-pair collector validity, with no source or group release.",
               "steps": {}, "modes": {}, "outcome": "fail", "separate_unit_and_causal_control_checks_counted": False,
               "separate_late_dcr_control_counted": False}
    try:
        lineage = old_workflow()
        direct = measured_seal(lineage)
        if args.verify_seal_only:
            print("P128 active direct evidence SEALED")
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
        print(f"P128 failed-pair receipt detachment [{phase[0]}]: {exc}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    if out is not None:
        with (out / "summary.json").open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    print(f"P128 failed-pair receipt detachment {receipt['outcome'].upper()}")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
