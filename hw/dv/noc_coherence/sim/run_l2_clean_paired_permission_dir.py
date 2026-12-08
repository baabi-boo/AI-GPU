#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh bounded proof for the optional P132 clean paired permission directory.

The nominal and four read-path controls are independently built controller
images. The package-only known-values proof is separate, as is the direct
four-way structural check. This is not an in-fabric coherence or device test.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import resource
import shlex
import subprocess
import sys
import tarfile
from types import ModuleType

RUNNER = Path(__file__).resolve()
ROOT = RUNNER.parents[4]
DV = "hw/dv/noc_coherence/sim"
RDIR = "hw/rtl/coherence/dir"
ROLE = f"{DV}/run_l2_clean_paired_permission_dir.py"
TOP = "tb_l2_clean_paired_permission_dir_top"
MODEL = "V" + TOP
POLICY_TOP = "tb_l2_clean_paired_dir_row_policy"
POLICY_MODEL = "V" + POLICY_TOP
ROW = f"{RDIR}/VX_l2_clean_paired_dir_row_pkg.sv"
RTL = f"{RDIR}/VX_l2_clean_paired_permission_dir.sv"
BOARD = f"{DV}/{TOP}.sv"
DRIVER = f"{DV}/tb_l2_clean_paired_permission_dir.cpp"
POLICY = f"{DV}/{POLICY_TOP}.sv"
PROJECT = f"{DV}/derive_p132_clean_dir_decoder_controls.py"
GOLD = f"{DV}/p2_golden_ref.cpp"
GOLD_HEADER = f"{DV}/p2_golden_ref.h"
PROCESS = "hw/dv/hbm_de/run_hbm3e_p2_response_owner.py"
PROCESS_SHA = "51843e56694686e736ba24c9e8d2f161ff880d67664a9a23eda34ffee8903e34"
OVERLAYS = (ROW, RTL, BOARD, DRIVER, POLICY, PROJECT)
HDL = ("hw/rtl/noc/VX_noc_pkg.sv", "hw/rtl/coherence/VX_l2_moesi_pkg.sv", ROW,
       "hw/rtl/libs/VX_dp_ram.sv", "hw/rtl/coherence/l2_slc/VX_l2_ecc_enc.sv",
       "hw/rtl/coherence/l2_slc/VX_l2_ecc_dec.sv", RTL, BOARD)
IMPLICIT = ("hw/rtl/VX_platform.vh", "hw/rtl/VX_scope.vh")
MODES = {"nominal": (), "lookup_ce": ("--lookup-ce",), "lookup_ue": ("--lookup-ue",),
         "lookup_shape": ("--lookup-shape",), "verify_ce": ("--verify-ce",)}
COUNTER_FIELDS = tuple("""
checks cycles init_writes init_mask cmd rsp lookup_read verify_read codec_results encode commit_write
applied unchanged bad_command no_vacancy no_line partition_conflict not_reader ce_denied ue_park
integrity_park unverified_park inspected ce ue malformed_row held_samples later_held_through_old_pay
upper_after_last_lower parked first_actual_write_at first_actual_verify_at first_public_at
final_physical_payload final_physical_parity
""".split())
STEPS = ("lint", "translate", "strict-driver", "compile", "simulate")
PLAN = ("git-root-before", "git-head-before", "git-status-before", "git-index-before", "verilator-version",
        *("derive-" + mode for mode in MODES if mode != "nominal"),
        "policy-lint", "policy-build", "policy-simulate",
        *(mode + "-" + step for mode in MODES for step in STEPS),
        "git-root-after", "git-head-after", "git-status-after", "git-index-after")
TRACKED = {
    HDL[0]: "cff63bc554d2a11e93242e5d069880909dc67b23d8aa827bfe74a07df4150085",
    HDL[1]: "0f3b1e303e053d614233aa0e58970f72ab4bad884d9b6f30794f868b31c5eeae",
    ROW: "aa9c909816d0d53c51bba6b8edc66a9d58eb0706d1633e1657b0979382898b85",
    HDL[3]: "2708a65f9788390a1d6d52f14f5c80e5c12e24d6c2da0d5024df810b136e7c31",
    HDL[4]: "5f42f827ca2283e42e7c508f5ee5f7ae949a3abbe291641718d943db48f3366a",
    HDL[5]: "e300783dce05434a452d12dc61c87898db36c6dc03c71a89d3c0736bf34d43f7",
    RTL: "ed8925e28096293c2c1d9c1e0b746594c2f57d76a61e1c01b5e4445fefc01152",
    BOARD: "7c5ec93dfcc38fe6c227cb3be1c36431be14fd06a68c6e5d85b63c5df53180c8",
    IMPLICIT[0]: "0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e",
    IMPLICIT[1]: "14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008",
    DRIVER: "922ba5ae0e5bc80c7b012004d261f0302ba9b83b529acfb17a76c9326d0f1221",
    POLICY: "13c7aba681b310b994df1563b9e6c66e3ce68b09d94acfeabda80a6d489341a8",
    PROJECT: "6a3eb23061943df0070492419dc487ec6515a89260d914fa1d48b84b379ee74c",
    GOLD: "8f9681ca24c22953e34689c75e6271665cea4cf390e7653ad58fd5558d546852",
    GOLD_HEADER: "bdaad94d8386a7795659882f9b933439ac5a4e8bc598961027849bca5e28de22",
    PROCESS: PROCESS_SHA,
}
SCOPE = ("One physical stock SRAM way/eight sets; independent clean reader permissions in one paired ECC row. "
         "Four independently elaborated diagnostic return perturbations; package known-values proof separate. "
         "No cache-data grant, replacement, snoop/dirty support, existing default change, physical HBM or recovery.")
SAFE = re.compile(r"/[A-Za-z0-9_./+\-]+")
DIGEST = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")
CAP, FILE_CAP = 64 << 20, 32 << 20
FLOOR, ABORT, START = 10 << 30, (10 << 30) + (128 << 20), (10 << 30) + (256 << 20)

