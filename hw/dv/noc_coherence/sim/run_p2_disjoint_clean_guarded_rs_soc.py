#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh sequential gate for the opt-in disjoint-home clean P2 profile."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
from types import ModuleType


RUNNER = Path(__file__).resolve()
ROOT = RUNNER.parents[4]
DV = "hw/dv/noc_coherence/sim"
SCRIPT = "hw/scripts"
P130 = f"{DV}/run_p2_upper_clean_release_guarded_rs_soc.py"
P130_SHA = "16983af9674f18ab25fcd49ccdcc927fd1f8c399a0b0c05a6466ce9d7d7af538"
NATIVE_ROLE = f"{DV}/run_p2_disjoint_clean_guarded_rs_soc.py"
PARENT = "6391a0c781f49d83aaa078ede9645032b6558867"
POLICY = "hw/rtl/ucie/bridge/VX_p2_disjoint_clean_home_policy_pkg.sv"
PROJECTORS = {
    "guard": f"{SCRIPT}/derive_p131_disjoint_clean_core_guard.py",
    "storage": f"{SCRIPT}/derive_p131_disjoint_clean_storage.py",
    "slice": f"{SCRIPT}/derive_l2_p2_disjoint_clean_release_slice.py",
    "mount": f"{SCRIPT}/derive_p131_disjoint_clean_mount.py",
    "board": f"{DV}/derive_p131_disjoint_clean_board.py",
    "driver": f"{DV}/derive_p131_disjoint_clean_cpp.py",
}
OVERLAYS = (POLICY, *PROJECTORS.values())
TOP = "tb_p2_disjoint_clean_guarded_rs_soc_top"
MODEL = "V" + TOP
GOLD = f"{DV}/p2_golden_ref.cpp"
DERIVED = "derived/disjoint"
GUARD = f"{DERIVED}/VX_p2_disjoint_clean_core_guard.sv"
LANE = f"{DERIVED}/storage/VX_l2_disjoint_clean_typed_storage_lane.sv"
STORAGE = f"{DERIVED}/storage/VX_p2_disjoint_clean_rs_storage_backend.sv"
FSM = f"{DERIVED}/typed/VX_l2_moesi_disjoint_clean_release_typed_fsm.sv"
SLICE = f"{DERIVED}/typed/VX_l2_coh_disjoint_clean_release_typed_slice_top.sv"
BACKEND = f"{DERIVED}/mount/VX_p2_disjoint_clean_rs_slices_top.sv"
MESH = f"{DERIVED}/mount/VX_p2_disjoint_clean_mesh_channel.sv"
SOC = f"{DERIVED}/mount/VX_p2_disjoint_clean_guarded_rs_soc_top.sv"
BOARD = f"{DERIVED}/board/{TOP}.sv"
DRIVER = f"{DERIVED}/dv/{TOP}.cpp"
NEW_SOURCES = (GUARD, LANE, STORAGE, FSM, SLICE, BACKEND, MESH, SOC, BOARD, DRIVER)
MODE_ARGS = {"mounted": (), "lower_media_error": ("--lower-media-error",),
             "wrong_first": ("--wrong-first",), "overlap": ("--overlap",)}
PROFILES = {"normal": ("mounted", "lower_media_error", "wrong_first"), "overlap": ("overlap",)}
PARAMETERS = {"normal": (), "overlap": ("-GINJECT_OVERLAP=1'b1",)}
COMMON_MODE_FIELDS = tuple("""
checks cycles declarations core_accept core_pay legal local_err public_hold guard_issue mesh_req_in mesh_req_out
slice_accept slice_response core_eject order_issue order_alloc order_retire sf_eval sf_hit transient
shared_commit media_invalidate storage_issue storage_result p2_read backing_read foreground_read typed_read
phy_read phy_pay phy_error phy_read_lanes bank_write bank_read bank_ack refresh_mask closed_hold
older_lower_phy_hold upper_public_paid_lower_phy_owed lower_phy_issue_at upper_public_pay_at lower_public_pay_at
old_public_hold_after_order_retire same_line_other_core_denied exact_window_denials
wrong_half_local_under_owner_mask high_exclusive_end format_outer_samples format_inner_samples
format_inner_ready_offer_samples
""".split())
MOUNTED_MODE_FIELDS = tuple("""
local_mesh release_drop release_last release_acks semantic_nack release_hold_after_retire
upper_release_paid_lower_public_held low_sf_way high_sf_way same_line_next_accept_at double_shared_at
low_release_commit_at high_release_commit_at low_release_pay_at high_release_pay_at high_reacquire_commit_at
""".split())
STEPS = ("lint", "translate", "strict-driver", "compile")
DERIVES = tuple("derive-disjoint-" + k for k in PROJECTORS)
ASSUMPTIONS = ("Disjoint whole-line windows: home0 only lower, home1 only upper, clean GETS/PUTS. "
               "Optional real two-home die-zero P2 mesh and actual stock SRAM/directory with modeled RS. "
               "Separately elaborated invalid overlapping-profile clamp; no default, same-line mixed "
               "ownership, writable/snoop mode, physical HBM or fault injection claim.")
SCOPE = "fresh-disjoint-clean-two-home-real-p2-modeled-rs-with-independent-overlap"
FLOOR, CAP = 10 << 30, 384 << 20
ABORT, START = FLOOR + (128 << 20), FLOOR + (512 << 20)
SAFE = re.compile(r"/[A-Za-z0-9_./+\-]+")
DIGEST = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")