# Exact direct data: five independently linked/archived native controller images,
# a separately compiled known-value package run, and distinct structural evidence.
# The canonical source identifies the unchanged tracked bytes behind the direct
# private paths; this runner always builds new models and opens no old executable.
DIRECT = {'parent': '835c0763ee2bd758e29c4092557ae63c725ca58a',
 'source': 'b0e00e5ee7a24d3e7e1976d726a68bcf2576288e',
 'tree': '8ec9bd418adc5d9c4cd8492e0ea8dffb88dc917a',
 'receipt_sha256': '100c4040bfc478f96f6daaf740d24d05c540f7cc1adcefba636e7d3d1ecbf9ef',
 'overlay_blobs': {'hw/rtl/coherence/dir/VX_l2_clean_paired_dir_row_pkg.sv': '9dfe758e9b94207c9161325df1960bfaaa9204f2',
                   'hw/rtl/coherence/dir/VX_l2_clean_paired_permission_dir.sv': 'af3233d10a0d07cc1817ce9a549e696c50c2fd6f',
                   'hw/dv/noc_coherence/sim/tb_l2_clean_paired_permission_dir_top.sv': '6266ebab38f2bdf78ac4bbe9a3c29a84e9230837',
                   'hw/dv/noc_coherence/sim/tb_l2_clean_paired_permission_dir.cpp': 'b57da287b7f41e9083632c63af2a15aa9780326c',
                   'hw/dv/noc_coherence/sim/tb_l2_clean_paired_dir_row_policy.sv': 'd808a2ce427e6a4e0ab834d1b7ba4dfbcaa47bdb',
                   'hw/dv/noc_coherence/sim/derive_p132_clean_dir_decoder_controls.py': 'db0c25bab1353b99c1d2788cc2f216a0df24e712'},
 'modes': {'nominal': {'binary_sha256': 'c6e1373b1cbb5d0c7b0377c6fbcfb762a609297cd1d9bc82f6a699087be8bc55',
                       'header_sha256': '9b15b5563a64c765e88bb365fb5c925f98dcfedf78e818c589833fe793a3d2bc',
                       'verfiles_sha256': '8b53a6d85e109db2c3a5cca75ebedc4a26e3ffc4c9e3f58a6828b8ecd43cfa79',
                       'open_tokens': {'verilator/bin/verilator_bin': 'unhashed',
                                       'verilator/share/verilator/include/verilated_std.sv': 'GHKtjooixli2UoUO8lV2aaG3kJaECJaR1UR8v0u6',
                                       'verilator/share/verilator/include/verilated_std_waiver.vlt': 'Hydzkv9X77JH03JyZeFi7tBFnQaHV7yknXQxBZFr',
                                       'hw/dv/noc_coherence/sim/tb_l2_clean_paired_permission_dir_top.sv': 'fF7JPfzDjAbCJ8s74cNkMb4UBQamjG5dhbY8XfUx',
                                       'hw/rtl/coherence/dir/VX_l2_clean_paired_dir_row_pkg.sv': 'qpyQmBbQ1TxRu6a47cZqnVjrBwbRYz4WV7CXk4KJ',
                                       'hw/rtl/coherence/dir/VX_l2_clean_paired_permission_dir.sv': '7Ykl4oCWKTwsHZweC3RllML1fXamHhwBteREXABA',
                                       'hw/rtl/VX_platform.vh': 'AWHwqdZBAixWLefEKd30wry1GKQ3sE5bGtQRvxBn',
                                       'hw/rtl/VX_scope.vh': 'FJlPT5u2WRvwPy5S3tZDUemFnFWJGaFOgB4sctj9',
                                       'hw/rtl/coherence/VX_l2_moesi_pkg.sv': 'DzseMD4FPWFCM6oOWJcPcqtLrYhNm28weUAGizHF',
                                       'hw/rtl/coherence/l2_slc/VX_l2_ecc_dec.sv': '4wB4Pc4FQ0pFLRLcYch4mNs2xtwDxxqJ08BzaBNN',
                                       'hw/rtl/coherence/l2_slc/VX_l2_ecc_enc.sv': 'X0L4J8oigAQufFCPXuX3rpSaOrvikWQXGNlD20jz',
                                       'hw/rtl/libs/VX_dp_ram.sv': 'JwimX5eIOQodbVLxT1yA5cEuJNbC2g1QJNABCxNu',
                                       'hw/rtl/noc/VX_noc_pkg.sv': 'zBY7xVTSoR6TJC5dBpiAkJ3GeyPYqoJ7BnSgffQV'},
                       'opened_sha256': '828e4b7f82b926a65f49d8a275a32d1b1d19c262999773695201d67e8104ebed',
                       'dependencies_sha256': '01f2a64bca703da28c98f24fda3a5a33e3c0d805846d8e93be8a8f4ac6901589',
                       'dependency_counts': {'Vtb_l2_clean_paired_permission_dir_top__ALL': 15,
                                             'verilated': 12,
                                             'verilated_threads': 7,
                                             'tb_l2_clean_paired_permission_dir': 8,
                                             'p2_golden_ref': 2},
                       'argv': [],
                       'counts': {'checks': 4315,
                                  'cycles': 190,
                                  'init_writes': 8,
                                  'init_mask': 255,
                                  'cmd': 17,
                                  'rsp': 17,
                                  'lookup_read': 15,
                                  'verify_read': 6,
                                  'codec_results': 21,
                                  'encode': 6,
                                  'commit_write': 6,
                                  'applied': 6,
                                  'unchanged': 1,
                                  'bad_command': 2,
                                  'no_vacancy': 1,
                                  'no_line': 2,
                                  'partition_conflict': 1,
                                  'not_reader': 2,
                                  'ce_denied': 0,
                                  'ue_park': 0,
                                  'integrity_park': 0,
                                  'unverified_park': 0,
                                  'inspected': 2,
                                  'ce': 0,
                                  'ue': 0,
                                  'malformed_row': 0,
                                  'held_samples': 63,
                                  'later_held_through_old_pay': 9,
                                  'upper_after_last_lower': 1,
                                  'parked': 0,
                                  'first_actual_write_at': 18,
                                  'first_actual_verify_at': 21,
                                  'first_public_at': 22,
                                  'final_physical_payload': 0,
                                  'final_physical_parity': 0},
                       'controller_sha256': 'ed8925e28096293c2c1d9c1e0b746594c2f57d76a61e1c01b5e4445fefc01152',
                       'stdout_sha256': '468d5c3e56b47891240d34e6619a6defac855c8478f8e2bf1e3c1bdece11cf1a',
                       'archive_sha256': 'b4fdba0773216ea7fe60a1e6e16406a600b274c4970e4d674ec9ddc2017d7ae9',
                       'archive_member_count': 34,
                       'archive_manifest_sha256': '8c7088e14a8d2b8c5492a9f4fa30bf913f4d8c830d5099d334512c1723c33bfa',
                       'derivation_stdout_sha256': None,
                       'model_member_count': 26},
           'lookup_ce': {'binary_sha256': '74bf000821e29bf3f8cf81d8eaf3a8e6d7ef89a7afdc3bff52bb6b6fc6d9b432',
                         'header_sha256': '9b15b5563a64c765e88bb365fb5c925f98dcfedf78e818c589833fe793a3d2bc',
                         'verfiles_sha256': 'b346dd5be432fd719081ebe6ec32fa8778216699219955b2fa142967f1b7de4e',
                         'open_tokens': {'verilator/bin/verilator_bin': 'unhashed',
                                         'verilator/share/verilator/include/verilated_std.sv': 'GHKtjooixli2UoUO8lV2aaG3kJaECJaR1UR8v0u6',
                                         'verilator/share/verilator/include/verilated_std_waiver.vlt': 'Hydzkv9X77JH03JyZeFi7tBFnQaHV7yknXQxBZFr',
                                         'hw/dv/noc_coherence/sim/tb_l2_clean_paired_permission_dir_top.sv': 'fF7JPfzDjAbCJ8s74cNkMb4UBQamjG5dhbY8XfUx',
                                         'hw/rtl/coherence/dir/VX_l2_clean_paired_permission_dir.sv': 'AZ7p1SYZSz1io0shA4P9z6ceBlnRMulu3aGeNRie',
                                         'hw/rtl/coherence/dir/VX_l2_clean_paired_dir_row_pkg.sv': 'qpyQmBbQ1TxRu6a47cZqnVjrBwbRYz4WV7CXk4KJ',
                                         'hw/rtl/VX_platform.vh': 'AWHwqdZBAixWLefEKd30wry1GKQ3sE5bGtQRvxBn',
                                         'hw/rtl/VX_scope.vh': 'FJlPT5u2WRvwPy5S3tZDUemFnFWJGaFOgB4sctj9',
                                         'hw/rtl/coherence/VX_l2_moesi_pkg.sv': 'DzseMD4FPWFCM6oOWJcPcqtLrYhNm28weUAGizHF',
                                         'hw/rtl/coherence/l2_slc/VX_l2_ecc_dec.sv': '4wB4Pc4FQ0pFLRLcYch4mNs2xtwDxxqJ08BzaBNN',
                                         'hw/rtl/coherence/l2_slc/VX_l2_ecc_enc.sv': 'X0L4J8oigAQufFCPXuX3rpSaOrvikWQXGNlD20jz',
                                         'hw/rtl/libs/VX_dp_ram.sv': 'JwimX5eIOQodbVLxT1yA5cEuJNbC2g1QJNABCxNu',
                                         'hw/rtl/noc/VX_noc_pkg.sv': 'zBY7xVTSoR6TJC5dBpiAkJ3GeyPYqoJ7BnSgffQV'},
                         'opened_sha256': 'b4c0e5a840ac54d4b9a17c8736ba16f34337d8669994de5594a3d4b860fc9a21',
                         'dependencies_sha256': '01f2a64bca703da28c98f24fda3a5a33e3c0d805846d8e93be8a8f4ac6901589',
                         'dependency_counts': {'Vtb_l2_clean_paired_permission_dir_top__ALL': 15,
                                               'verilated': 12,
                                               'verilated_threads': 7,
                                               'tb_l2_clean_paired_permission_dir': 8,
                                               'p2_golden_ref': 2},
                         'argv': ['--lookup-ce'],
                         'counts': {'checks': 441,
                                    'cycles': 26,
                                    'init_writes': 8,
                                    'init_mask': 255,
                                    'cmd': 1,
                                    'rsp': 1,
                                    'lookup_read': 1,
                                    'verify_read': 0,
                                    'codec_results': 1,
                                    'encode': 0,
                                    'commit_write': 0,
                                    'applied': 0,
                                    'unchanged': 0,
                                    'bad_command': 0,
                                    'no_vacancy': 0,
                                    'no_line': 0,
                                    'partition_conflict': 0,
                                    'not_reader': 0,
                                    'ce_denied': 1,
                                    'ue_park': 0,
                                    'integrity_park': 0,
                                    'unverified_park': 0,
                                    'inspected': 0,
                                    'ce': 1,
                                    'ue': 0,
                                    'malformed_row': 0,
                                    'held_samples': 9,
                                    'later_held_through_old_pay': 0,
                                    'upper_after_last_lower': 0,
                                    'parked': 0,
                                    'first_actual_write_at': 0,
                                    'first_actual_verify_at': 0,
                                    'first_public_at': 16,
                                    'final_physical_payload': 0,
                                    'final_physical_parity': 0},
                         'controller_sha256': 'f99ee9d526194b3d62a34b210383fdcfa71e0659d132e96edda19e35189eb280',
                         'stdout_sha256': '2ebdcabf32bf76c911220a019a63ef12e5c59cf7ea936fa88ff2f927fd2c6f17',
                         'archive_sha256': '6ca9151baaa4f1eab53178cf3aa338b976ea5d4c42c8fd781ec52836bb2c0e03',
                         'archive_member_count': 34,
                         'archive_manifest_sha256': 'c7b15c03eb7ab73501c1a972b00cd093d6d682b2fc1c50eb2a61bb5418718e0a',
                         'derivation_stdout_sha256': 'f036859da40bb3bc217971513e1fdd9457f8ec9a83982c917c8515ffcf168399',
                         'model_member_count': 26},
           'lookup_ue': {'binary_sha256': '024b1345fa8bc47607e2041735e1cc11e24f161d93f8326883b223db06dfd884',
                         'header_sha256': '9b15b5563a64c765e88bb365fb5c925f98dcfedf78e818c589833fe793a3d2bc',
                         'verfiles_sha256': 'b51251f0306cc14e4de0016c27af8d6d8b6be7019cadaefd95ac7259bc2530b2',
                         'open_tokens': {'verilator/bin/verilator_bin': 'unhashed',
                                         'verilator/share/verilator/include/verilated_std.sv': 'GHKtjooixli2UoUO8lV2aaG3kJaECJaR1UR8v0u6',
                                         'verilator/share/verilator/include/verilated_std_waiver.vlt': 'Hydzkv9X77JH03JyZeFi7tBFnQaHV7yknXQxBZFr',
                                         'hw/dv/noc_coherence/sim/tb_l2_clean_paired_permission_dir_top.sv': 'fF7JPfzDjAbCJ8s74cNkMb4UBQamjG5dhbY8XfUx',
                                         'hw/rtl/coherence/dir/VX_l2_clean_paired_permission_dir.sv': 'Xr22HXOvobWNlmqcH3HaJbFGz0uyi4yL136bbpBW',
                                         'hw/rtl/coherence/dir/VX_l2_clean_paired_dir_row_pkg.sv': 'qpyQmBbQ1TxRu6a47cZqnVjrBwbRYz4WV7CXk4KJ',
                                         'hw/rtl/VX_platform.vh': 'AWHwqdZBAixWLefEKd30wry1GKQ3sE5bGtQRvxBn',
                                         'hw/rtl/VX_scope.vh': 'FJlPT5u2WRvwPy5S3tZDUemFnFWJGaFOgB4sctj9',
                                         'hw/rtl/coherence/VX_l2_moesi_pkg.sv': 'DzseMD4FPWFCM6oOWJcPcqtLrYhNm28weUAGizHF',
                                         'hw/rtl/coherence/l2_slc/VX_l2_ecc_dec.sv': '4wB4Pc4FQ0pFLRLcYch4mNs2xtwDxxqJ08BzaBNN',
                                         'hw/rtl/coherence/l2_slc/VX_l2_ecc_enc.sv': 'X0L4J8oigAQufFCPXuX3rpSaOrvikWQXGNlD20jz',
                                         'hw/rtl/libs/VX_dp_ram.sv': 'JwimX5eIOQodbVLxT1yA5cEuJNbC2g1QJNABCxNu',
                                         'hw/rtl/noc/VX_noc_pkg.sv': 'zBY7xVTSoR6TJC5dBpiAkJ3GeyPYqoJ7BnSgffQV'},
                         'opened_sha256': '7e2761c183513752aaecb2fe91996826e91b2a0993b74a71a621bc703205ec97',
                         'dependencies_sha256': '01f2a64bca703da28c98f24fda3a5a33e3c0d805846d8e93be8a8f4ac6901589',
                         'dependency_counts': {'Vtb_l2_clean_paired_permission_dir_top__ALL': 15,
                                               'verilated': 12,
                                               'verilated_threads': 7,
                                               'tb_l2_clean_paired_permission_dir': 8,
                                               'p2_golden_ref': 2},
                         'argv': ['--lookup-ue'],
                         'counts': {'checks': 611,
                                    'cycles': 34,
                                    'init_writes': 8,
                                    'init_mask': 255,
                                    'cmd': 1,
                                    'rsp': 1,
                                    'lookup_read': 1,
                                    'verify_read': 0,
                                    'codec_results': 1,
                                    'encode': 0,
                                    'commit_write': 0,
                                    'applied': 0,
                                    'unchanged': 0,
                                    'bad_command': 0,
                                    'no_vacancy': 0,
                                    'no_line': 0,
                                    'partition_conflict': 0,
                                    'not_reader': 0,
                                    'ce_denied': 0,
                                    'ue_park': 1,
                                    'integrity_park': 0,
                                    'unverified_park': 0,
                                    'inspected': 0,
                                    'ce': 0,
                                    'ue': 1,
                                    'malformed_row': 0,
                                    'held_samples': 9,
                                    'later_held_through_old_pay': 0,
                                    'upper_after_last_lower': 0,
                                    'parked': 1,
                                    'first_actual_write_at': 0,
                                    'first_actual_verify_at': 0,
                                    'first_public_at': 16,
                                    'final_physical_payload': 0,
                                    'final_physical_parity': 0},
                         'controller_sha256': '5ebdb61d73afa1b58d966a9c1f71da25b146cf4bb28b8c8bd77e9b6e9fd6cdd4',
                         'stdout_sha256': 'ccb3954ab5ea77fece98b6d43a5b4fc937a7c2046152efd1dd5fae131d8ef13b',
                         'archive_sha256': 'a6c040f3091709eeba66c80bfd456bec32a90cd0380353bea5712e4f3a5cec27',
                         'archive_member_count': 34,
                         'archive_manifest_sha256': '44c8a72651cfe0da650ef474e61be78cdab8f4a012450b43d1448eab7f999c4f',
                         'derivation_stdout_sha256': 'd9ece088e47273bcf98a7312fbcfea9c893eaa172db7d75d7ef26066a43b8b27',
                         'model_member_count': 26},
           'lookup_shape': {'binary_sha256': '9e4ea63be70ed929135aca6dfe2465bb396354868c64a81cfd6d534b87badd66',
                            'header_sha256': '9b15b5563a64c765e88bb365fb5c925f98dcfedf78e818c589833fe793a3d2bc',
                            'verfiles_sha256': '8d55dc5f74dd474aee5163c4c4e04b21e0cc1c9c9307f6668fd64542e854ed2c',
                            'open_tokens': {'verilator/bin/verilator_bin': 'unhashed',
                                            'verilator/share/verilator/include/verilated_std.sv': 'GHKtjooixli2UoUO8lV2aaG3kJaECJaR1UR8v0u6',
                                            'verilator/share/verilator/include/verilated_std_waiver.vlt': 'Hydzkv9X77JH03JyZeFi7tBFnQaHV7yknXQxBZFr',
                                            'hw/dv/noc_coherence/sim/tb_l2_clean_paired_permission_dir_top.sv': 'fF7JPfzDjAbCJ8s74cNkMb4UBQamjG5dhbY8XfUx',
                                            'hw/rtl/coherence/dir/VX_l2_clean_paired_permission_dir.sv': 'Bg6iydzV8lWdH1pNKblbOk2khSUA83pQexDSPF8l',
                                            'hw/rtl/coherence/dir/VX_l2_clean_paired_dir_row_pkg.sv': 'qpyQmBbQ1TxRu6a47cZqnVjrBwbRYz4WV7CXk4KJ',
                                            'hw/rtl/VX_platform.vh': 'AWHwqdZBAixWLefEKd30wry1GKQ3sE5bGtQRvxBn',
                                            'hw/rtl/VX_scope.vh': 'FJlPT5u2WRvwPy5S3tZDUemFnFWJGaFOgB4sctj9',
                                            'hw/rtl/coherence/VX_l2_moesi_pkg.sv': 'DzseMD4FPWFCM6oOWJcPcqtLrYhNm28weUAGizHF',
                                            'hw/rtl/coherence/l2_slc/VX_l2_ecc_dec.sv': '4wB4Pc4FQ0pFLRLcYch4mNs2xtwDxxqJ08BzaBNN',
                                            'hw/rtl/coherence/l2_slc/VX_l2_ecc_enc.sv': 'X0L4J8oigAQufFCPXuX3rpSaOrvikWQXGNlD20jz',
                                            'hw/rtl/libs/VX_dp_ram.sv': 'JwimX5eIOQodbVLxT1yA5cEuJNbC2g1QJNABCxNu',
                                            'hw/rtl/noc/VX_noc_pkg.sv': 'zBY7xVTSoR6TJC5dBpiAkJ3GeyPYqoJ7BnSgffQV'},
                            'opened_sha256': 'd7f7fdc8d5183249404e2584d488072c074b121e95e21be3102d7567366056db',
                            'dependencies_sha256': '01f2a64bca703da28c98f24fda3a5a33e3c0d805846d8e93be8a8f4ac6901589',
                            'dependency_counts': {'Vtb_l2_clean_paired_permission_dir_top__ALL': 15,
                                                  'verilated': 12,
                                                  'verilated_threads': 7,
                                                  'tb_l2_clean_paired_permission_dir': 8,
                                                  'p2_golden_ref': 2},
                            'argv': ['--lookup-shape'],
                            'counts': {'checks': 611,
                                       'cycles': 34,
                                       'init_writes': 8,
                                       'init_mask': 255,
                                       'cmd': 1,
                                       'rsp': 1,
                                       'lookup_read': 1,
                                       'verify_read': 0,
                                       'codec_results': 1,
                                       'encode': 0,
                                       'commit_write': 0,
                                       'applied': 0,
                                       'unchanged': 0,
                                       'bad_command': 0,
                                       'no_vacancy': 0,
                                       'no_line': 0,
                                       'partition_conflict': 0,
                                       'not_reader': 0,
                                       'ce_denied': 0,
                                       'ue_park': 0,
                                       'integrity_park': 1,
                                       'unverified_park': 0,
                                       'inspected': 0,
                                       'ce': 0,
                                       'ue': 0,
                                       'malformed_row': 1,
                                       'held_samples': 9,
                                       'later_held_through_old_pay': 0,
                                       'upper_after_last_lower': 0,
                                       'parked': 1,
                                       'first_actual_write_at': 0,
                                       'first_actual_verify_at': 0,
                                       'first_public_at': 16,
                                       'final_physical_payload': 0,
                                       'final_physical_parity': 0},
                            'controller_sha256': '060ea2c9dcd5f2559d1f5a4d29b95b3a4da4852500f37a507b10d23c5f259b3f',
                            'stdout_sha256': '45c2d2c8a8ccea7b3b5a37e2f9330b6604e5abc66ec20899d8760a0012b52089',
                            'archive_sha256': 'cde12a37a79fe4aafcb7dd1700a163786962b3e18fe170c74f3ff3e9aaeff817',
                            'archive_member_count': 34,
                            'archive_manifest_sha256': 'feaeab89cd36633b981993c6ff781c33d42b3d8ae6699e3298fa1843167c6071',
                            'derivation_stdout_sha256': 'df167eeec6147df005f47cb250a68ba2d13474537c982bd36ab19986a2b3fe92',
                            'model_member_count': 26},
           'verify_ce': {'binary_sha256': 'e219af4a0b20f87add08a03b833f644233b88cf976b4dc676c062c17f2c1c7c3',
                         'header_sha256': '9b15b5563a64c765e88bb365fb5c925f98dcfedf78e818c589833fe793a3d2bc',
                         'verfiles_sha256': 'e41bc68342859db7450ed304c39d0ec64c936bc72b7bb2d393b3bc91bb76f42a',
                         'open_tokens': {'verilator/bin/verilator_bin': 'unhashed',
                                         'verilator/share/verilator/include/verilated_std.sv': 'GHKtjooixli2UoUO8lV2aaG3kJaECJaR1UR8v0u6',
                                         'verilator/share/verilator/include/verilated_std_waiver.vlt': 'Hydzkv9X77JH03JyZeFi7tBFnQaHV7yknXQxBZFr',
                                         'hw/dv/noc_coherence/sim/tb_l2_clean_paired_permission_dir_top.sv': 'fF7JPfzDjAbCJ8s74cNkMb4UBQamjG5dhbY8XfUx',
                                         'hw/rtl/coherence/dir/VX_l2_clean_paired_permission_dir.sv': 'OU8bqKz7dGZpZYMqzBhycpltBxPJdpeAOQoywDF4',
                                         'hw/rtl/coherence/dir/VX_l2_clean_paired_dir_row_pkg.sv': 'qpyQmBbQ1TxRu6a47cZqnVjrBwbRYz4WV7CXk4KJ',
                                         'hw/rtl/VX_platform.vh': 'AWHwqdZBAixWLefEKd30wry1GKQ3sE5bGtQRvxBn',
                                         'hw/rtl/VX_scope.vh': 'FJlPT5u2WRvwPy5S3tZDUemFnFWJGaFOgB4sctj9',
                                         'hw/rtl/coherence/VX_l2_moesi_pkg.sv': 'DzseMD4FPWFCM6oOWJcPcqtLrYhNm28weUAGizHF',
                                         'hw/rtl/coherence/l2_slc/VX_l2_ecc_dec.sv': '4wB4Pc4FQ0pFLRLcYch4mNs2xtwDxxqJ08BzaBNN',
                                         'hw/rtl/coherence/l2_slc/VX_l2_ecc_enc.sv': 'X0L4J8oigAQufFCPXuX3rpSaOrvikWQXGNlD20jz',
                                         'hw/rtl/libs/VX_dp_ram.sv': 'JwimX5eIOQodbVLxT1yA5cEuJNbC2g1QJNABCxNu',
                                         'hw/rtl/noc/VX_noc_pkg.sv': 'zBY7xVTSoR6TJC5dBpiAkJ3GeyPYqoJ7BnSgffQV'},
                         'opened_sha256': '64a388bb95d792f84364441d4ed0fc67a85fd22d5b51e5356847a0dae504a033',
                         'dependencies_sha256': '01f2a64bca703da28c98f24fda3a5a33e3c0d805846d8e93be8a8f4ac6901589',
                         'dependency_counts': {'Vtb_l2_clean_paired_permission_dir_top__ALL': 15,
                                               'verilated': 12,
                                               'verilated_threads': 7,
                                               'tb_l2_clean_paired_permission_dir': 8,
                                               'p2_golden_ref': 2},
                         'argv': ['--verify-ce'],
                         'counts': {'checks': 751,
                                    'cycles': 40,
                                    'init_writes': 8,
                                    'init_mask': 255,
                                    'cmd': 1,
                                    'rsp': 1,
                                    'lookup_read': 1,
                                    'verify_read': 1,
                                    'codec_results': 2,
                                    'encode': 1,
                                    'commit_write': 1,
                                    'applied': 0,
                                    'unchanged': 0,
                                    'bad_command': 0,
                                    'no_vacancy': 0,
                                    'no_line': 0,
                                    'partition_conflict': 0,
                                    'not_reader': 0,
                                    'ce_denied': 0,
                                    'ue_park': 0,
                                    'integrity_park': 0,
                                    'unverified_park': 1,
                                    'inspected': 0,
                                    'ce': 1,
                                    'ue': 0,
                                    'malformed_row': 0,
                                    'held_samples': 9,
                                    'later_held_through_old_pay': 0,
                                    'upper_after_last_lower': 0,
                                    'parked': 1,
                                    'first_actual_write_at': 18,
                                    'first_actual_verify_at': 21,
                                    'first_public_at': 22,
                                    'final_physical_payload': 32849,
                                    'final_physical_parity': 120},
                         'controller_sha256': '394f1ba8acfb74666965832acff87272996dff13c97697be390a32c03178e1bf',
                         'stdout_sha256': 'de530ff79b0ac788b546b54126ace861550bd9410b8e8ffd534d184548cf4187',
                         'archive_sha256': 'e61ce3f42803c26fc525be2d0d72b825f1e79f0f71d2d85c19f11a65b9dc12ca',
                         'archive_member_count': 34,
                         'archive_manifest_sha256': '99a85a421abe0770c7fb5e97d4cfcb765c7a88dc33b4aa329f4b6da1406b09c2',
                         'derivation_stdout_sha256': '69f3a2bad7de348c45b194f24cc3a13a0e5bf9b41e8ee9dc033e765438209e95',
                         'model_member_count': 26}},
 'policy': {'binary_sha256': '0c84035926d990ce23ce346771fe78cdc9d7dcc4fe4e7285c422c49e71f3bbfe',
            'header_sha256': '333e00a9d5b262dc007e53df256f3355e7370572cdb50c1fc2881c13dda82cf3',
            'verfiles_sha256': '6981ba1026a6796570d1b1d10b0c169463701689807e7a525e0f874c0b9b5375',
            'open_tokens': {'verilator/bin/verilator_bin': 'unhashed',
                            'verilator/share/verilator/include/verilated_std.sv': 'GHKtjooixli2UoUO8lV2aaG3kJaECJaR1UR8v0u6',
                            'verilator/share/verilator/include/verilated_std_waiver.vlt': 'Hydzkv9X77JH03JyZeFi7tBFnQaHV7yknXQxBZFr',
                            'hw/rtl/coherence/dir/VX_l2_clean_paired_dir_row_pkg.sv': 'qpyQmBbQ1TxRu6a47cZqnVjrBwbRYz4WV7CXk4KJ',
                            'hw/dv/noc_coherence/sim/tb_l2_clean_paired_dir_row_policy.sv': 'E8erpoGzELmU3xVjuebGbjzmiwnZSsBqvagKbUiT'},
            'opened_sha256': 'fce5e5afa59489caa6cb1de63184cc2f4ff97364cf838520ed641473b6dc2c44',
            'dependencies_sha256': '38a28d8395c618de357c0d38c504a8e22d08e047cacfd729c1dcd1f7504be5f0',
            'dependency_counts': {'Vtb_l2_clean_paired_dir_row_policy__ALL': 16,
                                  'verilated': 12,
                                  'verilated_threads': 7},
            'stdout_sha256': '4804cc59ab63d5a1566f8201a6ed079487d5ab77ea0532724f301dc31fa24ea8',
            'normalized_stdout_sha256': '883973dd0d17738fb680269218c94eb8722cc9572483d97e10a26b5efe8158c1',
            'model_member_count': 23},
 'native_checks': 6729,
 'separate_structural_reference': {'scope': 'Measured direct default four-way generic structural proof; not '
                                            'rerun by this native target.',
                                   'tool_version': 'Yosys 0.71+211 (git sha1 bc7e35f27, Release, Clang '
                                                   '/usr/bin/clang++ 21.1.8)',
                                   'four_8x72_1r1w_memories': 4,
                                   'netlist_sha256': 'addddb12d3cc6569908695a17a8ec1f59d9dc26db1fd8d8839be22a1f8b45ecc',
                                   'log_sha256': '20e12ad24d63908f93e014cc15eba580eb5406178d82c7a08e88618cb6496f28',
                                   'input_roles_sha256': '3235c5e1bcb049526aeaea37a8c002cb5dee3591ec10facb18336b30e9cd2a34',
                                   'flow_sha256': '015ab8bb6cdeb9033c30f3eaf5c4f45965409b283ddf2acedefe9042a5a7e102',
                                   'check_problems': 0}}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return sha256(data).hexdigest()


def json_bytes(data):
    return (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def workflow():
    path = ROOT / PROCESS
    raw = path.read_bytes()
    require(path.resolve(strict=True) == path and digest(raw) == PROCESS_SHA,
            "changed published isolated process policy")
    scope = ModuleType("_p132_pinned_process")
    scope.__file__ = str(path)
    exec(compile(raw, str(path), "exec", dont_inherit=True), vars(scope))
    require(scope.ROOT == ROOT and scope.RUNNER == path, "wrong rooted process helper")
    v = scope.policy(scope.VERILATOR_POLICY)
    require((v.FLOOR, v.ABORT, v.START, v.CAP) == (FLOOR, ABORT, START, 128 << 20),
            "changed inherited resource policy")
    v.CAP = CAP
    scope.PLAN = PLAN
    return scope, v


def paths_and_pins(scope, bound):
    all_pins = {**TRACKED, scope.VERILATOR_POLICY: scope.PINS[scope.VERILATOR_POLICY]}
    require(RUNNER == ROOT / ROLE and len(HDL) == len(set(HDL)) == 8, "wrong tracked runner or HDL roles")
    files = {role: scope.regular(ROOT / role) for role in (*all_pins, ROLE)}
    pins = scope.stamp(files)
    require(all(SAFE.fullmatch(str(path)) for path in files.values())
            and {role: pins[role] for role in all_pins} == all_pins
            and {role: scope.blob(files[role]) for role in OVERLAYS} == bound["overlay_blobs"],
            "changed exact tracked baseline, overlay bytes or path dialect")
    return files, pins


def counters(mode, raw):
    pattern = "PASS l2_clean_paired_permission_dir_" + mode
    pattern += "".join(" " + key + r"=(0|[1-9][0-9]*)" for key in COUNTER_FIELDS) + r"\n"
    match = re.fullmatch(pattern, raw)
    require(match is not None, f"{mode}: expected one exact ordered native result")
    c = dict(zip(COUNTER_FIELDS, map(int, match.groups())))
    require(0 < c["checks"] and 0 < c["cycles"] < 600 and c["init_writes"] == 8 and c["init_mask"] == 255
            and c["cmd"] == c["rsp"] and c["lookup_read"] + c["verify_read"] == c["codec_results"]
            and c["commit_write"] == c["encode"] == c["verify_read"] and c["held_samples"] >= 8
            and 0 < c["first_public_at"] < c["cycles"], f"{mode}: incomplete actual controller provenance")
    if mode == "nominal":
        require((c["cmd"], c["lookup_read"], c["applied"], c["commit_write"], c["inspected"],
                 c["unchanged"], c["not_reader"], c["no_vacancy"], c["no_line"], c["bad_command"],
                 c["partition_conflict"], c["upper_after_last_lower"], c["later_held_through_old_pay"])
                == (17, 15, 6, 6, 2, 1, 2, 1, 2, 2, 1, 1, 9)
                and not any(c[k] for k in ("ce", "ue", "malformed_row", "parked", "ce_denied", "ue_park",
                                           "integrity_park", "unverified_park", "final_physical_payload",
                                           "final_physical_parity"))
                and 0 < c["first_actual_write_at"] < c["first_actual_verify_at"] < c["first_public_at"],
                "nominal: independent half authority, same-way clean readback, or no-eviction ledger changed")
    else:
        ce, ue, shape, verify = (mode == key for key in ("lookup_ce", "lookup_ue", "lookup_shape", "verify_ce"))
        require((c["cmd"], c["lookup_read"], c["commit_write"], c["ce"], c["ue"], c["malformed_row"],
                 c["ce_denied"], c["ue_park"], c["integrity_park"], c["unverified_park"], c["parked"],
                 c["final_physical_payload"], c["final_physical_parity"]) ==
                (1, 1, int(verify), int(ce or verify), int(ue), int(shape), int(ce), int(ue), int(shape),
                 int(verify), int(not ce), 0x8051 if verify else 0, 0x78 if verify else 0)
                and not any(c[k] for k in ("applied", "unchanged", "inspected", "no_line", "not_reader",
                                           "no_vacancy", "partition_conflict", "bad_command", "upper_after_last_lower",
                                           "later_held_through_old_pay"))
                and ((0 < c["first_actual_write_at"] < c["first_actual_verify_at"] < c["first_public_at"])
                     if verify else (c["first_actual_write_at"] == c["first_actual_verify_at"] == 0)),
                f"{mode}: did not distinguish prewrite denial or a real write without verified permission")
    return c


def expected_raw(mode, counts):
    return "PASS l2_clean_paired_permission_dir_" + mode + "".join(
        f" {key}={counts[key]}" for key in COUNTER_FIELDS) + "\n"


def policy_result(text, source):
    lines = text.splitlines(keepends=True)
    require(len(lines) == 5 and lines[0] == "PASS l2_clean_paired_dir_row_policy_known_values\n"
            and re.fullmatch(r"- " + re.escape(str(source)) + r":108: Verilog \$finish\n", lines[1])
            and lines[2] == "- S i m u l a t i o n   R e p o r t: Verilator 5.050 2026-07-01\n"
            and re.fullmatch(r"- Verilator: \$finish at 0s; walltime \d+\.\d+ s; speed \d+\.\d+ s/s\n", lines[3])
            and re.fullmatch(r"- Verilator: cpu \d+\.\d+ s on 1 threads; allocated \d+ MB\n", lines[4]),
            "exact package PASS/finish stage or bounded SV simulation banner changed")
    return digest((lines[0] + "- " + POLICY + ":108: Verilog $finish\n" + lines[2]).encode())


def seal():
    require(isinstance(DIRECT, dict), "P132 direct source and measured native rows are not sealed")
    need = DIRECT
    require(all(OID.fullmatch(need[k]) for k in ("parent", "source", "tree"))
            and tuple(need["modes"]) == tuple(MODES) and set(need["overlay_blobs"]) == set(OVERLAYS)
            and all(OID.fullmatch(x) for x in need["overlay_blobs"].values())
            and digest(json_bytes({key: value for key, value in need.items()
                                   if key not in ("parent", "source", "tree", "receipt_sha256")})) == need["receipt_sha256"]
            and len(set(PLAN)) == len(PLAN) == 41,
            "unbound P132 source/archive relationship")
    for mode, item in need["modes"].items():
        text = expected_raw(mode, item["counts"])
        require(set(item["counts"]) == set(COUNTER_FIELDS) and counters(mode, text) == item["counts"]
                and digest(text.encode()) == item["stdout_sha256"] and tuple(item["argv"]) == MODES[mode]
                and len(item["open_tokens"]) == 13 and len(item["dependency_counts"]) == 5
                and all(DIGEST.fullmatch(item[key]) for key in ("binary_sha256", "stdout_sha256", "header_sha256",
                    "controller_sha256", "verfiles_sha256", "opened_sha256", "dependencies_sha256", "archive_sha256"))
                and item["archive_member_count"] == 34 and item["model_member_count"] == 26
                and DIGEST.fullmatch(item["archive_manifest_sha256"])
                and (item["derivation_stdout_sha256"] is None if mode == "nominal"
                     else DIGEST.fullmatch(item["derivation_stdout_sha256"])),
                f"{mode}: exact direct model/opens/dependency/derivation pins incomplete")
    require(need["modes"]["nominal"]["controller_sha256"] == TRACKED[RTL]
            and len({item["controller_sha256"] for item in need["modes"].values()}) == 5
            and len({item["binary_sha256"] for item in need["modes"].values()}) == 5
            and need["native_checks"] == sum(row["counts"]["checks"] for row in need["modes"].values())
            and all(DIGEST.fullmatch(need["policy"][key]) for key in ("binary_sha256", "header_sha256", "stdout_sha256",
                    "normalized_stdout_sha256", "verfiles_sha256", "opened_sha256", "dependencies_sha256"))
            and len(need["policy"]["open_tokens"]) == 5 and len(need["policy"]["dependency_counts"]) == 3
            and need["policy"]["model_member_count"] == 23
            and need["separate_structural_reference"]["four_8x72_1r1w_memories"] == 4
            and need["separate_structural_reference"]["check_problems"] == 0,
            "incomplete independently compiled direct evidence or separate known-policy run")
    return need

def opened(scope, v, manifest, argv, active, pins, tools, evidence, roles):
    rows = manifest.splitlines()
    require([line for line in rows if re.match(r"^C\b", line)] ==
            ['C "' + " ".join(map(str, argv)) + '"'], "actual frontend command differs")
    supplied = {role: (active[role], pins[role]) for role in roles}
    supplied.update({"verilator/" + role: (tools["verilator/" + role].resolve(strict=True), sha)
                     for role, sha in v.VERILATOR_OPENED.items()})
    paths = {str(path): role for role, (path, _) in supplied.items()}
    require(len(paths) == len(supplied), "duplicate canonical frontend file")
    used, tokens = {}, {}
    for raw in rows:
        if not re.match(r"^S\b", raw):
            continue
        f = shlex.split(raw)
        require(len(f) == 9 and f[0] == "S" and all(x.isdecimal() for x in f[1:7])
                and f[-1] in paths, "unexpected or malformed actual HDL open")
        role, path = paths[f[-1]], scope.regular(Path(f[-1]))
        require(role not in used and path.stat().st_size == int(f[1]) and scope.sha(path) == supplied[role][1],
                "duplicated or changed actual HDL/tool input")
        used[role], tokens[role] = path, f[7]
    observed = scope.stamp(used)
    require(set(used) == set(supplied) and tokens == evidence["open_tokens"]
            and digest(json_bytes({role: (observed[role], tokens[role]) for role in used})) == evidence["opened_sha256"],
            "exact actual normalized configuration differs")
    return used, observed


def prerequisites(scope, obj, files, tools, model, with_driver):
    names = (model + "__ALL", "verilated", "verilated_threads")
    source_roles = (DRIVER, GOLD, GOLD_HEADER) if with_driver else ()
    if with_driver:
        names = (Path(DRIVER).stem, Path(GOLD).stem, *names)
    require({p.stem for p in obj.glob("*.o")} == set(names)
            and {p.stem for p in obj.glob("*.d")} == {*names, model + "__ver"},
            "exact independently compiled object/dependency set changed")
    lookup = {str(files[role]): (role, files[role]) for role in source_roles}
    lookup.update({str(path): (role, path) for role, path in tools.items()
                   if role.startswith("verilator/") and path.suffix in (".cpp", ".h")})
    lookup.update({p.name: ("obj/" + p.name, p) for p in obj.iterdir() if p.suffix in (".cpp", ".h")})
    primary = {model + "__ALL": "obj/" + model + "__ALL.cpp"}
    if with_driver:
        primary.update({Path(DRIVER).stem: DRIVER, Path(GOLD).stem: GOLD})
    graph, watched = {}, {}
    for name in names:
        dep = scope.regular(obj / (name + ".d"))
        words = shlex.split(dep.read_text(encoding="utf-8").replace("\\\n", " "))
        require(words[:1] == [name + ".o:"] and len(words) >= 3 and len(words[1:]) == len(set(words[1:]))
                and all(item in lookup for item in words[1:]), f"unbound actual compiler prerequisite: {name}")
        graph[name] = [lookup[word][0] for word in words[1:]]
        require(graph[name][0] == primary.get(name, "verilator/share/verilator/include/" + name + ".cpp")
                and (GOLD_HEADER in graph[name]) == (with_driver and name in (Path(DRIVER).stem, Path(GOLD).stem)),
                f"wrong primary or golden C++ dependency in {name}")
        watched.update({role: scope.regular(path) for role, path in (lookup[word] for word in words[1:])})
        watched["obj/" + dep.name] = dep
        watched["obj/" + name + ".o"] = scope.regular(obj / (name + ".o"))
    return graph, digest(json_bytes(graph)), watched


def check_compile(log, cxx, model, graph, with_driver):
    compiles, links = [], []
    for line in log.splitlines():
        if not line.startswith(str(cxx) + " "):
            continue
        args = shlex.split(line)
        require(args.count("-o") == 1, "actual compiler program omitted an explicit output")
        result = args[args.index("-o") + 1]
        if "-c" in args:
            require("-MMD" in args and (not with_driver or "-std=c++17" in args),
                    "actual native compile did not use the pinned C++ dialect/dependencies")
            compiles.append(result)
        else:
            links.append(result)
    require(len(compiles) == len(set(compiles)) == len(graph) and set(compiles) == {name + ".o" for name in graph}
            and links == [model], "not exactly the witnessed fresh compiles and one real native link")


def model_facts(scope, v, obj, model, command, source, pins, tools, direct, hdl, log, cxx, with_driver):
    by_name = (model + ".h", model + ".mk", model + "_classes.mk", model + "__verFiles.dat")
    initial = {f"obj/{name}": scope.regular(obj / name) for name in by_name}
    require(scope.sha(initial["obj/" + model + ".h"]) == direct["header_sha256"]
            and re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$",
                          initial["obj/" + model + "_classes.mk"].read_bytes()) == [b"0"]
            and not any(p.suffix in (".gch", ".pch") for p in obj.iterdir()), "wrong actual ABI or serial native model")
    text = initial["obj/" + model + "__verFiles.dat"].read_text(encoding="utf-8")
    checker = lambda raw: opened(scope, v, raw, command, source, pins, tools, direct, hdl)
    reads, read_sha = checker(text)
    example = next(line for line in text.splitlines(keepends=True) if line.startswith("S "))
    failed = scope.rejected(checker, {"missing_assert": text.replace(" --assert ", " ", 1),
                                      "missing_open": text.replace(example, "", 1),
                                      "duplicate_open": text + example})
    graph, graph_sha, used = prerequisites(scope, obj, source, tools, model, with_driver)
    require(graph_sha == direct["dependencies_sha256"]
            and {key: len(row) for key, row in graph.items()} == direct["dependency_counts"],
            "fresh model did not match the exact native driver/golden/RTL/runtime dependency graph")
    check_compile(log, cxx, model, graph, with_driver)
    binary = scope.regular(obj / model)
    with binary.open("rb") as stream:
        require(stream.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "not actual executable model ELF")
    return binary, {**initial, **reads, **used, "obj/" + model: binary}, {
        "binary_sha256": scope.sha(binary),
        "header_sha256": scope.sha(initial["obj/" + model + ".h"]),
        "verfiles_sha256": scope.sha(initial["obj/" + model + "__verFiles.dat"]),
        "actual_opened_sha256": read_sha, "open_tokens": direct["open_tokens"],
        "rejected_open_controls": failed, "compiler_prerequisite_sha256": graph_sha,
        "compiler_prerequisite_roles": graph, "compiler_object_count": len(graph), "native_link_count": 1,
    }