# Only a verifiably linked pair of measured direct model archives can
# enable either entry point. Do not insert expected simulator numbers.
DIRECT = {'advisories': ['11fbe6e5b6a2ebcd1fe0dc3be7a1f3f097acb8c672d1247596d626e52dcc01c5',
                'c619e5a99cc6390b1c7628e79dcf8bb7e7221a75671338036440ed058b9ccb78',
                '2026bb11944d5ee2dfaf7ac0c2ead4c270f62aaaaafd7895cb07fe9b3bce89c4'],
 'canonical_source': '63242496e9c39ac8bf78fce353777f84b6ac9963',
 'canonical_tree': '5d26e631518292e8efc47c45d2cbec8458641daf',
 'explicit_count': 72,
 'generated_sha256': {'configured/hw/VX_config.vh': 'ae0d0729b61e6cdb1520cf3eb571329867f73b545f0b5920ae1813ff01a75ca5',
                      'configured/hw/VX_types.vh': '1896f4b7c3872b40bd0f953e0f200ffa143da631f49150399ca098cc7f5cb120',
                      'derived/VX_hbm3e_p2_paired_sector_response_owner.sv': '5ad8296b57bfbb506b65ca3aadbb6301f63538b596673da172fd86e57b0b4835',
                      'derived/VX_hbm3e_rs_slice_backing_port_addr26.sv': 'ac8cfdb64d7b24b1e947be437ef3601fb4207e8079ecd50edcbc34b1198edeee',
                      'derived/disjoint/VX_p2_disjoint_clean_core_guard.sv': '188b574c01ee4acb72cc73918849b48d0d540492bf4ebc714eb38cb73fd9a7ba',
                      'derived/disjoint/board/tb_p2_disjoint_clean_guarded_rs_soc_top.sv': '81b905ac7f2a9fdf6ed53821eb0f233cf25e8dbfec1c1402f5b17ba08b130e2c',
                      'derived/disjoint/dv/tb_p2_disjoint_clean_guarded_rs_soc_top.cpp': 'a9e382d207bd138d36fceb9637dd3fcddc8340852e5722f6decd8799280e0add',
                      'derived/disjoint/mount/VX_p2_disjoint_clean_guarded_rs_soc_top.sv': 'd01905f77baf97ce4e90cacaeb2211969d315ebeffda453dc66c6290685cbb93',
                      'derived/disjoint/mount/VX_p2_disjoint_clean_mesh_channel.sv': '8f0d018cf43a3a3cb32da22254b9e00450ff67775111d9337e21dae7bab2864f',
                      'derived/disjoint/mount/VX_p2_disjoint_clean_rs_slices_top.sv': 'd75e5ac1f1cb73e39485c739a8be2daa89f0947d3b0b7f21da75fa1566b764f6',
                      'derived/disjoint/storage/VX_l2_disjoint_clean_typed_storage_lane.sv': '906b2b489f68affe491f0b814f3732ae779f541af9e70de4f7336fc79c532fee',
                      'derived/disjoint/storage/VX_p2_disjoint_clean_rs_storage_backend.sv': '17092c85fac1423357db70170d593a051dc2f5e7da189fc030aaab3ce2cc43f9',
                      'derived/disjoint/typed/VX_l2_coh_disjoint_clean_release_typed_slice_top.sv': '3f535356797bdb85482ed90a51a5ea22a87e3a14a222dec955fb5723fdcc140c',
                      'derived/disjoint/typed/VX_l2_moesi_disjoint_clean_release_typed_fsm.sv': 'fd63573478da19bd3d6ed2228cb25edd42174f54e7ca0cde6d3b4001ba900e9f',
                      'derived/paired-sector-response-owner.json': '2e26a10c3bcb8ddc0ab7b004f3bbc3bd6b6e33f6e52efbc10ae44e7189df11ad',
                      'derived/paired/VX_l2_coh_paired_sector_typed_slice_top.sv': '6d59ec987c971f9f2f8e940dbb5918aed569322f93b3268a51646c9c8d6ea093',
                      'derived/paired/VX_l2_moesi_paired_sector_typed_fsm.sv': 'ab0a53f2dc8158042ac2e64ca3685ce49ab5ef82192c913da8b89df3017b1482',
                      'derived/paired/paired-sector-typed-slice.json': '237bb33f9d173a19670638deadb993a12d3d217bb5f1a8f3980aa6c08ec10cfd',
                      'derived/rs-slice-backing-addr26.json': 'ccb5b892bb46b14c0e0faeea3a7f92c6fd9c26afba9955550a8260d1a3bc7d0b',
                      'derived/span/VX_hbm3e_banked_guarded_rs_span_service.sv': '374f1286db5e3ad4781e1307fbaa042c05be9ea11012ea7f44b73a8c30c88095',
                      'derived/span/banked-guarded-rs-span.json': '75387a253921deb8c320b8096da3f03b35d657840fe9dce9903bfe3746618878',
                      'derived/upper-release/VX_p2_upper_clean_release_core_guard.sv': '6871c47dca246bd060d3884aaf689c2696999ce299d6bc35b44c27bc3895b9ce',
                      'derived/upper-release/dv/tb_p2_upper_clean_release_guarded_rs_soc_top.cpp': 'd47668148d2388e28792e2e336a58c9f0560ab2829bb4b7bbf8789d03cdf9cce',
                      'derived/upper-release/mount/VX_p2_upper_clean_release_guarded_rs_soc_top.sv': '66cda47404343be61f0654b00f558e5563bf74ca8972c5c12da92a690e786a78',
                      'derived/upper-release/mount/VX_p2_upper_clean_release_mesh_channel.sv': '1ac260a5196f01b7a8013117d2f5904e42a397d689fc12cdce4e14480b9b19f5',
                      'derived/upper-release/mount/VX_p2_upper_clean_release_rs_slices_top.sv': 'b2760f30d65ed13aa1fb812077ef702233b2d3a40a7c328c3d727b1a12914e9f',
                      'derived/upper-release/mount/tb_p2_upper_clean_release_guarded_rs_soc_top.sv': '2c482457e38d4fba65f2a3382d06e10c885462d3571ac3e296c21a5da6d38750',
                      'derived/upper-release/slices/VX_l2_coh_upper_clean_release_typed_slice_top.sv': 'fa14f86bd3176caaef56195cbf6d537108c15e07659ba07eeb9ffc093a41c692',
                      'derived/upper-release/slices/VX_l2_moesi_upper_clean_release_typed_fsm.sv': '3c625c0371d9d52ed22a0ebc1be648cdae4708c317e048c7086e1e1a7e1fd7dd',
                      'derived/upper/VX_p2_upper_clean_core_guard.sv': 'e863ab00d3572bddd1700880222f6eb9e10c47fae4b11061591d6ce7f275a18e',
                      'derived/upper/slices/VX_l2_coh_upper_clean_typed_slice_top.sv': '01e0c57ad4a18af1e3786ad61a61e11d8eefa0be8e9890eabc2922efcae71ed5',
                      'derived/upper/slices/VX_l2_moesi_upper_clean_typed_fsm.sv': '5472b69c2b790e0ec45e0d0aaf6e0256a600aa524463573f74d05de9e53e73de',
                      'derived/upper/storage/VX_l2_upper_clean_typed_storage_lane.sv': 'f12dd8a00781a52a016833ed229db8011f1f9daebca21a9a08b543e56bd215f0',
                      'derived/upper/storage/VX_p2_upper_clean_rs_slices_top.sv': '255d017706ebaad6088f7461f7c915521a09f003449715bf8b7f0c51585996b5',
                      'derived/upper/storage/VX_p2_upper_clean_rs_storage_backend.sv': '65983daeb11c93c51855b58d852ad543a1261744e1482eace5f774e35d02895d',
                      'derived/upper/tb_p2_upper_clean_guarded_rs_soc_top.sv': 'bc7f9f8edefff154664208c39e6c162f4df49505caa6f0269ff3ba217aa70134'},
 'native_checks': 31323,
 'ordered_hdl_sha256': '5362b5149de51d3b723cd8f2f1d28fc0ffddcf6c9dddcb56d923a093ed21d534',
 'overlay_blobs': {'hw/dv/noc_coherence/sim/derive_p131_disjoint_clean_board.py': '8b63b461e3962170ffac06051812e71dcf5dd937',
                   'hw/dv/noc_coherence/sim/derive_p131_disjoint_clean_cpp.py': 'ab48700d256523fa9b88c86e391a2e4c5587acd0',
                   'hw/rtl/ucie/bridge/VX_p2_disjoint_clean_home_policy_pkg.sv': '9ce73b1386fa0dd8f17c6f954598c852246de180',
                   'hw/scripts/derive_l2_p2_disjoint_clean_release_slice.py': 'dc2cb478d49163ab9c4b13953b36771e05fedba0',
                   'hw/scripts/derive_p131_disjoint_clean_core_guard.py': '79b9f5002d11b271b1f4a4b0751a51b0fb9b1cfc',
                   'hw/scripts/derive_p131_disjoint_clean_mount.py': 'cd3f4c1a3a09f4a45b126ac564acd083cf1b9ac3',
                   'hw/scripts/derive_p131_disjoint_clean_storage.py': 'b3f3acba3f3df14737c082530bf5665744efceed'},
 'parent': '6391a0c781f49d83aaa078ede9645032b6558867',
 'profiles': {'normal': {'actual_opened_sha256': 'caf18cd6425223f8809132e043a91e74473393879662033891a7e8e2e8ab39a9',
                         'archive_count': 22,
                         'archive_manifest_sha256': 'fe396aad9156d587bd36829554301849ccd0860f9579a85573c9d18fcbb641c4',
                         'archive_member_ledger_sha256': 'a21b0cd482698c098c4c1226910b6fddddea86fbef5fce5b79e1401893f29e75',
                         'archive_sha256': '47f3832119f2210d5153f7c2224bdfe100dc66ebb74a62ddae2599e51b828535',
                         'binary_sha256': '67b8619150f7fb75e0332be571b986fda5c1973a42e80b20e7392cd2be47b8e5',
                         'direct_build_kind': 'asserted-rtl-static-libraries-plus-fresh-strict-driver-link',
                         'header_sha256': 'b0b87f879a56e8ce4605adbffd9e634d6c641e81f1dff4595819a53f70c0f017',
                         'max_logical_artifact_bytes': 233574798,
                         'min_available_bytes': 11085246464,
                         'model_origins': {'compiled_libraries': {'archive_count': 105,
                                                                  'manifest_sha256': '1cff990938db3cee350538d31b3a0d3732ebc63f2c7c9c18f3b1e15018f807fd',
                                                                  'members_sha256': '2a2e709ab282a8a1a9adef2723c67eef38fee99cdb522d8c5e9d95e6f7124c81',
                                                                  'sha256': '29d0f088c54f180faa4195a8c75d1b9441feaebdfff4907487155655f896861c',
                                                                  'verified_member_ledger_sha256': '4eeecca9b4d987f76d18bf6eabf56bf212c49f411d3b48ebc556686ef148fddd'},
                                           'translated_rtl': {'archive_count': 90,
                                                              'manifest_sha256': 'f643c9fa77643b909166a22227595af6815faa2a35384d7727e4c6d6e01e8106',
                                                              'members_sha256': 'fffd42af968727b01f594c0a2ca1b0eaba0ffc147152271b8634f01fea5db5d8',
                                                              'sha256': '289a2ac8505586f5d5c46ba32fe5788817ea10bc9ce6d2864547517813b44dc1',
                                                              'verified_member_ledger_sha256': 'b06f859694ae88fd9790d32c78ba2c2ddb9bdd4d1ad1565253d3ffefbcebe96e'}},
                         'modes': {'lower_media_error': {'argv': ['--lower-media-error'],
                                                         'counts': {'backing_read': 2,
                                                                    'bank_ack': 2,
                                                                    'bank_read': 1,
                                                                    'bank_write': 1,
                                                                    'checks': 8310,
                                                                    'closed_hold': 0,
                                                                    'core_accept': 3,
                                                                    'core_eject': 3,
                                                                    'core_pay': 3,
                                                                    'cycles': 282,
                                                                    'declarations': 1,
                                                                    'exact_window_denials': 0,
                                                                    'foreground_read': 2,
                                                                    'format_inner_ready_offer_samples': 1,
                                                                    'format_inner_samples': 1,
                                                                    'format_outer_samples': 1,
                                                                    'guard_issue': 3,
                                                                    'high_exclusive_end': 4294967296,
                                                                    'legal': 3,
                                                                    'local_err': 0,
                                                                    'lower_phy_issue_at': 50,
                                                                    'lower_public_pay_at': 218,
                                                                    'media_invalidate': 1,
                                                                    'mesh_req_in': 3,
                                                                    'mesh_req_out': 3,
                                                                    'old_public_hold_after_order_retire': 0,
                                                                    'older_lower_phy_hold': 8,
                                                                    'order_alloc': 3,
                                                                    'order_issue': 3,
                                                                    'order_retire': 3,
                                                                    'p2_read': 2,
                                                                    'phy_error': 1,
                                                                    'phy_pay': 2,
                                                                    'phy_read': 2,
                                                                    'phy_read_lanes': 9,
                                                                    'public_hold': 27,
                                                                    'refresh_mask': 15,
                                                                    'same_line_other_core_denied': 0,
                                                                    'sf_eval': 3,
                                                                    'sf_hit': 1,
                                                                    'shared_commit': 2,
                                                                    'slice_accept': 3,
                                                                    'slice_response': 3,
                                                                    'storage_issue': 3,
                                                                    'storage_result': 3,
                                                                    'transient': 2,
                                                                    'typed_read': 2,
                                                                    'upper_public_paid_lower_phy_owed': 1,
                                                                    'upper_public_pay_at': 183,
                                                                    'wrong_half_local_under_owner_mask': 0},
                                                         'exit_code': 0,
                                                         'fields': ['checks',
                                                                    'cycles',
                                                                    'declarations',
                                                                    'core_accept',
                                                                    'core_pay',
                                                                    'legal',
                                                                    'local_err',
                                                                    'public_hold',
                                                                    'guard_issue',
                                                                    'mesh_req_in',
                                                                    'mesh_req_out',
                                                                    'slice_accept',
                                                                    'slice_response',
                                                                    'core_eject',
                                                                    'order_issue',
                                                                    'order_alloc',
                                                                    'order_retire',
                                                                    'sf_eval',
                                                                    'sf_hit',
                                                                    'transient',
                                                                    'shared_commit',
                                                                    'media_invalidate',
                                                                    'storage_issue',
                                                                    'storage_result',
                                                                    'p2_read',
                                                                    'backing_read',
                                                                    'foreground_read',
                                                                    'typed_read',
                                                                    'phy_read',
                                                                    'phy_pay',
                                                                    'phy_error',
                                                                    'phy_read_lanes',
                                                                    'bank_write',
                                                                    'bank_read',
                                                                    'bank_ack',
                                                                    'refresh_mask',
                                                                    'closed_hold',
                                                                    'older_lower_phy_hold',
                                                                    'upper_public_paid_lower_phy_owed',
                                                                    'lower_phy_issue_at',
                                                                    'upper_public_pay_at',
                                                                    'lower_public_pay_at',
                                                                    'old_public_hold_after_order_retire',
                                                                    'same_line_other_core_denied',
                                                                    'exact_window_denials',
                                                                    'wrong_half_local_under_owner_mask',
                                                                    'high_exclusive_end',
                                                                    'format_outer_samples',
                                                                    'format_inner_samples',
                                                                    'format_inner_ready_offer_samples'],
                                                         'stdout_sha256': '698caa6d921534bc1033abbb09a3d45b2f42624b99be269b773a60a46d859c8f'},
                                   'mounted': {'argv': [],
                                               'counts': {'backing_read': 2,
                                                          'bank_ack': 5,
                                                          'bank_read': 3,
                                                          'bank_write': 2,
                                                          'checks': 19906,
                                                          'closed_hold': 8,
                                                          'core_accept': 19,
                                                          'core_eject': 8,
                                                          'core_pay': 19,
                                                          'cycles': 678,
                                                          'declarations': 1,
                                                          'double_shared_at': 373,
                                                          'exact_window_denials': 3,
                                                          'foreground_read': 2,
                                                          'format_inner_ready_offer_samples': 1,
                                                          'format_inner_samples': 1,
                                                          'format_outer_samples': 1,
                                                          'guard_issue': 8,
                                                          'high_exclusive_end': 4294967296,
                                                          'high_reacquire_commit_at': 644,
                                                          'high_release_commit_at': 537,
                                                          'high_release_pay_at': 561,
                                                          'high_sf_way': 0,
                                                          'legal': 8,
                                                          'local_err': 11,
                                                          'local_mesh': 1,
                                                          'low_release_commit_at': 500,
                                                          'low_release_pay_at': 570,
                                                          'low_sf_way': 0,
                                                          'lower_phy_issue_at': 125,
                                                          'lower_public_pay_at': 348,
                                                          'media_invalidate': 0,
                                                          'mesh_req_in': 8,
                                                          'mesh_req_out': 8,
                                                          'old_public_hold_after_order_retire': 8,
                                                          'older_lower_phy_hold': 16,
                                                          'order_alloc': 8,
                                                          'order_issue': 8,
                                                          'order_retire': 8,
                                                          'p2_read': 2,
                                                          'phy_error': 0,
                                                          'phy_pay': 2,
                                                          'phy_read': 2,
                                                          'phy_read_lanes': 9,
                                                          'public_hold': 148,
                                                          'refresh_mask': 15,
                                                          'release_acks': 2,
                                                          'release_drop': 1,
                                                          'release_hold_after_retire': 8,
                                                          'release_last': 1,
                                                          'same_line_next_accept_at': 349,
                                                          'same_line_other_core_denied': 9,
                                                          'semantic_nack': 1,
                                                          'sf_eval': 8,
                                                          'sf_hit': 4,
                                                          'shared_commit': 5,
                                                          'slice_accept': 8,
                                                          'slice_response': 8,
                                                          'storage_issue': 5,
                                                          'storage_result': 5,
                                                          'transient': 3,
                                                          'typed_read': 2,
                                                          'upper_public_paid_lower_phy_owed': 1,
                                                          'upper_public_pay_at': 258,
                                                          'upper_release_paid_lower_public_held': 1,
                                                          'wrong_half_local_under_owner_mask': 3},
                                               'exit_code': 0,
                                               'fields': ['checks',
                                                          'cycles',
                                                          'declarations',
                                                          'core_accept',
                                                          'core_pay',
                                                          'legal',
                                                          'local_err',
                                                          'public_hold',
                                                          'guard_issue',
                                                          'mesh_req_in',
                                                          'mesh_req_out',
                                                          'slice_accept',
                                                          'slice_response',
                                                          'core_eject',
                                                          'order_issue',
                                                          'order_alloc',
                                                          'order_retire',
                                                          'sf_eval',
                                                          'sf_hit',
                                                          'transient',
                                                          'shared_commit',
                                                          'media_invalidate',
                                                          'storage_issue',
                                                          'storage_result',
                                                          'p2_read',
                                                          'backing_read',
                                                          'foreground_read',
                                                          'typed_read',
                                                          'phy_read',
                                                          'phy_pay',
                                                          'phy_error',
                                                          'phy_read_lanes',
                                                          'bank_write',
                                                          'bank_read',
                                                          'bank_ack',
                                                          'refresh_mask',
                                                          'closed_hold',
                                                          'older_lower_phy_hold',
                                                          'upper_public_paid_lower_phy_owed',
                                                          'lower_phy_issue_at',
                                                          'upper_public_pay_at',
                                                          'lower_public_pay_at',
                                                          'old_public_hold_after_order_retire',
                                                          'same_line_other_core_denied',
                                                          'exact_window_denials',
                                                          'wrong_half_local_under_owner_mask',
                                                          'high_exclusive_end',
                                                          'format_outer_samples',
                                                          'format_inner_samples',
                                                          'format_inner_ready_offer_samples',
                                                          'local_mesh',
                                                          'release_drop',
                                                          'release_last',
                                                          'release_acks',
                                                          'semantic_nack',
                                                          'release_hold_after_retire',
                                                          'upper_release_paid_lower_public_held',
                                                          'low_sf_way',
                                                          'high_sf_way',
                                                          'same_line_next_accept_at',
                                                          'double_shared_at',
                                                          'low_release_commit_at',
                                                          'high_release_commit_at',
                                                          'low_release_pay_at',
                                                          'high_release_pay_at',
                                                          'high_reacquire_commit_at'],
                                               'stdout_sha256': '410d0bbf9e4c903a68f716545062903d8b135b6d15916233b3a41639cb859128'},
                                   'wrong_first': {'argv': ['--wrong-first'],
                                                   'counts': {'backing_read': 0,
                                                              'bank_ack': 0,
                                                              'bank_read': 0,
                                                              'bank_write': 0,
                                                              'checks': 1549,
                                                              'closed_hold': 76,
                                                              'core_accept': 1,
                                                              'core_eject': 0,
                                                              'core_pay': 1,
                                                              'cycles': 64,
                                                              'declarations': 1,
                                                              'exact_window_denials': 0,
                                                              'foreground_read': 0,
                                                              'format_inner_ready_offer_samples': 1,
                                                              'format_inner_samples': 38,
                                                              'format_outer_samples': 38,
                                                              'guard_issue': 0,
                                                              'high_exclusive_end': 0,
                                                              'legal': 0,
                                                              'local_err': 1,
                                                              'lower_phy_issue_at': 0,
                                                              'lower_public_pay_at': 0,
                                                              'media_invalidate': 0,
                                                              'mesh_req_in': 0,
                                                              'mesh_req_out': 0,
                                                              'old_public_hold_after_order_retire': 0,
                                                              'older_lower_phy_hold': 0,
                                                              'order_alloc': 0,
                                                              'order_issue': 0,
                                                              'order_retire': 0,
                                                              'p2_read': 0,
                                                              'phy_error': 0,
                                                              'phy_pay': 0,
                                                              'phy_read': 0,
                                                              'phy_read_lanes': 0,
                                                              'public_hold': 9,
                                                              'refresh_mask': 15,
                                                              'same_line_other_core_denied': 0,
                                                              'sf_eval': 0,
                                                              'sf_hit': 0,
                                                              'shared_commit': 0,
                                                              'slice_accept': 0,
                                                              'slice_response': 0,
                                                              'storage_issue': 0,
                                                              'storage_result': 0,
                                                              'transient': 0,
                                                              'typed_read': 0,
                                                              'upper_public_paid_lower_phy_owed': 0,
                                                              'upper_public_pay_at': 0,
                                                              'wrong_half_local_under_owner_mask': 0},
                                                   'exit_code': 0,
                                                   'fields': ['checks',
                                                              'cycles',
                                                              'declarations',
                                                              'core_accept',
                                                              'core_pay',
                                                              'legal',
                                                              'local_err',
                                                              'public_hold',
                                                              'guard_issue',
                                                              'mesh_req_in',
                                                              'mesh_req_out',
                                                              'slice_accept',
                                                              'slice_response',
                                                              'core_eject',
                                                              'order_issue',
                                                              'order_alloc',
                                                              'order_retire',
                                                              'sf_eval',
                                                              'sf_hit',
                                                              'transient',
                                                              'shared_commit',
                                                              'media_invalidate',
                                                              'storage_issue',
                                                              'storage_result',
                                                              'p2_read',
                                                              'backing_read',
                                                              'foreground_read',
                                                              'typed_read',
                                                              'phy_read',
                                                              'phy_pay',
                                                              'phy_error',
                                                              'phy_read_lanes',
                                                              'bank_write',
                                                              'bank_read',
                                                              'bank_ack',
                                                              'refresh_mask',
                                                              'closed_hold',
                                                              'older_lower_phy_hold',
                                                              'upper_public_paid_lower_phy_owed',
                                                              'lower_phy_issue_at',
                                                              'upper_public_pay_at',
                                                              'lower_public_pay_at',
                                                              'old_public_hold_after_order_retire',
                                                              'same_line_other_core_denied',
                                                              'exact_window_denials',
                                                              'wrong_half_local_under_owner_mask',
                                                              'high_exclusive_end',
                                                              'format_outer_samples',
                                                              'format_inner_samples',
                                                              'format_inner_ready_offer_samples'],
                                                   'stdout_sha256': '1463f0803f04a50e916889ec8697e8a9edde0444a532ca128cfbfe0b82b5d0d0'}},
                         'opened_count': 92,
                         'parameters': [],
                         'raw_exit_ledger_sha256': '40c76fcb4ed8c3db18e1dff2783e6a3c5a04df633a8b2252b00180bb344bf204',
                         'rtl_unity_graph_sha256': '3bf246e9e1d4e6a56e62513857275fadb5028a936d973524686c631eb1878457',
                         'start_available_bytes': 11340701696,
                         'strict_argv_sha256': '9578028c33bd5a0bb5d322d3bedca76ba76e36c7e57510b80fe957690a07b5b8',
                         'strict_inputs_sha256': '5c5168427cb6ca697f999a79a16f354cd224a2de5189391966bdd4e11c9a5bcf',
                         'strict_stdout_sha256': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
                         'verfiles_sha256': '4ae3826e9da7a2729e25ec46d6939e77eda3d9d443f544f3a81e6cc6ec85af80'},
              'overlap': {'actual_opened_sha256': 'caf18cd6425223f8809132e043a91e74473393879662033891a7e8e2e8ab39a9',
                          'archive_count': 18,
                          'archive_manifest_sha256': 'ce103bd3d797c27df706428859b889f76977444ebe8582a2b87f407229b32003',
                          'archive_member_ledger_sha256': '6ba8a2158494bd0ec53aa5a0ff71dcb98dacddb9a144ef519516cb7cb6e18c7a',
                          'archive_sha256': '5e703a3fb9a0be3abb86c831b1f238c7b01f810f0456119b09d4c655b8ebb790',
                          'binary_sha256': 'fe04549f9d141761e786b20197a089f166dbc6015f43a89d7a710f0425783a20',
                          'direct_build_kind': 'asserted-rtl-static-libraries-plus-fresh-strict-driver-link',
                          'header_sha256': 'b0b87f879a56e8ce4605adbffd9e634d6c641e81f1dff4595819a53f70c0f017',
                          'max_logical_artifact_bytes': 245728873,
                          'min_available_bytes': 11067875328,
                          'model_origins': {'compiled_libraries': {'archive_count': 104,
                                                                   'manifest_sha256': 'd669adf8c2a59db8430ae8aff50925731203c58e1e671d4e7a97e22dacbdf6d6',
                                                                   'members_sha256': '8816d00ac8413ef527e73d9441411b454683eb33d583aae0bc6ef06d1d52fb30',
                                                                   'sha256': 'f3b9cc7858227f6e64b8fbfa64607e3cd658e2fbd4ae9a6b90d06bb6fcad3941',
                                                                   'verified_member_ledger_sha256': '1d0afeaf3d8f02579cbb0494cf74acb3f7b8b0bf802b22661af75291d5a596a1'},
                                            'translated_rtl': {'archive_count': 89,
                                                               'manifest_sha256': 'b4f2dcb51e0045e98f9b48401e62dbd9d02989d3d9802db08ddff6574b81a687',
                                                               'members_sha256': '03936255811def51d39104e59648abce90c1f28f05f9de873ef18b726c0ed28d',
                                                               'sha256': '8de93703995450a5c998f09d328636bbad053364c24e991b9f8773c4d81fe218',
                                                               'verified_member_ledger_sha256': 'fdd4726466e1e0ed675b66e202da84053b04c87bd8e094335180f3f2230aacf9'}},
                          'modes': {'overlap': {'argv': ['--overlap'],
                                                'counts': {'backing_read': 0,
                                                           'bank_ack': 0,
                                                           'bank_read': 0,
                                                           'bank_write': 0,
                                                           'checks': 1558,
                                                           'closed_hold': 98,
                                                           'core_accept': 0,
                                                           'core_eject': 0,
                                                           'core_pay': 0,
                                                           'cycles': 64,
                                                           'declarations': 0,
                                                           'exact_window_denials': 0,
                                                           'foreground_read': 0,
                                                           'format_inner_ready_offer_samples': 57,
                                                           'format_inner_samples': 0,
                                                           'format_outer_samples': 57,
                                                           'guard_issue': 0,
                                                           'high_exclusive_end': 0,
                                                           'legal': 0,
                                                           'local_err': 0,
                                                           'lower_phy_issue_at': 0,
                                                           'lower_public_pay_at': 0,
                                                           'media_invalidate': 0,
                                                           'mesh_req_in': 0,
                                                           'mesh_req_out': 0,
                                                           'old_public_hold_after_order_retire': 0,
                                                           'older_lower_phy_hold': 0,
                                                           'order_alloc': 0,
                                                           'order_issue': 0,
                                                           'order_retire': 0,
                                                           'p2_read': 0,
                                                           'phy_error': 0,
                                                           'phy_pay': 0,
                                                           'phy_read': 0,
                                                           'phy_read_lanes': 0,
                                                           'public_hold': 0,
                                                           'refresh_mask': 15,
                                                           'same_line_other_core_denied': 0,
                                                           'sf_eval': 0,
                                                           'sf_hit': 0,
                                                           'shared_commit': 0,
                                                           'slice_accept': 0,
                                                           'slice_response': 0,
                                                           'storage_issue': 0,
                                                           'storage_result': 0,
                                                           'transient': 0,
                                                           'typed_read': 0,
                                                           'upper_public_paid_lower_phy_owed': 0,
                                                           'upper_public_pay_at': 0,
                                                           'wrong_half_local_under_owner_mask': 0},
                                                'exit_code': 0,
                                                'fields': ['checks',
                                                           'cycles',
                                                           'declarations',
                                                           'core_accept',
                                                           'core_pay',
                                                           'legal',
                                                           'local_err',
                                                           'public_hold',
                                                           'guard_issue',
                                                           'mesh_req_in',
                                                           'mesh_req_out',
                                                           'slice_accept',
                                                           'slice_response',
                                                           'core_eject',
                                                           'order_issue',
                                                           'order_alloc',
                                                           'order_retire',
                                                           'sf_eval',
                                                           'sf_hit',
                                                           'transient',
                                                           'shared_commit',
                                                           'media_invalidate',
                                                           'storage_issue',
                                                           'storage_result',
                                                           'p2_read',
                                                           'backing_read',
                                                           'foreground_read',
                                                           'typed_read',
                                                           'phy_read',
                                                           'phy_pay',
                                                           'phy_error',
                                                           'phy_read_lanes',
                                                           'bank_write',
                                                           'bank_read',
                                                           'bank_ack',
                                                           'refresh_mask',
                                                           'closed_hold',
                                                           'older_lower_phy_hold',
                                                           'upper_public_paid_lower_phy_owed',
                                                           'lower_phy_issue_at',
                                                           'upper_public_pay_at',
                                                           'lower_public_pay_at',
                                                           'old_public_hold_after_order_retire',
                                                           'same_line_other_core_denied',
                                                           'exact_window_denials',
                                                           'wrong_half_local_under_owner_mask',
                                                           'high_exclusive_end',
                                                           'format_outer_samples',
                                                           'format_inner_samples',
                                                           'format_inner_ready_offer_samples'],
                                                'stdout_sha256': '72f6b52ade3ba36cd3868444080a23082a55dd8eddaa4b6b1266221591d3dd35'}},
                          'opened_count': 92,
                          'parameters': ["-GINJECT_OVERLAP=1'b1"],
                          'raw_exit_ledger_sha256': '53e09323b8882d531dee5aeaa49999eeea36872217cb96a07c281f800bfb3a01',
                          'rtl_unity_graph_sha256': 'afc93aed2a352c5969c366d06a876d7056850962dc177754e7708075d908296a',
                          'start_available_bytes': 11312902144,
                          'strict_argv_sha256': '7907a89392466d29d8a37ad9b19099c777c5f6174dbce2d06c072de4b15f5013',
                          'strict_inputs_sha256': '7b7b1a2a176447528300a4eb56c822bdfda9e26bd8bbc65bbbb8622f67cb9fbd',
                          'strict_stdout_sha256': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
                          'verfiles_sha256': '87aff70a51216cf76c1034d4d8599fa69b36aef9ec36555e45a10513e99c1b78'}},
 'projection_stdout_sha256': {'derive-disjoint-board': '9f77551ddaf6fe81cd95edefbdd77a248f1ffcb71a4d7b01ea4ff2b1e2f3fa17',
                              'derive-disjoint-driver': '1d4074f35354ffd1e1082dfc54a3b54c16f5d75647a6fa32ecb7dda15758f58f',
                              'derive-disjoint-guard': '2c5879d92c6c7801083d98bacc2358fffa9213a2a5ba84b47260067ffc0d4463',
                              'derive-disjoint-mount': '1ad4d106db0efaffb6e0500c5b8f8d19d47765924a2b19de8a59b94290187f96',
                              'derive-disjoint-slice': 'f8d23756530089d07c75e23da91deb20eb5e6b5f2f0f3bc9a193934a5a1a30cd',
                              'derive-disjoint-storage': '516a36e74c54da60ed54547dfd0f2c5119cdb70b53dd6d75919b595e2dec8dc6',
                              'derive-release-driver': '2c12cea26bfe9423189f81f0ad16fbdac33b7685b29afbf2a5d7b032c06b0533',
                              'derive-release-guard': '4e238c3ef6dff963f1653199649ca8ea6e2d18f263dc5ba9c42a2cc05adc039b',
                              'derive-release-mount': 'fe6926dceb2badbf55d98191b89fe53ec4b5c00198b199432550f65aa16a7002',
                              'derive-release-slice': '1b656b68ac11c6ed6f2a26690fc7872a6339a75563b15c6f2e2fbda62a35dbff',
                              'derive-upper-backend': '21b4c0346cdd8860a943da3f7342dc312b9e5b979bddc0b205289a742a302ad1',
                              'derive-upper-board': '0c4a2ccb8812d85f3e332906ca7537d0023a1f286a1d017c52642cc36ee9fa49',
                              'derive-upper-guard': '75ebe58d06235199fe087598c34a1b2866e418aa8e714390c88c47c0966768c2',
                              'derive-upper-slices': '3c84af10c504b0cf506362eabab410746ae5003ca43729bd3a0e54c34d80a84a'},
 'scope': 'fresh-disjoint-clean-two-home-real-p2-modeled-rs-with-independent-overlap',
 'tracked_keys_sha256': '8d8a47617f296276b11a732e6ea34738ea66948eb04cd95d7842be6a5240c1e2',
 'tracked_sha256': {'VX_config.toml': 'a1c49de52a0373b5f74706528d46bea1181c54f7769dd03994e033c7ddd710bf',
                    'VX_types.toml': 'f8eb0b3343f66ebe0a3c9030c8c9150c13638e7c23744b00b2fcf8ce005d5f23',
                    'ci/gen_config.py': 'b710a1b80c89d327adf079e61aec9f5d4f950d89342b633b6b00871e50abe165',
                    'hw/dv/hbm_de/p102_rs_codeword_ref.hpp': 'f2bb9211af02e650515dfd3aba5ae386207161168029f253c98270d37e7fbe51',
                    'hw/dv/hbm_de/run_hbm3e_banked_guarded_rs_span_service.py': '7fba9731d3b351133c268258972c62a8f7ba99fe45d0121ce1370135a9bb3660',
                    'hw/dv/hbm_de/run_hbm3e_p2_response_owner.py': '51843e56694686e736ba24c9e8d2f161ff880d67664a9a23eda34ffee8903e34',
                    'hw/dv/noc_coherence/sim/derive_p130_upper_clean_release_cpp.py': '2bb35ce8b2a77c225f9533709f7fc08b613b64ea40997ce932fcf421379045e9',
                    'hw/dv/noc_coherence/sim/derive_p131_disjoint_clean_board.py': '393ac69fad083525f5ee14b0f84e87d19d8c6c5a7037b99ad31fcb954cc24c02',
                    'hw/dv/noc_coherence/sim/derive_p131_disjoint_clean_cpp.py': '9a3be0288ab6dc427cdd373c80c4f17b02f14a51f3551b23915a8ae68d556432',
                    'hw/dv/noc_coherence/sim/p2_golden_ref.cpp': '8f9681ca24c22953e34689c75e6271665cea4cf390e7653ad58fd5558d546852',
                    'hw/dv/noc_coherence/sim/p2_golden_ref.h': 'bdaad94d8386a7795659882f9b933439ac5a4e8bc598961027849bca5e28de22',
                    'hw/dv/noc_coherence/sim/run_dv.py': 'a17d250f43a7dc519ebcc04c1a09ba6b91aac147a3177215fb736f76ce0b74a3',
                    'hw/dv/noc_coherence/sim/run_p2_guarded_rs_single_die.py': '4ccee496f585ccf666706b1a4a536b23ec2e8a6a1ec27f445cd842a7841d5e96',
                    'hw/dv/noc_coherence/sim/run_p2_paired_sector_guarded_rs_storage.py': 'c31a4f28a048a930c11cf8fa1e5486b41ba59dffa19baaee7eee820f6744fa68',
                    'hw/dv/noc_coherence/sim/run_p2_typed_coherent_rs_slice.py': '32cad9b2ad03c362f3d1db81af54244addf8bf2987e7161baba9c09a0554bd9a',
                    'hw/dv/noc_coherence/sim/run_p2_upper_clean_guarded_rs_soc.py': '1484425318199cb270953ec5a178a91ca450bbb8a15fe4c7f40db2adb621d88c',
                    'hw/dv/noc_coherence/sim/run_p2_upper_clean_release_guarded_rs_soc.py': '16983af9674f18ab25fcd49ccdcc927fd1f8c399a0b0c05a6466ce9d7d7af538',
                    'hw/dv/noc_coherence/sim/tb_p2_typed_coherent_rs_slice_top.sv': '052c4334a00c1cd73546b99b4861be1e49b8ca73f8d070b552643cc1466f6d6b',
                    'hw/dv/noc_coherence/sim/tb_p2_upper_clean_guarded_rs_soc_top.cpp': 'f275fe74a4c16099c4c4bc112668c3da4eb48290758387511950e91ba1c8ec64',
                    'hw/rtl/VX_define.vh': '15b07896d0efee1253a969efa4444cd9d2159b107cc4149258ce37a08c39e0bd',
                    'hw/rtl/VX_platform.vh': '0161f0a9d641fa2c562de7c429ddf4c2bcb518a437b04e5b1ad411bf1067407e',
                    'hw/rtl/VX_scope.vh': '14994f4f9bb6591bf03f2e52ded64351e9859c558919a14e83fe2c72d8fd9008',
                    'hw/rtl/coherence/VX_l2_moesi_pkg.sv': '0f3b1e303e053d614233aa0e58970f72ab4bad884d9b6f30794f868b31c5eeae',
                    'hw/rtl/coherence/dir/VX_l2_ack_collector.sv': 'e143e5342c006a7c1928d0aef92be7fcb893e565c45d190f42827da537649328',
                    'hw/rtl/coherence/dir/VX_l2_coh_order_q.sv': '33563717710ede34e3e1fed043246d91e97e812c86ce2601dbb1f1324cb0d3b8',
                    'hw/rtl/coherence/dir/VX_l2_coh_slice_top.sv': '99b2f44281de486903c0e8a2fa83d89e2ab5b47d686a7f4d53a1a90115370892',
                    'hw/rtl/coherence/dir/VX_l2_dir_perf_mon.sv': '2c8ce1859f1916d3390b1baf83f3edb9f29ca67a8d8a5da04f70be1639243021',
                    'hw/rtl/coherence/dir/VX_l2_dir_sram.sv': '279a61e10f1c888074c6ac5f1c27aa047d1a098c1723de4e4674dc2ac7aad742',
                    'hw/rtl/coherence/dir/VX_l2_moesi_fsm.sv': 'ac64cce1eca02fa5d4d05a111b14654185fde8facd24f5b330a7e0c229a2925d',
                    'hw/rtl/coherence/dir/VX_l2_race_resolver.sv': '2ee9ea2b508f5de7e22e25acd7a9680d3b50a61549058448cbd532175667369c',
                    'hw/rtl/coherence/dir/VX_l2_sharer_tracker.sv': '94c8587f1ef6297e98c1af873d626c5ba8cf92711bec610d8bb51dcc11e43ec1',
                    'hw/rtl/coherence/dir/VX_l2_snoop_filter.sv': 'ec4b21635770eb8cf507a6b7759d1454639e5f7c005b8588ecb28e2d67681a5b',
                    'hw/rtl/coherence/dir/VX_l2_snp_gen.sv': '429ffdf524e9c94a099ae84cdeefa4a7276b2f4df6628c6ace05401a863d3f66',
                    'hw/rtl/coherence/l2_slc/VX_l2_coherent_typed_storage_lane.sv': 'd4614f5fcddcb2493129e8bbdbcf2f8937124a8f9ec375d488fa4e276ce26690',
                    'hw/rtl/coherence/l2_slc/VX_l2_data_bank.sv': '4487b78dcc3038752255c9145a8c2ea8fc28c63455a62f1937b8cba762c704ec',
                    'hw/rtl/coherence/l2_slc/VX_l2_ecc_dec.sv': 'e300783dce05434a452d12dc61c87898db36c6dc03c71a89d3c0736bf34d43f7',
                    'hw/rtl/coherence/l2_slc/VX_l2_ecc_enc.sv': '5f42f827ca2283e42e7c508f5ee5f7ae949a3abbe291641718d943db48f3366a',
                    'hw/rtl/coherence/l2_slc/VX_l2_paired_sector_backing_endpoint.sv': 'bc12ce88a1389768af02efe43bb2159d14c2de77c46556f82b73a488f2052ffc',
                    'hw/rtl/coherence/l2_slc/VX_l2_sector_residency.sv': 'bf50d30b01e9a2061917aedb796b4bbd0ff175d643809d69b77254a60b18db6d',
                    'hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_codeword_top.sv': 'b7ec9e2ad20841eae6aeea9d754d9e31156370d6dddd8f6abefe375728414102',
                    'hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_p2_backing_top.sv': '6357c7f088355d0bd16b815e16f34bf4bb87b40413e37b48dd6116364ea604e7',
                    'hw/rtl/hbm3e/VX_hbm3e_banked_guarded_rs_patrol_service.sv': '353b6314206e082f11cdd77115b8229e32ab172ca3cd2abf35f6255dec654e79',
                    'hw/rtl/hbm3e/VX_hbm3e_banked_guarded_secded_span_service.sv': '362191d2a97d78c58ceb44d479bac8ca6a2f93e7d20aa48b7691173f9cfa2566',
                    'hw/rtl/hbm3e/VX_hbm3e_beat_guard.sv': '696abdf3ae060cb191436113caee32e16444b8f790daf19e332d9c1115ead65e',
                    'hw/rtl/hbm3e/VX_hbm3e_channel_guard_router.sv': '80656e7418e2417443ca14787a3de4d5a5cb32cb77c0b2477f9d0474a787b250',
                    'hw/rtl/hbm3e/VX_hbm3e_codeword_channel.sv': '10670caa0e67e16a651b3e5899df5811e24e02650cedfce1eeb1badd35088093',
                    'hw/rtl/hbm3e/VX_hbm3e_codeword_port.sv': '7f84930fc919305c3b15d7fe379473285612f9692c00fdb4aa6d3084ca451173',
                    'hw/rtl/hbm3e/VX_hbm3e_guarded_scrub_patrol.sv': '9a247656182afd5e1d15450271716f434cae44fa3272b519198c5ce75b0be71c',
                    'hw/rtl/hbm3e/VX_hbm3e_guarded_scrub_port.sv': '36efff2b0c2c269cb64b9b074b655c33764b80edfe365d08de353e1d7e2fbbd5',
                    'hw/rtl/hbm3e/VX_hbm3e_p2_response_owner.sv': '26bafa5331514eb590594d5da18601410c7237d191a9f5ca5f5808d017938f25',
                    'hw/rtl/hbm3e/VX_hbm3e_rs_slice_backing_port.sv': 'd80d67a91c51ea6b37a0cabafac4c11206fd0069c60da753991ad530af3a99c8',
                    'hw/rtl/hbm3e/VX_hbm3e_scheduler.sv': '3c7bb748ceeaf761f43b5a192919584c612ab33e00c7825cadb9f80b14dcfa68',
                    'hw/rtl/hbm3e/VX_hbm3e_secded.sv': 'fd4b2a4bab1b1f502f660f3c263441c9f108ec12cb8f1c61845ec428d5bb9024',
                    'hw/rtl/hbm3e/VX_hbm3e_symbol_ecc.sv': 'a7109a56706c9704bc4ffe8221fe6cbb7af52d2e3093d91a9d2751f29e65f699',
                    'hw/rtl/libs/VX_demux.sv': '49a5e32d4b422d5b44dd9138394a850d9e2da05ae5eeb88b827345ba283cf8fc',
                    'hw/rtl/libs/VX_dp_ram.sv': '2708a65f9788390a1d6d52f14f5c80e5c12e24d6c2da0d5024df810b136e7c31',
                    'hw/rtl/libs/VX_fifo_queue.sv': '40e572041434d04acefc5a4280d3a120d616d9ff13a6444bf0302807469bb217',
                    'hw/rtl/libs/VX_find_first.sv': '148dbbfbc0eba6b9bb53a3a6ef656556a90fb71b5630329b206bfbd132cdee90',
                    'hw/rtl/libs/VX_onehot_encoder.sv': '0a6126e4509848399439ce33e06c04ed9ca3a971b9a941a522e2056d4a7ecada',
                    'hw/rtl/libs/VX_onehot_mux.sv': 'd770e18f95bc6c87c99eba755ab49750ec439a2fc9d2e047daeb2ab5e91b7a97',
                    'hw/rtl/libs/VX_pending_size.sv': '9b39947b0b624bf6cb400ef45f421b50d5d7631aa73acd121c86afc9f164e143',
                    'hw/rtl/libs/VX_popcount.sv': '4f9de6af2cfc56820889a5562a9060a5c9373c5b61eddcff375fdf392da8bc1c',
                    'hw/rtl/libs/VX_rr_arbiter.sv': 'f201d241be65f955bc565d28d6a2af588a2542f504031805ad0703b9ccd24c0f',
                    'hw/rtl/libs/VX_sp_ram.sv': '2933fcb239d5379d20ab970f601497e27edc92dee375b822346a376d8fd411ad',
                    'hw/rtl/noc/VX_noc_pkg.sv': 'cff63bc554d2a11e93242e5d069880909dc67b23d8aa827bfe74a07df4150085',
                    'hw/rtl/noc/fabric/VX_noc_coh_bridge.sv': '3e489a7a2548d6b393d18b70e5b605066b7199c584a5c30bd31ea9b44456dace',
                    'hw/rtl/noc/fabric/VX_noc_deadlock_wdt.sv': '23278182191b0d10e21c9991254c5bd463d300da17c49f62ab1866d858b90429',
                    'hw/rtl/noc/fabric/VX_noc_flit_ecc_dec.sv': 'bcf9ee99e9398007c0c6b9bd2c34bdc3a416c8f95c3fbbcbe442b5af57be95f2',
                    'hw/rtl/noc/fabric/VX_noc_flit_ecc_enc.sv': '78a4dc528b654dcc08b6ac67ddcb972d45e6d62d6eafceb02a2e3dd77541414b',
                    'hw/rtl/noc/fabric/VX_noc_link_pipe.sv': '1a288c19447ca9cf31f7234aa06328364e7a954cf8974610dbed9d4bbb84223e',
                    'hw/rtl/noc/fabric/VX_noc_mesh_top.sv': '39c9f6ef942635bef054b3720915a9045f700c45c77d34be9e484bfbc96d5d80',
                    'hw/rtl/noc/fabric/VX_noc_niu_rx.sv': 'b6c9c6d088ebd9a3c965aa3aa1d941441fc1acacd19bf0110722ecb2441c00c1',
                    'hw/rtl/noc/fabric/VX_noc_niu_tx.sv': 'de9cfd329e4758e215d9e90755898330ef445744fbab7845c69d28abc0376fe3',
                    'hw/rtl/noc/fabric/VX_noc_perf_mon.sv': '6458276b7b5b3390004971f26b8d1cb8c84ad31f88c4882e49ca16c89d60865f',
                    'hw/rtl/noc/qos_coll/VX_noc_adaptive_advisor.sv': 'dd7c9f06303e890c673ed7a9ab2e2c7ccd545dc363ebcbcb17895418afd06bdf',
                    'hw/rtl/noc/qos_coll/VX_noc_adv_fabric_ext.sv': '06dacf457ed68076883fb38b3a0e971a639a0988db1221a5ee64ca6a783bf927',
                    'hw/rtl/noc/qos_coll/VX_noc_age_matrix.sv': '4046270d9f519c2929e66c0a8a1d93a9b4efd53460f02bffdd8ec68f3e290f50',
                    'hw/rtl/noc/qos_coll/VX_noc_coll_tree_engine.sv': 'dd31d797bc76ebc3d94d89463df951fa0d1e3b9d774570bacc00118a75817e5b',
                    'hw/rtl/noc/qos_coll/VX_noc_congestion_ctrl.sv': '275575dbf684484b90bca6c18b902a02fb7a64933634b441c4d52a0be7d9b54b',
                    'hw/rtl/noc/qos_coll/VX_noc_pkt_rob.sv': '38c9c19eff1ad6ce3bd54a67f69e2c0d7190f1c4f0cb3dad092ed12d4ab69467',
                    'hw/rtl/noc/qos_coll/VX_noc_token_bucket.sv': 'e165bffb6252e551be276c6bc1da69e7173b3cd33a9b1130490b62af0b1348e4',
                    'hw/rtl/noc/qos_coll/VX_noc_trace_capture.sv': 'daffd7a122deb225be9d51c15eb4f36a5e4b4eefd19de25c865c1bb0893959f1',
                    'hw/rtl/noc/router/VX_noc_credit_ctrl.sv': '5374485096e509b36ed2d0b0378932392cba9399cdeccb271a85ec3052fb7466',
                    'hw/rtl/noc/router/VX_noc_escape_vc_ctrl.sv': '3416bf3b6cfcc47daac08d57e980f0585f887c23e6acde6d57932f4c24a5b69c',
                    'hw/rtl/noc/router/VX_noc_flit_latch.sv': '4ba9324bc7acb1964131686e21a2918f2b2e95a464ca3b1cecfb7cace7997578',
                    'hw/rtl/noc/router/VX_noc_input_vc_buf.sv': 'a0cf58b95eccbe8154399882f9cebb656c8d5683e9dd274a15d0016516ad8769',
                    'hw/rtl/noc/router/VX_noc_mcast_fork.sv': '214d60564b26e4c333e4061f305187a5f7ac007293041c6ffe8e3e702b4a891f',
                    'hw/rtl/noc/router/VX_noc_qos_arbiter.sv': '6ba762af5a009e6405d8fc180afb447d66a03ca8bb4dabae680bdad199138893',
                    'hw/rtl/noc/router/VX_noc_route_comp.sv': 'c6f1c36d76d7d0efc8150696d1ae7ff6259f0171ed49cbc436eba2a1831bf760',
                    'hw/rtl/noc/router/VX_noc_router_telemetry.sv': '353d34a7eebb289f8b77c7cd4e310e40ef1deeee8e3d7f388d70b3041f9ac1f7',
                    'hw/rtl/noc/router/VX_noc_router_top.sv': 'a1c1f616c32e5ac0c5e577a080b11b2a97503928a8e08c5c030e6ad15b850ee1',
                    'hw/rtl/noc/router/VX_noc_sw_alloc.sv': '49c45ce9e8e2ed90422d0c4593c06b91f3544fd319d46b4e78e2eaa54aa2e689',
                    'hw/rtl/noc/router/VX_noc_vc_alloc.sv': '2661bd2384cb51363aefe06f6841d8e47b10ec3c1ae35467747ca49050e6b16e',
                    'hw/rtl/noc/router/VX_noc_vc_state.sv': 'e9e1230ae01a063c416989e7c8ba458a5a1f51724081d416343b0c99c37d1375',
                    'hw/rtl/noc/router/VX_noc_xbar.sv': '3915b6562595bf43a4aa648737378cc9a262d79b2df8ce66e24702de073948a3',
                    'hw/rtl/ucie/VX_p2_coh_bridge_pkg.sv': 'b5a51615856191ef68f54ca70f7e44f1dd46f94378e639d6cf8c6c4851d607a8',
                    'hw/rtl/ucie/VX_ucie_pkg.sv': '5c32dcf08ec081547bb45e7f9c5d483928650f6498dde9d9413b8d94885458e9',
                    'hw/rtl/ucie/bridge/VX_p2_disjoint_clean_home_policy_pkg.sv': 'd3d175abb204a632773cb36827e11236133a0912a33414a2befadeb1eb00c991',
                    'hw/rtl/ucie/bridge/VX_p2_noc_l2_ucie_adapter.sv': 'acf2668067d41a755fa42e5c9f18ae07e08e9167410c1969249767102e39b463',
                    'hw/rtl/ucie/bridge/VX_p2_single_sector_core_guard.sv': '450efb1319e3dd9b04d37756df38145931f0656f7f852750aad4d85dd958f73d',
                    'hw/rtl/ucie/bridge/VX_p2_typed_coherent_rs_slice_top.sv': '9f438bc9caa0491af1248deff781aecc99d3e19a2e1e9e96cc0c4144a5e5573a',
                    'hw/rtl/ucie/bridge/VX_p2_typed_rs_storage_backend_top.sv': 'b5e588a50f060c930425588f615c914f57fb919614e872da393466ccaed8d289',
                    'hw/rtl/ucie/bridge/VX_p2_upper_clean_guarded_rs_soc_top.sv': '1777e349a144f838727e8012c8ebdd57de752b1bf18e4f02031cb540a158a7a2',
                    'hw/rtl/ucie/bridge/VX_p2_upper_clean_mesh_channel.sv': '163290e38086a24f1494fdd9a641e909eda227920649fe599b5224a8ccd640b0',
                    'hw/rtl/ucie/bridge/VX_ucie_d2d_interleave.sv': '6be42353206914beaac883899ee27f434fac79664ed495af26ed41cb4e95e598',
                    'hw/scripts/derive_hbm3e_banked_guarded_rs_span.py': 'a2a7a564eda007a968ac600b0338074466d3f417a21120c9addb3245d38348e3',
                    'hw/scripts/derive_hbm3e_p2_paired_sector_response_owner.py': 'fe61b57a0f4286c5dc79176d0012c694b70c90da99b2314b4baf3c06ff8dad20',
                    'hw/scripts/derive_hbm3e_rs_slice_backing_port_addr26.py': '90e8eb35a7aba4cdb6b3ca2fbed24e795d35eee3eb22169b5e2ac4419f5b1ad1',
                    'hw/scripts/derive_l2_p2_disjoint_clean_release_slice.py': '67a9e42e8b0834fba28a2c9423bbebf3c91324de1a81de519dac87a0d245b0e2',
                    'hw/scripts/derive_l2_paired_sector_typed_slice.py': '492eaaed4d23c942e409c2b097f67dec0f6b77edd7852adb754bd2abbf75d64b',
                    'hw/scripts/derive_p129_upper_clean_backend.py': '007469889e8e2138db3cda6aa13abb6a27d90f13d57eb01f11484a2d1cbdaa9c',
                    'hw/scripts/derive_p129_upper_clean_board.py': 'bc7de790dd0c16e6376079928fce4c86c4618550f358d4838267beed81f9ac5a',
                    'hw/scripts/derive_p129_upper_clean_core_guard.py': 'b2c081d32d32bbc98c7c812619c8d826d66778639b197742b4c1968a32cee9ce',
                    'hw/scripts/derive_p129_upper_clean_slice.py': 'bc42627d8f52dbe7982911fcd2426127eaf0f89b21b7165c954d24a72d717818',
                    'hw/scripts/derive_p130_upper_clean_release_core_guard.py': 'a410717ad83f5a4227698c04c347c43f5bd014dc7861ae529954cd4e5d14364b',
                    'hw/scripts/derive_p130_upper_clean_release_mount.py': '5b146187f14db954cbf7b724a6f248176b05512bd663f90d98578ce312b90e95',
                    'hw/scripts/derive_p130_upper_clean_release_slice.py': '40ca1ceb9c7fdcf8f772dada8e7aa83c2f7ddba0738d41566ec186a96a8071ad',
                    'hw/scripts/derive_p131_disjoint_clean_core_guard.py': '24700bfccd124a25f9460fbd91be0667b7d66fc18bb77527c8de0131786b7b1c',
                    'hw/scripts/derive_p131_disjoint_clean_mount.py': 'b6fa347c87a158fd6c75518df8624b182fa677fc1f058d69a77e044a863c489e',
                    'hw/scripts/derive_p131_disjoint_clean_storage.py': '75eae6e424aa5ded03afdeaa676c181157c838a048c9fcc061d49128beb3e842'}}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(raw):
    return sha256(raw).hexdigest()