def archive(scope, gate, out, folder, extra, labels):
    obj = folder / "obj"
    files = {"obj/" + p.name: scope.regular(p) for p in obj.iterdir()}
    require(not files.keys() & extra.keys(), "nonunique model/archive roles")
    files.update(extra)
    for label in labels:
        name = gate.steps[label]["log"]
        path = scope.regular(out / name)
        require(scope.sha(path) == gate.steps[label]["log_sha256"] and ("logs/" + name) not in files,
                "retained transcript lost original gate identity")
        files["logs/" + name] = path
    frozen = scope.stamp(files)
    target = folder / "native-objects.tar.gz"
    with tarfile.open(target, "x:gz", compresslevel=1) as stream:
        for name, path in sorted(files.items()):
            stream.add(path, arcname=name, recursive=False)
            gate.sample()
    found = {}
    with tarfile.open(target, "r:gz") as stream:
        for member in stream:
            require(member.isfile() and member.name in files and member.name not in found,
                    "unexpected verified archive member")
            with stream.extractfile(member) as payload:
                found[member.name] = digest(payload.read())
    require(found == frozen and scope.stamp(files) == frozen, "archive did not restore all exact produced bytes")
    gate.sample()
    return {"native_archive": target.relative_to(out).as_posix(), "native_archive_sha256": scope.sha(target),
            "archive_members": found, "model_member_count": sum(key.startswith("obj/") for key in found)}


def derive_controls(scope, gate, out, python, paths, bound):
    out_controls = out / "controls"
    out_controls.mkdir()
    result = {"nominal": paths[RTL]}
    for mode in MODES:
        if mode == "nominal":
            continue
        desc = bound["modes"][mode]
        variant = mode.replace("_", "-")
        folder = out_controls / variant
        raw = gate.step("derive-" + mode, (python, "-I", "-S", "-B", paths[PROJECT], variant,
                                          paths[RTL], folder), timeout=15)
        data = json.loads(raw)
        target = scope.regular(folder / Path(RTL).name)
        require(set(data) == {"bytes", "edits", "filename", "git_blob", "input_git_blob", "input_sha256",
                             "inverse_verified", "mode", "sha256"}
                and digest(raw.encode()) == desc["derivation_stdout_sha256"] and data["sha256"] == desc["controller_sha256"]
                and data["input_sha256"] == TRACKED[RTL] and data["input_git_blob"] == bound["overlay_blobs"][RTL]
                and data["git_blob"] == scope.blob(target) and data["inverse_verified"] is True
                and data["mode"] == variant and data["edits"] == 1 and data["bytes"] == target.stat().st_size
                and data["filename"] == target.name and tuple(folder.iterdir()) == (target,)
                and scope.sha(target) == desc["controller_sha256"],
                f"{mode}: actual decoder-only projection or inverse receipt changed")
        result[mode] = target
    return result