def read_p130():
    path = ROOT / P130
    raw = path.read_bytes()
    require(path.resolve(strict=True) == path and digest(raw) == P130_SHA,
            "changed published P130 configured workflow")
    previous = ModuleType("_p131_private_p130")
    previous.__file__ = str(path)
    exec(compile(raw, str(path), "exec", dont_inherit=True), vars(previous))
    require(previous.ROOT == ROOT and previous.RUNNER == path and previous.NATIVE_ROLE == P130,
            "different published P130 rooted input")
    return previous


def call_name(variant, stage):
    return variant + "-" + stage


def load_context():
    previous = read_p130()
    base = previous.load_workflow()
    old = previous.seal(base)
    p129, native, work, _, _, before, implicit, old_plan = base
    _, p118, origin, scope, span = work
    require(len(before) == len(set(before)) == 71 and len(implicit) == 17
            and before[1] == "hw/rtl/coherence/VX_l2_moesi_pkg.sv"
            and before[25:27] == (p129.LANE, p129.TYPED_BACKEND)
            and before[64:] == previous.NEW_HDL
            and tuple(old_plan[21:25]) == STEPS
            and (span.FLOOR, span.CAP, span.ABORT, span.START) == (FLOOR, CAP, ABORT, START),
            "inherited P130 source ordinals or bounded process policy changed")
    roles = (*before[:2], POLICY, *before[2:25], LANE, STORAGE, *before[27:64],
             GUARD, FSM, SLICE, BACKEND, MESH, SOC, BOARD)
    require(len(roles) == len(set(roles)) == 72, "nonunique actual disjoint source order")
    prefix = (*old_plan[:21], *DERIVES)
    plan = (*prefix,
            *(call_name(p, s) for p, modes in PROFILES.items()
              for s in (*STEPS, *("simulate-" + name.replace("_", "-") for name in modes))),
            *old_plan[-4:])
    require(len(plan) == 43 and len(set(plan)) == 43, "unexpected exact P131 process sequence")
    scope.PLAN = plan
    native.TOP, native.MODEL, native.DRIVER = TOP, MODEL, DRIVER
    origin.TOP, origin.MODEL, origin.DRIVER = TOP, MODEL, DRIVER
    origin.HDL, origin.IMPLICIT = roles, implicit
    return previous, base, old, p129, native, origin, scope, span, p118, roles, implicit, prefix, plan