def run_policy(scope, v, gate, out, files, pins, tools, executables, direct):
    verilator, make, cxx, _, _ = executables
    folder = out / "policy"
    folder.mkdir()
    obj = folder / "obj"
    hdl = (ROW, POLICY)
    common = ("--assert", "-DASSERTIONS", "--Wall", "--top-module", POLICY_TOP)
    lint = ("--lint-only", *common, "--Mdir", folder / "lint.obj", *(files[role] for role in hdl))
    gate.step("policy-lint", (verilator, *lint), timeout=35)
    cxxarg = shlex.quote(str(cxx))
    build = ("--binary", "-j", "1", "-MAKEFLAGS",
             f"VM_PARALLEL_BUILDS=0 OBJCACHE= CXX={cxxarg} LINK={cxxarg}",
             *common, "--Mdir", obj, *(files[role] for role in hdl))
    log = gate.step("policy-build", (verilator, *build), timeout=55, environment={**gate.env, "MAKE": str(make)})
    binary, watched, facts = model_facts(scope, v, obj, POLICY_MODEL, build, files, pins, tools, direct, hdl, log, cxx, False)
    fixed = scope.stamp(watched)
    raw = gate.step("policy-simulate", (binary,), timeout=20)
    normalized = policy_result(raw, files[POLICY])
    require(normalized == direct["normalized_stdout_sha256"] and scope.stamp(watched) == fixed,
            "package known-values oracle or actual compiled inputs changed during execution")
    facts.update(normalized_stdout_sha256=normalized, stdout_sha256=digest(raw.encode()),
                 result="known_values_pass",
                 rejected_result_controls=scope.rejected(lambda text: policy_result(text, files[POLICY]), {
                     "duplicate": raw + raw,
                     "wrong_finish": raw.replace(":108: Verilog", ":109: Verilog", 1),
                 }))
    facts.update(archive(scope, gate, out, folder, {}, ("policy-lint", "policy-build", "policy-simulate")))
    require(facts["model_member_count"] == direct["model_member_count"]
            and len(facts["archive_members"]) == 26, "incomplete fresh known-policy archive")
    return facts


def run_mode(scope, v, gate, out, files, pins, tools, executables, direct, mode, controller):
    verilator, make, cxx, _, _ = executables
    folder = out / mode
    folder.mkdir()
    obj = folder / "obj"
    source = {**files, RTL: controller}
    source_pins = {**pins, RTL: direct["controller_sha256"]}
    common = ("--assert", "-DASSERTIONS", "-DSIMULATION", "--Wall", "--top-module", TOP,
              "-I" + str(ROOT / "hw/rtl"))
    hdl = tuple(source[role] for role in HDL)
    lint = ("--lint-only", *common, "--Mdir", folder / "lint.obj", *hdl)
    translate = ("--cc", "--exe", "--output-split", "20000", *common, "--Mdir", obj, *hdl,
                 "-CFLAGS", "-std=c++17 -I" + str(ROOT / DV), files[DRIVER], files[GOLD])
    step = lambda key, args, **options: gate.step(mode + "-" + key, args, **options)
    step("lint", (verilator, *lint), timeout=35)
    step("translate", (verilator, *translate), timeout=45)
    verify_model = {name: scope.regular(obj / name)
                    for name in (MODEL + ".h", MODEL + "_classes.mk", MODEL + ".mk", MODEL + "__verFiles.dat")}
    before = scope.stamp(verify_model)
    require(before[MODEL + ".h"] == direct["header_sha256"], "wrong actual precompile generated header")
    opened(scope, v, verify_model[MODEL + "__verFiles.dat"].read_text(encoding="utf-8"), translate,
           source, source_pins, tools, direct, (*HDL, *IMPLICIT))
    inc = verilator.parent.parent / "share/verilator/include"
    gcc = (cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-pedantic", "-fsyntax-only",
           "-I" + str(obj), "-I" + str(ROOT / DV), "-isystem", inc, "-isystem", inc / "vltstd",
           files[DRIVER], files[GOLD])
    require(step("strict-driver", gcc, timeout=30) == "", "actual strict C++17 driver/reference check was not silent")
    cxxarg = shlex.quote(str(cxx))
    compile_args = (make, "-j1", "-f", MODEL + ".mk", "VM_PARALLEL_BUILDS=0", "OBJCACHE=",
                    "CXX=" + cxxarg, "LINK=" + cxxarg, "OPT_FAST=-O0", "OPT_SLOW=-O0")
    log = step("compile", compile_args, cwd=obj, timeout=55)
    require(scope.stamp(verify_model) == before, "changed generated model during the actual compile")
    binary, watched, facts = model_facts(scope, v, obj, MODEL, translate, source, source_pins, tools, direct,
                                       (*HDL, *IMPLICIT), log, cxx, True)
    freeze = scope.stamp(watched)
    raw = step("simulate", (binary, *MODES[mode]), timeout=25)
    def exact(text):
        c = counters(mode, text)
        require(c == direct["counts"] and digest(text.encode()) == direct["stdout_sha256"],
                f"{mode}: actual newly compiled raw controller result changed")
        return c
    c = exact(raw)
    require(scope.stamp(watched) == freeze, f"{mode}: changed actual input/model while executing")
    facts.update(controller_sha256=scope.sha(controller), argv=list(MODES[mode]), counts=c,
                 stdout_sha256=digest(raw.encode()), checks=c["checks"], rejected_result_controls=scope.rejected(exact, {
                     "duplicate_record": raw + raw,
                     "changed_checks": raw.replace(f" checks={c['checks']}", f" checks={c['checks'] + 1}", 1),
                 }))
    argfile = folder / "commands.json"
    scope.write(argfile, json_bytes({
        "lint": list(map(str, (verilator, *lint))), "translate": list(map(str, (verilator, *translate))),
        "strict_driver": list(map(str, gcc)), "compile": list(map(str, compile_args)),
        "compile_cwd": str(obj), "simulate": [str(binary), *MODES[mode]],
    }))
    labels = [mode + "-" + name for name in STEPS]
    if mode != "nominal":
        labels.insert(0, "derive-" + mode)
    facts.update(archive(scope, gate, out, folder,
                         {"inputs/" + controller.name: controller, argfile.name: argfile}, labels))
    require(scope.stamp(watched) == freeze and facts["model_member_count"] == direct["model_member_count"]
            and len(facts["archive_members"]) == (33 if mode == "nominal" else 34),
            f"{mode}: changed model or incomplete full archive before retained receipt")
    return facts