def tracked_keys(context):
    previous, base, _, _, _, _, _, _, _, _, implicit, _, _ = context
    p129, _, work, _, old129, _, _, _ = base
    return previous.canonical_roles(p129, work, old129, implicit) | {P130, *OVERLAYS}


def source_roles(context, direct, *, runner=True):
    previous, base, old, _, _, _, scope, _, _, _, _, _, _ = context
    files, pins = previous.source_roles(base, old)
    new = {k: scope.regular(ROOT / k) for k in OVERLAYS}
    require(not new.keys() & files.keys()
            and {k: scope.blob(path) for k, path in new.items()} == direct["overlay_blobs"],
            "wrong four-generation source overlays")
    files.update(new)
    pins.update(scope.stamp(new))
    require(pins == direct["tracked_sha256"] and all(SAFE.fullmatch(str(path)) for path in files.values()),
            "unbound P131 tracked source bytes")
    if runner:
        require(RUNNER == ROOT / NATIVE_ROLE and RUNNER.is_file(), "expected tracked P131 runner role")
        files[NATIVE_ROLE] = scope.regular(RUNNER)
        pins[NATIVE_ROLE] = scope.sha(RUNNER)
    return files, pins


def project(context, gate, out, python, paths):
    previous, base, old, p129, _, _, scope, _, _, _, _, _, _ = context
    frozen, receipts = previous.projections(base, gate, out, python, paths)
    require(scope.stamp(frozen) == old["generated_sha256"] and receipts == old["projection_stdout_sha256"],
            "fresh P130/P129 source derivation or inverse changed")
    (out / DERIVED).mkdir()
    argv = {
        "guard": (frozen[previous.GUARD], out / GUARD),
        "storage": ("--lane", frozen[p129.LANE], "--backend", frozen[p129.TYPED_BACKEND],
                    "--out-dir", (out / LANE).parent),
        "slice": ("--fsm", frozen[previous.FSM], "--slice", frozen[previous.SLICE], "--out-dir", (out / FSM).parent),
        "mount": ("--soc", frozen[previous.SOC], "--mesh", frozen[previous.MESH],
                  "--slices", frozen[previous.BACKEND], "--out-dir", (out / SOC).parent),
        "board": ("--board", frozen[previous.BOARD], "--out-dir", (out / BOARD).parent),
        "driver": (frozen[previous.DRIVER], (out / DRIVER).parent),
    }
    combined = dict(receipts)
    for name, role in PROJECTORS.items():
        step = "derive-disjoint-" + name
        text = gate.step(step, (python, "-I", "-S", "-B", paths[role], *argv[name]), timeout=35)
        combined[step] = digest(text.encode())
    new = {role: scope.regular(out / role) for role in NEW_SOURCES}
    require({f.relative_to(out).as_posix() for f in (out / DERIVED).rglob("*") if f.is_file()} == set(new),
            "unexpected reversible P131 output files")
    return {**frozen, **new}, combined