def verify(args, scope, v, out, report, bound, files, pins):
    executables, tools, tool_pins = v.configure_tools(args)
    verilator, _, _, git, python = executables
    runtime = {role: scope.regular(verilator.parent.parent / role.removeprefix("verilator/")) for role in scope.RUNTIME}
    require(v.fingerprints(runtime) == scope.RUNTIME and not (runtime.keys() & tools.keys()),
            "wrong measured runtime files")
    tools.update(runtime)
    tool_pins.update(scope.RUNTIME)
    file_limit = resource.getrlimit(resource.RLIMIT_FSIZE)[1]
    if file_limit == resource.RLIM_INFINITY:
        file_limit = FILE_CAP
    file_limit = min(file_limit, FILE_CAP)
    require(file_limit == FILE_CAP, "host file limit cannot sustain the bounded evidence envelope")
    resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_CAP, FILE_CAP))
    gate = scope.Run(out, v, None, report)
    gate.env.update(PATH="/usr/bin:/bin", VERILATOR_ROOT=str(verilator.parent.parent / "share/verilator"))
    clean = scope.checkout(gate, git, files, "before")
    report.update(checkout=clean, source_sha256=pins, tool_sha256=tool_pins, ordered_hdl=list(HDL))
    require(gate.step("verilator-version", (verilator, "--version"), timeout=10) == v.VERILATOR_VERSION + "\n",
            "wrong measured Verilator frontend")
    controllers = derive_controls(scope, gate, out, python, files, bound)
    controller_pins = scope.stamp(controllers)
    require(controller_pins == {mode: row["controller_sha256"] for mode, row in bound["modes"].items()},
            "not the actual known nominal plus isolated decoder variants")
    report["policy"] = run_policy(scope, v, gate, out, files, pins, tools, executables, bound["policy"])
    for mode in MODES:
        report["modes"][mode] = run_mode(scope, v, gate, out, files, pins, tools, executables,
                                         bound["modes"][mode], mode, controllers[mode])
    rows = report["modes"]
    total = sum(row["checks"] for row in rows.values())
    distinct = len({row["binary_sha256"] for row in rows.values()})
    require(tuple(rows) == tuple(MODES) and distinct == 5 and total == bound["native_checks"]
            and scope.checkout(gate, git, files, "after") == clean and tuple(gate.steps) == PLAN
            and scope.stamp(files) == pins and scope.stamp(controllers) == controller_pins
            and v.fingerprints(tools) == tool_pins and all(scope.sha(out / row["log"]) == row["log_sha256"]
                                                        for row in gate.steps.values()),
            "incomplete separately compiled results or changed committed source/tool/model")
    require(all(scope.sha(out / item["native_archive"]) == item["native_archive_sha256"]
                for item in (report["policy"], *rows.values())), "fresh native archive changed")
    report.update(assertions_enabled=True, independent_model_count=distinct, native_checks=total,
                  projected_controller_sha256=controller_pins)
    gate.sample()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--verify-seal-only", action="store_true")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    if args.verify_seal_only == (args.out_dir is not None):
        parser.error("choose exactly one out-of-tree --out-dir or --verify-seal-only")
    out = None
    report = {"schema_version": 1, "outcome": "fail", "scope": SCOPE, "steps": {}, "modes": {}, "storage": {},
              "bound_process_workflow_sha256": PROCESS_SHA}
    try:
        bound = seal()
        scope, v = workflow()
        files, pins = paths_and_pins(scope, bound)
        if args.verify_seal_only:
            print("P132 direct source, native and package evidence seals match")
            return 0
        target = args.out_dir.resolve()
        require(target == args.out_dir.absolute() and SAFE.fullmatch(str(target))
                and not target.is_relative_to(ROOT), "canonical out-of-tree output required")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "fresh empty invocation directory required")
        out = target
        report["bound_direct"] = bound
        report["storage"].update(required_initial_free_bytes=START, sampled_abort_bytes=ABORT,
                                 persistent_free_floor_bytes=FLOOR, artifact_cap_bytes=CAP,
                                 per_file_cap_bytes=FILE_CAP, sample_interval_seconds=v.POLL_SECONDS)
        verify(args, scope, v, out, report, bound, files, pins)
        report["outcome"] = "pass"
        raw = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
        ledger = {p.relative_to(out).as_posix(): scope.sha(scope.regular(p))
                  for p in out.rglob("*") if p.is_file()}
        ledger["summary.json"] = digest(raw)
        scope.write(out / "verification.sha256",
                    "".join(f"{sha}  {name}\n" for name, sha in sorted(ledger.items())).encode())
        scope.write(out / "summary.json", raw)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError,
            subprocess.SubprocessError, tarfile.TarError) as error:
        report.update(outcome="fail", error=str(error))
        if out is not None:
            try:
                with (out / "summary.failed.json").open("x", encoding="utf-8") as f:
                    json.dump(report, f, sort_keys=True, indent=2)
                    f.write("\n")
            except OSError as failure:
                print(f"P132 failure receipt: {failure}", file=sys.stderr)
        print(f"P132 clean paired permission directory: {error}", file=sys.stderr)
        return 1
    print("P132 clean paired permission directory PASS: five isolated controller images and separate package proof")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