def shape(mode, raw, stanza=None):
    require(mode in MODE_ARGS, f"unsupported measured mode: {mode}")
    start = f"PASS p2_disjoint_clean_guarded_rs_soc_{mode} ".encode("ascii")
    require(raw.startswith(start) and raw.endswith(b"\n") and raw.count(b"\n") == 1,
            f"{mode}: missing unique modeled pass row")
    words = raw[len(start):-1].decode("ascii", "strict").split(" ")
    require(all(re.fullmatch(r"[a-z0-9_]+=(?:0|[1-9][0-9]*)", word) for word in words),
            f"{mode}: malformed measured counter")
    pairs = tuple(item.split("=", 1) for item in words)
    names = tuple(key for key, _ in pairs)
    counts = {key: int(value) for key, value in pairs}
    expected = (*COMMON_MODE_FIELDS, *MOUNTED_MODE_FIELDS) if mode == "mounted" else COMMON_MODE_FIELDS
    require(names == expected and len(counts) == len(pairs)
            and counts["checks"] > 0 and counts["cycles"] > 0,
            f"{mode}: missing independent measured work or changed exact raw schema")
    c = counts
    invalid, cold = mode == "overlap", mode in ("wrong_first", "overlap")
    require(c["declarations"] == int(not invalid)
            and c["core_accept"] == c["core_pay"] == c["legal"] + c["local_err"]
            and c["legal"] == c["guard_issue"] == c["mesh_req_in"] == c["mesh_req_out"] == c["slice_accept"]
                == c["slice_response"] == c["core_eject"] == c["order_issue"] == c["order_alloc"]
                == c["order_retire"] == c["sf_eval"]
            and c["storage_issue"] == c["storage_result"]
            and c["p2_read"] == c["backing_read"] == c["foreground_read"] == c["typed_read"]
                == c["phy_read"] == c["phy_pay"]
            and c["bank_ack"] == c["bank_write"] + c["bank_read"]
            and 0 <= c["format_inner_ready_offer_samples"] <= c["format_outer_samples"]
            and 0 <= c["refresh_mask"] <= 15,
            f"{mode}: core, fabric, directory, SRAM, media or format debts do not reconcile")
    if invalid:
        require(c["format_outer_samples"] >= 8 and c["format_inner_ready_offer_samples"] >= 8
                and c["format_inner_samples"] == c["declarations"] == 0,
                "overlap: true presented format was not clamped independently of actual inner readiness")
    else:
        require(c["format_outer_samples"] == c["format_inner_samples"] and c["format_inner_ready_offer_samples"] >= 1,
                f"{mode}: legal-profile format changed across the real boundary")
    if cold:
        require(c["local_err"] == int(not invalid) and c["refresh_mask"] == 15 and c["closed_hold"] >= 8
                and not any(c[key] for key in ("legal", "storage_issue", "phy_read", "phy_error", "phy_read_lanes",
                    "media_invalidate", "bank_ack", "transient", "shared_commit", "high_exclusive_end",
                    "upper_public_paid_lower_phy_owed", "lower_phy_issue_at", "upper_public_pay_at",
                    "lower_public_pay_at")), f"{mode}: closed demand escaped or autonomous REF did not pass")
    else:
        require(c["phy_read"] == 2 and c["phy_read_lanes"] == 9 and c["high_exclusive_end"] == (1 << 32)
                and c["upper_public_paid_lower_phy_owed"] == 1
                and 0 < c["lower_phy_issue_at"] < c["upper_public_pay_at"] < c["lower_public_pay_at"] < c["cycles"],
                f"{mode}: independent lower and high upper physical modeled receipts are not proven")
    if mode == "lower_media_error":
        require(c["legal"] == c["storage_issue"] == 3 and c["local_err"] == 0
                and c["older_lower_phy_hold"] >= 8 and c["phy_error"] == c["media_invalidate"] == 1
                and c["bank_write"] == c["bank_read"] == 1 and c["shared_commit"] == 2,
                "lower media error: matched failure/no lower installation or unchanged warm upper proof missing")
    elif mode == "mounted":
        require(c["local_err"] == 11 and c["storage_issue"] == c["shared_commit"] == 5
                and c["legal"] == c["storage_issue"] + c["release_acks"] + c["semantic_nack"]
                and c["phy_error"] == c["media_invalidate"] == 0 and c["bank_write"] == 2 and c["bank_read"] == 3
                and c["release_drop"] == c["release_last"] == c["semantic_nack"] == 1
                and c["release_acks"] == c["release_drop"] + c["release_last"] == 2
                and c["wrong_half_local_under_owner_mask"] == c["exact_window_denials"] == 3
                and c["older_lower_phy_hold"] >= 16 and c["old_public_hold_after_order_retire"] >= 8
                and c["same_line_other_core_denied"] >= 9 and c["release_hold_after_retire"] >= 8
                and c["upper_release_paid_lower_public_held"] == 1 and c["local_mesh"] == 1
                and 0 <= c["low_sf_way"] < 4 and 0 <= c["high_sf_way"] < 4
                and c["lower_public_pay_at"] < c["same_line_next_accept_at"] < c["double_shared_at"]
                    < c["low_release_commit_at"] < c["high_release_commit_at"] < c["high_release_pay_at"]
                    < c["low_release_pay_at"] < c["high_reacquire_commit_at"] < c["cycles"],
                "mounted: wrong-half refusal, release commit/payment order or same-line/public ownership proof missing")
    if stanza is not None:
        require(names == tuple(stanza["fields"]) and counts == stanza["counts"]
                and digest(raw) == stanza["stdout_sha256"],
                f"{mode}: measured schema, actual fields or byte receipt changed")
    return names, counts


def mode_raw(mode, stanza):
    body = " ".join(f"{field}={stanza['counts'][field]}" for field in stanza["fields"])
    return f"PASS p2_disjoint_clean_guarded_rs_soc_{mode} {body}\n".encode("ascii")


def seal(context):
    require(isinstance(DIRECT, dict), "actual independently archived P131 models are not sealed")
    _, _, old, p129, _, _, _, span, p118, roles, implicit, _, _ = context
    direct = DIRECT
    require(direct.get("scope") == SCOPE and direct.get("parent") == PARENT
            and direct.get("explicit_count") == len(roles)
            and direct.get("advisories") == list(p118.ADVISORIES)
            and all(OID.fullmatch(direct.get(k, "")) for k in ("canonical_source", "canonical_tree"))
            and DIGEST.fullmatch(direct.get("ordered_hdl_sha256", ""))
            and set(direct.get("overlay_blobs", {})) == set(OVERLAYS)
            and all(OID.fullmatch(x) for x in direct["overlay_blobs"].values())
            and set(direct.get("tracked_sha256", {})) == tracked_keys(context)
            and p129.canonical_keys(direct["tracked_sha256"]) == direct.get("tracked_keys_sha256")
            and set(direct.get("generated_sha256", {})) == {*old["generated_sha256"], *NEW_SOURCES}
            and set(direct.get("projection_stdout_sha256", {})) == {*old["projection_stdout_sha256"], *DERIVES}
            and all(DIGEST.fullmatch(x) for cohort in ("tracked_sha256", "generated_sha256",
                                                      "projection_stdout_sha256") for x in direct[cohort].values())
            and set(direct.get("profiles", {})) == set(PROFILES),
            "unsealed P131 direct/profile evidence")
    hashes = ("archive_sha256", "archive_member_ledger_sha256", "archive_manifest_sha256",
              "raw_exit_ledger_sha256", "strict_argv_sha256", "strict_inputs_sha256", "strict_stdout_sha256",
              "header_sha256", "verfiles_sha256", "binary_sha256", "actual_opened_sha256",
              "rtl_unity_graph_sha256")
    stage_hashes = ("sha256", "manifest_sha256", "members_sha256", "verified_member_ledger_sha256")
    total = 0
    for variant, modes in PROFILES.items():
        row = direct["profiles"][variant]
        require(row["parameters"] == list(PARAMETERS[variant]) and set(row["modes"]) == set(modes)
                and all(DIGEST.fullmatch(row.get(k, "")) for k in hashes)
                and row["strict_stdout_sha256"] == digest(b"")
                and row["opened_count"] == len(roles) + len(implicit) + len(span.VERILATOR_OPENED)
                and row["direct_build_kind"] == "asserted-rtl-static-libraries-plus-fresh-strict-driver-link"
                and row["archive_count"] > 0
                and set(row["model_origins"]) == {"translated_rtl", "compiled_libraries"}
                and all(entry["archive_count"] > 0 and all(DIGEST.fullmatch(entry.get(k, "")) for k in stage_hashes)
                        for entry in row["model_origins"].values())
                and row["start_available_bytes"] >= START and row["min_available_bytes"] >= ABORT
                and 0 < row["max_logical_artifact_bytes"] < CAP,
                f"{variant}: missing exact archived native/direct profile proof")
        for mode in modes:
            record = row["modes"][mode]
            require(record["argv"] == list(MODE_ARGS[mode]) and record["exit_code"] == 0,
                    f"{mode}: actual independent execution not qualified")
            _, counts = shape(mode, mode_raw(mode, record), record)
            total += counts["checks"]
    require(total == direct.get("native_checks") and
            direct["profiles"]["normal"]["binary_sha256"] != direct["profiles"]["overlap"]["binary_sha256"],
            "incomplete modes or same ELF reused for invalid overlap")
    return direct


def commands(context, out, obj, variant, active):
    _, _, _, _, native, _, _, _, _, roles, _, _, _ = context
    finalized = []
    for original in native.commands(out, roles, active):
        index = original.index("--Mdir")
        old = original[index + 1]
        target = obj if original[0] == "--cc" else obj.parent / "lint.obj"
        require(old in (out / "obj", out / "lint.obj"), "changed prior frontend path rule")
        finalized.append((*original[:index], *PARAMETERS[variant], "--Mdir", target, *original[index + 2:]))
    return tuple(finalized)


class FrontendStep:
    """Use the unchanged exact P118 advisory parser on a variant-scoped log."""
    def __init__(self, gate, variant):
        self.gate, self.variant = gate, variant

    def step(self, name, argv, *, timeout):
        return self.gate.step(call_name(self.variant, name), argv, timeout=timeout)


def build_gate(context, out, report):
    scope = context[6]

    class SerialRun(scope.Run):
        variant = None

        def sample(self, *, reserve=False):
            # Sample the aggregate invocation directory, even while only one
            # object tree exists. The previous verified tar still costs space.
            free, size = self.v.disk_sample(self.out)
            records = [self.report["storage"]]
            if self.variant is not None:
                records.append(self.report["profiles"][self.variant]["storage"])
            for row in records:
                row.setdefault("initial_available_bytes", free)
                row["minimum_sampled_available_bytes"] = min(row.get("minimum_sampled_available_bytes", free), free)
                row["maximum_sampled_artifact_bytes"] = max(row.get("maximum_sampled_artifact_bytes", size), size)
                row["last_sampled_available_bytes"] = free
                row["last_sampled_artifact_bytes"] = size
            require(free >= (START if reserve else ABORT) and size <= CAP,
                    f"actual serial storage envelope: {free} free, {size} allocated")
    return SerialRun(out, context[7], None, report)


def reclaim(scope, out, obj, current, pins, archive, archived):
    require(obj == out / obj.parent.name / "obj" and obj.parent.parent == out
            and obj.resolve(strict=True) == obj and archive.parent == obj.parent
            and archive.resolve(strict=True) == archive and current.keys() <= archived.keys()
            and {key: archived[key] for key in current} == pins and scope.stamp(current) == pins
            and tuple(sorted(obj.iterdir())) == tuple(sorted(current.values()))
            and all(path.parent == obj and scope.regular(path) == path for path in current.values()),
            "unverified object/archive provenance before scoped reclaim")
    # The user-created outer output, immutable source, and verified archive
    # are never erased; only this verified invocation's named files.
    for path in current.values():
        path.unlink()
    obj.rmdir()


def run_profile(context, gate, out, variant, direct, paths, pins, derived, active, active_pins,
                tools, tool_pins, executable, prepared):
    _, _, _, p129, native, origin, scope, span, p118, _, _, prefix, _ = context
    verilator, make, cxx, _, _ = executable
    folder, want = out / variant, direct["profiles"][variant]
    folder.mkdir()
    obj = folder / "obj"
    view = gate.report["profiles"][variant] = {"modes": {}, "storage": {},
                                               "parameters": list(PARAMETERS[variant])}
    gate.variant = variant
    gate.sample(reserve=True)
    for sibling in PROFILES:
        require(not (out / sibling / "obj").exists(), "a heavy model is already resident in this invocation")
    lint, translate = commands(context, out, obj, variant, active)
    frontend = FrontendStep(gate, variant)
    advisories = {kind: p118.frontend_step(frontend, scope, span, kind, (verilator, *argv), 100)
                  for kind, argv in (("lint", lint), ("translate", translate))}
    header = scope.regular(obj / (MODEL + ".h"))
    verfiles = scope.regular(obj / (MODEL + "__verFiles.dat"))
    require(scope.sha(header) == want["header_sha256"], f"{variant}: wrong generated asserted header")
    check_open = lambda raw: origin.frontend_opens(scope, span, raw, translate, active, tools, active_pins,
                                                  want["actual_opened_sha256"])
    opened_text = verfiles.read_text()
    opens = check_open(opened_text)
    opened_pins = scope.stamp(opens)
    first = next(line for line in opened_text.splitlines(keepends=True) if line.startswith("S "))
    wrong_parameter = (opened_text.replace(" -GINJECT_OVERLAP=1'b1 ", " ", 1) if variant == "overlap"
                       else opened_text.replace(" --Mdir ", " -GINJECT_OVERLAP=1'b1 --Mdir ", 1))
    controls = scope.rejected(check_open, {
        "removed_assertions": opened_text.replace(" --assert ", " ", 1),
        "swapped_profile_parameter": wrong_parameter,
        "missing_open": opened_text.replace(first, "", 1), "extra_open": opened_text + first,
    })
    require(len(opens) == want["opened_count"], f"{variant}: incomplete actual input opens")
    incl = verilator.parent.parent / "share/verilator/include"
    strict = (cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-pedantic", "-fsyntax-only",
              "-I" + str(obj), "-I" + str(ROOT / DV), "-I" + str(ROOT / origin.HBM_DV),
              "-isystem", incl, "-isystem", incl / "vltstd", active[DRIVER], paths[GOLD])
    initial = scope.stamp(origin.retained_objects(scope, obj))
    require(gate.step(call_name(variant, "strict-driver"), strict, timeout=45) == "",
            f"{variant}: actual strict C++ was not silent")
    argv = (make, "-j2", "-f", MODEL + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
            "CXX=" + str(cxx), "LINK=" + str(cxx), "OPT_FAST=-O0", "OPT_SLOW=-O0")
    build = gate.step(call_name(variant, "compile"), argv, cwd=obj, timeout=300)
    graph, graph_sha, used, files = native.model_role_graph(origin, scope, obj, active, tools)
    compiles = native.validate_compile(origin, cxx, build, graph)
    # The direct run compiled an RTL-only library then linked the strict
    # C++ inputs separately. Compare the shared unity RTL prerequisites,
    # not incompatible CLI-specific full object/dependency inventories.
    unity_sha = digest(p129.canonical_json(graph[MODEL + "__ALL"]))
    require(scope.stamp({key: files[key] for key in initial}) == initial and len(compiles) == 5
            and unity_sha == want["rtl_unity_graph_sha256"],
            f"{variant}: actual fresh compiled RTL unity closure differs")
    binary = scope.regular(obj / MODEL)
    with binary.open("rb") as stream:
        require(stream.read(4) == b"\x7fELF" and binary.stat().st_mode & 0o111, f"{variant}: not an actual ELF")
    elf = scope.sha(binary)
    require(elf not in prepared, "same binary claimed for both parameter profiles")
    files_pins = scope.stamp(files)
    watched = {**files, **used, **derived}
    watched_pins = scope.stamp(watched)
    for mode in PROFILES[variant]:
        require(scope.sha(binary) == elf, f"{mode}: changed exact model before execution")
        combo = (binary, *MODE_ARGS[mode])
        label = call_name(variant, "simulate-" + mode.replace("_", "-"))
        raw = gate.step(label, combo, timeout=45).encode()
        fields, counts = shape(mode, raw, want["modes"][mode])
        require(scope.sha(binary) == elf, f"{mode}: changed exact model during execution")
        rejects = scope.rejected(lambda x: shape(mode, x, want["modes"][mode]), {
            "duplicate_PASS": raw + raw,
            "changed_check_count": raw.replace(f" checks={counts['checks']}".encode(),
                                              f" checks={counts['checks']+1}".encode(), 1),
        })
        view["modes"][mode] = {"argv": list(MODE_ARGS[mode]), "fields": list(fields), "counts": counts,
                               "checks": counts["checks"], "stdout_sha256": digest(raw),
                               "binary_sha256": elf, "rejected_raw_controls": rejects}
    require(tuple(view["modes"]) == PROFILES[variant], f"{variant}: incomplete verified mode outcomes")
    checks = sum(x["checks"] for x in view["modes"].values())
    view.update(binary_sha256=elf, assertions_enabled=True, verified_checks=checks,
                header_sha256=scope.sha(header), verfiles_sha256=scope.sha(verfiles),
                actual_opened_sha256=opened_pins, rejected_open_controls=controls, advisories=advisories,
                compiler_graph_sha256=graph_sha, compiler_prerequisites=graph,
                rtl_unity_graph_sha256=unity_sha, compiler_object_count=len(compiles),
                model_inventory_sha256=p129.canonical_keys(files), model_count=len(files), native_link_count=1)
    argv_receipt = folder / "commands.json"
    milestone = folder / "evidence-before-archive.json"
    scope.write(argv_receipt, p129.canonical_json({
        "lint": list(map(str, (verilator, *lint))), "translate": list(map(str, (verilator, *translate))),
        "strict": list(map(str, strict)), "compile_cwd": str(obj), "compile": list(map(str, argv)),
        "simulate": {mode: [str(binary), *MODE_ARGS[mode]] for mode in PROFILES[variant]},
    }))
    scope.write(milestone, p129.canonical_json({
        "profile": variant, "tracked_sha256": pins, "tool_sha256": tool_pins,
        "generated_sha256": scope.stamp(derived), "model_sha256": files_pins, "result": view,
    }))
    steps = tuple(k for k in gate.steps if k in prefix or k.startswith(variant + "-"))
    logs = {gate.steps[k]["log"]: scope.regular(out / gate.steps[k]["log"]) for k in steps}
    archive, archived = origin.archive_outputs(scope, gate, folder, {
        **files, **derived, **logs, argv_receipt.name: argv_receipt, milestone.name: milestone,
    })
    require(len(archived) == len(files) + len(derived) + len(logs) + 2
            and scope.stamp(paths) == pins and span.fingerprints(tools) == tool_pins
            and scope.stamp(opens) == opened_pins and scope.stamp(watched) == watched_pins
            and all(scope.sha(out / gate.steps[k]["log"]) == gate.steps[k]["log_sha256"] for k in steps),
            f"{variant}: incomplete restored byte archive or changed source/model/process")
    archive_sha = scope.sha(archive)
    reclaim(scope, out, obj, files, files_pins, archive, archived)
    require(scope.sha(archive) == archive_sha and not obj.exists(), "verified owned model reclaim failed")
    view.update(native_archive=archive.relative_to(out).as_posix(), native_archive_sha256=archive_sha,
                archive_members=archived, model_reclaimed_after_archive=True)
    gate.sample()
    gate.variant = None
    prepared.add(elf)


def verify(args, out, report, context, direct, paths, pins):
    _, _, _, p129, _, origin, scope, span, _, roles, _, _, plan = context
    gate = build_gate(context, out, report)
    executable, tools, tools_pins = origin.tool_roles(gate, scope, span, args)
    verilator, _, _, git, python = executable
    gate.env.update(PATH="/usr/bin:/bin", XLEN="64")
    head = scope.checkout(gate, git, paths, "before")
    require(gate.step("verilator-version", (verilator, "--version"), timeout=10) == span.VERILATOR_VERSION + "\n",
            "wrong actual Verilator release")
    derived, receipts = project(context, gate, out, python, paths)
    active = {**paths, **derived}
    derived_pins = scope.stamp(derived)
    active_pins = {**pins, **derived_pins}
    require(derived_pins == direct["generated_sha256"] and receipts == direct["projection_stdout_sha256"]
            and p129.ordered_sha(roles, active_pins) == direct["ordered_hdl_sha256"],
            "wrong actual common fresh derivations, inverse receipts, or HDL source order")
    prepared = set()
    for variant in PROFILES:
        run_profile(context, gate, out, variant, direct, paths, pins, derived, active, active_pins,
                    tools, tools_pins, executable, prepared)
    total = sum(phase["verified_checks"] for phase in report["profiles"].values())
    require(len(prepared) == 2 and total == direct["native_checks"]
            and scope.checkout(gate, git, paths, "after") == head and tuple(gate.steps) == plan,
            "incomplete serial-model receipts or changed tracked checkout")
    require(scope.stamp(paths) == pins and scope.stamp(derived) == derived_pins
            and span.fingerprints(tools) == tools_pins, "changed exact final common source/tool inputs")
    report.update(checkout=head, native_checks=total, independent_model_count=len(prepared),
                  tracked_sha256=pins, tool_sha256=tools_pins,
                  ordered_hdl=list(roles), derivative_sha256=derived_pins)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--verify-seal-only", action="store_true")
    cli.add_argument("--out-dir", type=Path)
    cli.add_argument("--verilator", default="verilator")
    cli.add_argument("--make", default="make")
    args = cli.parse_args()
    if args.verify_seal_only == (args.out_dir is not None):
        cli.error("choose exactly one of --verify-seal-only and --out-dir")
    out = None
    report = {"schema_version": 1, "outcome": "fail", "scope": ASSUMPTIONS, "steps": {},
              "storage": {}, "profiles": {}, "bound_inherited_workflow_sha256": P130_SHA}
    try:
        require(isinstance(DIRECT, dict), "actual independently archived P131 models are not sealed")
        context = load_context()
        bound = seal(context)
        paths, pins = source_roles(context, bound)
        if args.verify_seal_only:
            print("P131 normal and overlap direct archive/source seals match")
            return 0
        target = args.out_dir.resolve()
        require(target == args.out_dir.absolute() and SAFE.fullmatch(str(target))
                and not target.is_relative_to(ROOT), "choose a canonical absolute out-of-tree directory")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "fresh empty named directory required")
        out = target
        report["bound_direct"] = bound
        report["storage"].update(required_initial_free_bytes=START, sampled_abort_bytes=ABORT,
                                 persistent_free_floor_bytes=FLOOR, artifact_cap_bytes=CAP)
        verify(args, out, report, context, bound, paths, pins)
        report["outcome"] = "pass"
        body = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
        scope = context[6]
        ledger = {f.relative_to(out).as_posix(): scope.sha(scope.regular(f))
                  for f in out.rglob("*") if f.is_file()}
        ledger["summary.json"] = digest(body)
        scope.write(out / "verification.sha256",
                    "".join(f"{sha}  {name}\n" for name, sha in sorted(ledger.items())).encode())
        scope.write(out / "summary.json", body)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError,
            subprocess.SubprocessError, tarfile.TarError) as error:
        report.update(outcome="fail", error=str(error))
        if out is not None:
            try:
                with (out / "summary.failed.json").open("x", encoding="utf-8") as stream:
                    json.dump(report, stream, sort_keys=True, indent=2)
                    stream.write("\n")
            except OSError as failure:
                print(f"P131 failure receipt: {failure}", file=sys.stderr)
        print(f"P131 disjoint clean P2 gate: {error}", file=sys.stderr)
        return 1
    print("P131 disjoint clean P2 gate PASS: fresh normal and separately configured overlap model")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
