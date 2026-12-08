#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh configured gate for the opt-in upper clean reader release profile."""

import argparse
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
NATIVE_ROLE = f"{DV}/run_p2_upper_clean_release_guarded_rs_soc.py"
P129 = f"{DV}/run_p2_upper_clean_guarded_rs_soc.py"
P129_SHA256 = "1484425318199cb270953ec5a178a91ca450bbb8a15fe4c7f40db2adb621d88c"
PARENT = "12955da1b62e9d225b96d3be24c9ccd82c5b6165"
SCOPE_NAME = "fresh-die0-upper-clean-reader-release-real-p2-mesh-modeled-rs"
SCOPE = ("Opt-in die-zero 2x1 real P2 RTL, upper-only clean GETS and actual directory PUTS reader release, "
         "with paired SRAM and modeled guarded RS backing. Not default P2, dirty/snoop ownership, "
         "independent mixed-half writes, physical HBM or injected directory UE evidence.")
PROJECTORS = {
    "guard": f"{SCRIPT}/derive_p130_upper_clean_release_core_guard.py",
    "slice": f"{SCRIPT}/derive_p130_upper_clean_release_slice.py",
    "mount": f"{SCRIPT}/derive_p130_upper_clean_release_mount.py",
    "driver": f"{DV}/derive_p130_upper_clean_release_cpp.py",
}
OVERLAYS = tuple(PROJECTORS.values())
TOP = "tb_p2_upper_clean_release_guarded_rs_soc_top"
MODEL = "V" + TOP
RELEASE = "derived/upper-release"
GUARD = f"{RELEASE}/VX_p2_upper_clean_release_core_guard.sv"
FSM = f"{RELEASE}/slices/VX_l2_moesi_upper_clean_release_typed_fsm.sv"
SLICE = f"{RELEASE}/slices/VX_l2_coh_upper_clean_release_typed_slice_top.sv"
BACKEND = f"{RELEASE}/mount/VX_p2_upper_clean_release_rs_slices_top.sv"
MESH = f"{RELEASE}/mount/VX_p2_upper_clean_release_mesh_channel.sv"
SOC = f"{RELEASE}/mount/VX_p2_upper_clean_release_guarded_rs_soc_top.sv"
BOARD = f"{RELEASE}/mount/{TOP}.sv"
DRIVER = f"{RELEASE}/dv/{TOP}.cpp"
NEW_HDL = (GUARD, FSM, SLICE, BACKEND, MESH, SOC, BOARD)
GOLD = f"{DV}/p2_golden_ref.cpp"
CFG = "configured/hw"
ASSERTIONS = ("-DSIMULATION", "-DASSERTIONS", "--assert")
MODE_ARGS = {"mounted": (), "upper_media_error": ("--upper-media-error",), "wrong_first": ("--wrong-first",)}
TERMINALS = {"mounted": "PASS p2_upper_clean_release_guarded_rs_soc_mounted "}
RELEASE_FIELDS = tuple("""
local_mesh release_drop release_last release_acks semantic_nack release_hold_after_retire release_peer_denied
actual_dir_way double_shared_at first_release_commit_at first_release_pay_at last_release_intake_at
last_release_commit_at last_release_pay_at reacquire_commit_at
""".split())
PLAN_SUFFIX = tuple("derive-release-" + key for key in PROJECTORS)
FLOOR = 10 << 30
CAP = 384 << 20
ABORT = FLOOR + (128 << 20)
START = ABORT + CAP
SHA = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")
SAFE = re.compile(r"/[A-Za-z0-9_./+\-]+")

# Filled only from the exact canonical direct overlay and fully verified
# actual binary/archive/modes. Unset scaffolds cannot create output.
DIRECT = {'actual_opened_sha256': '1ecda0212b9f2d26332bdb1a58019f2b71126727ae198f090b606065835c4f8f',
 'advisories': ['11fbe6e5b6a2ebcd1fe0dc3be7a1f3f097acb8c672d1247596d626e52dcc01c5',
                'c619e5a99cc6390b1c7628e79dcf8bb7e7221a75671338036440ed058b9ccb78',
                '2026bb11944d5ee2dfaf7ac0c2ead4c270f62aaaaafd7895cb07fe9b3bce89c4'],
 'archive_count': 22,
 'archive_logical_bytes': 15775031,
 'archive_manifest_sha256': '9225087e23b426dc800b841fc6a6a70c16f3f228e05d4f2671f315ca93f42f5f',
 'archive_member_ledger_sha256': '32a4be21229ad83f7baf2b611f7aca9e4e75096b7f82a0466da0f95b0d136dce',
 'archive_sha256': '1c2f54b6a2fd2349d3586d6d5947a64618445f79d31e89ae93a25fa8a678745e',
 'binary_sha256': '06adca436fb51469ae7efc569d91a4ffe06f96e18ac068d9d4dd051556f195c8',
 'canonical_source': 'd81a67285ed79acc7e11b4f438b2e3fb40dce5ab',
 'canonical_tree': '54271168dd75326d0ab1525f479d27174d023980',
 'compiled_model_origin': {'archive_count': 109,
                           'archive_logical_bytes': 226190633,
                           'archive_manifest_sha256': '0c883b67695a990910b702c7ad034c2917e2f600a3c9e13f95d60d37bfc56a49',
                           'archive_member_ledger_sha256': '11a00b2b4209e4316b378ce199f92bfcfae24b18e8ab7b676baf8731123e45af',
                           'archive_sha256': '588a7a77cd1b55bed53cb8df46e9f991dcf553900f1d5a7bcd24352763636b25',
                           'binary_sha256': 'daaec7682fd8a0c7b138bb999cd9ddcfc6586951bd644122c497ec1930c69e71',
                           'held_failure_input_binding_sha256': 'cf4e4081f7ed9247288358d80670b7c149f146ade0cce1a03deec31cc2a719ca',
                           'mounted_failure_cycle': 623,
                           'mounted_failure_exit': 1,
                           'mounted_failure_stdout_sha256': 'abdd50915d30d505101569303e0dca0f87628466bd98453b32898e72121e72f2'},
 'compiler_graph_sha256': 'a2163ceb471d3b7e9466063dbee8555f4382eb7ab1a8196ccb66fa9623bea8f6',
 'compiler_object_count': 5,
 'direct_build_kind': 'strict-corrected-cpp-relink-of-verified-asserted-r1-rtl',
 'direct_compile_argv_sha256': '3a0ba0743bb2b0da7e97400548df7205dc5040078fe415449880cdbb71e683d8',
 'direct_link_argv_sha256': '53108d405010e8382c9e2efa0ca8d679d8e0b1f8dc5b18472514e441e159df45',
 'direct_new_driver_d_sha256': 'a4f582554aa12deda64b1668abe485505e9abda4be4b18dbcc9ae1c1a5d08aa8',
 'direct_new_driver_o_sha256': '672b0d1bd50f10cfb23c23519a7659a5dd358b4e867ecb6879fa3e3cb1a8b24a',
 'explicit_count': 71,
 'generated_sha256': {'configured/hw/VX_config.vh': 'ae0d0729b61e6cdb1520cf3eb571329867f73b545f0b5920ae1813ff01a75ca5',
                      'configured/hw/VX_types.vh': '1896f4b7c3872b40bd0f953e0f200ffa143da631f49150399ca098cc7f5cb120',
                      'derived/VX_hbm3e_p2_paired_sector_response_owner.sv': '5ad8296b57bfbb506b65ca3aadbb6301f63538b596673da172fd86e57b0b4835',
                      'derived/VX_hbm3e_rs_slice_backing_port_addr26.sv': 'ac8cfdb64d7b24b1e947be437ef3601fb4207e8079ecd50edcbc34b1198edeee',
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
 'header_sha256': 'a7514c2df111097b8da717185c0aa18e6ad73426d97ca0713be0410ce2a85913',
 'model_count': 99,
 'model_inventory_sha256': '5f18ed045c2e1aa78f1a2d5f74f79479c023db4e4139b46d8a0b939aef8d19e1',
 'modes': {'mounted': {'argv': [],
                       'counts': {'actual_dir_way': 0,
                                  'backing_read': 2,
                                  'bank_ack': 6,
                                  'bank_read': 4,
                                  'bank_write': 2,
                                  'checks': 20108,
                                  'closed_hold': 8,
                                  'core_accept': 19,
                                  'core_eject': 10,
                                  'core_pay': 19,
                                  'cycles': 740,
                                  'declarations': 1,
                                  'double_shared_at': 507,
                                  'exact_window_denials': 2,
                                  'first_release_commit_at': 549,
                                  'first_release_pay_at': 573,
                                  'foreground_read': 2,
                                  'guard_issue': 10,
                                  'high_exclusive_end': 4294967296,
                                  'last_release_commit_at': 590,
                                  'last_release_intake_at': 574,
                                  'last_release_pay_at': 609,
                                  'legal': 10,
                                  'local_err': 9,
                                  'local_mesh': 4,
                                  'media_invalidate': 0,
                                  'mesh_req_in': 10,
                                  'mesh_req_out': 10,
                                  'old_public_hold_after_order_retire': 8,
                                  'older_phy_hold': 16,
                                  'order_alloc': 10,
                                  'order_issue': 10,
                                  'order_retire': 10,
                                  'p2_read': 2,
                                  'peer_public_paid_older_phy_owed': 1,
                                  'phy_error': 0,
                                  'phy_pay': 2,
                                  'phy_read': 2,
                                  'phy_read_lanes': 10,
                                  'public_hold': 107,
                                  'reacquire_commit_at': 673,
                                  'refresh_mask': 15,
                                  'release_acks': 2,
                                  'release_drop': 1,
                                  'release_hold_after_retire': 8,
                                  'release_last': 1,
                                  'release_peer_denied': 9,
                                  'semantic_nack': 2,
                                  'sf_eval': 10,
                                  'sf_hit': 6,
                                  'shared_commit': 6,
                                  'slice_accept': 10,
                                  'slice_response': 10,
                                  'storage_issue': 6,
                                  'storage_result': 6,
                                  'transient': 3,
                                  'typed_read': 2,
                                  'warm_pending_denied': 9},
                       'exit_code': 0,
                       'stdout_sha256': 'eacc19b34bd610c10bd9c1cdb81472de434b0614d692bd38c71df51a2237e4e2'},
           'upper_media_error': {'argv': ['--upper-media-error'],
                                 'counts': {'backing_read': 1,
                                            'bank_ack': 0,
                                            'bank_read': 0,
                                            'bank_write': 0,
                                            'checks': 2443,
                                            'closed_hold': 0,
                                            'core_accept': 1,
                                            'core_eject': 1,
                                            'core_pay': 1,
                                            'cycles': 102,
                                            'declarations': 1,
                                            'exact_window_denials': 0,
                                            'foreground_read': 1,
                                            'guard_issue': 1,
                                            'high_exclusive_end': 0,
                                            'legal': 1,
                                            'local_err': 0,
                                            'media_invalidate': 1,
                                            'mesh_req_in': 1,
                                            'mesh_req_out': 1,
                                            'old_public_hold_after_order_retire': 0,
                                            'older_phy_hold': 0,
                                            'order_alloc': 1,
                                            'order_issue': 1,
                                            'order_retire': 1,
                                            'p2_read': 1,
                                            'peer_public_paid_older_phy_owed': 0,
                                            'phy_error': 1,
                                            'phy_pay': 1,
                                            'phy_read': 1,
                                            'phy_read_lanes': 2,
                                            'public_hold': 9,
                                            'refresh_mask': 15,
                                            'sf_eval': 1,
                                            'sf_hit': 0,
                                            'shared_commit': 0,
                                            'slice_accept': 1,
                                            'slice_response': 1,
                                            'storage_issue': 1,
                                            'storage_result': 1,
                                            'transient': 1,
                                            'typed_read': 1,
                                            'warm_pending_denied': 0},
                                 'exit_code': 0,
                                 'stdout_sha256': '91d898619ea36c9cfc54c034c10fadadb34f3f3c035a73f20c90d3ebf89eba81'},
           'wrong_first': {'argv': ['--wrong-first'],
                           'counts': {'backing_read': 0,
                                      'bank_ack': 0,
                                      'bank_read': 0,
                                      'bank_write': 0,
                                      'checks': 1419,
                                      'closed_hold': 46,
                                      'core_accept': 1,
                                      'core_eject': 0,
                                      'core_pay': 1,
                                      'cycles': 64,
                                      'declarations': 1,
                                      'exact_window_denials': 0,
                                      'foreground_read': 0,
                                      'guard_issue': 0,
                                      'high_exclusive_end': 0,
                                      'legal': 0,
                                      'local_err': 1,
                                      'media_invalidate': 0,
                                      'mesh_req_in': 0,
                                      'mesh_req_out': 0,
                                      'old_public_hold_after_order_retire': 0,
                                      'older_phy_hold': 0,
                                      'order_alloc': 0,
                                      'order_issue': 0,
                                      'order_retire': 0,
                                      'p2_read': 0,
                                      'peer_public_paid_older_phy_owed': 0,
                                      'phy_error': 0,
                                      'phy_pay': 0,
                                      'phy_read': 0,
                                      'phy_read_lanes': 0,
                                      'public_hold': 9,
                                      'refresh_mask': 15,
                                      'sf_eval': 0,
                                      'sf_hit': 0,
                                      'shared_commit': 0,
                                      'slice_accept': 0,
                                      'slice_response': 0,
                                      'storage_issue': 0,
                                      'storage_result': 0,
                                      'transient': 0,
                                      'typed_read': 0,
                                      'warm_pending_denied': 0},
                           'exit_code': 0,
                           'stdout_sha256': 'abe9e46139bc50e5087196689169c70989abb5d0591a7cac366b23e40c5e3e6c'}},
 'native_checks': 23970,
 'opened_count': 91,
 'ordered_hdl_sha256': 'adf83d574b75d614f3b708d0bc870126985e0be1a673d4d5aee3eaa8b1ed1537',
 'overlay_blobs': {'hw/dv/noc_coherence/sim/derive_p130_upper_clean_release_cpp.py': '2c3963beaddc25d098c8b05fef6f6474c7b99563',
                   'hw/scripts/derive_p130_upper_clean_release_core_guard.py': '85021a71552dbeb523ce54bc8f333d5ed3f8516d',
                   'hw/scripts/derive_p130_upper_clean_release_mount.py': '199119ec021fa1b56f4d7c5884fb03fb2ef53357',
                   'hw/scripts/derive_p130_upper_clean_release_slice.py': '2348955ed99b199d59b8b8efd65949f55e00bbde'},
 'parent': '12955da1b62e9d225b96d3be24c9ccd82c5b6165',
 'prior_model_input_binding_sha256': '8fde747797d596182c3959b2c2a6981a02a7756cfc0464706c39e7f0e46f916c',
 'projection_stdout_sha256': {'derive-release-driver': '2c12cea26bfe9423189f81f0ad16fbdac33b7685b29afbf2a5d7b032c06b0533',
                              'derive-release-guard': '4e238c3ef6dff963f1653199649ca8ea6e2d18f263dc5ba9c42a2cc05adc039b',
                              'derive-release-mount': 'fe6926dceb2badbf55d98191b89fe53ec4b5c00198b199432550f65aa16a7002',
                              'derive-release-slice': '1b656b68ac11c6ed6f2a26690fc7872a6339a75563b15c6f2e2fbda62a35dbff',
                              'derive-upper-backend': '21b4c0346cdd8860a943da3f7342dc312b9e5b979bddc0b205289a742a302ad1',
                              'derive-upper-board': '0c4a2ccb8812d85f3e332906ca7537d0023a1f286a1d017c52642cc36ee9fa49',
                              'derive-upper-guard': '75ebe58d06235199fe087598c34a1b2866e418aa8e714390c88c47c0966768c2',
                              'derive-upper-slices': '3c84af10c504b0cf506362eabab410746ae5003ca43729bd3a0e54c34d80a84a'},
 'raw_exit_ledger_sha256': 'f7d283b9dcb68a838c68e3cb80c19b912c26b611b0fbcf7a6b6a919bfa3f5367',
 'scope': 'fresh-die0-upper-clean-reader-release-real-p2-mesh-modeled-rs',
 'strict_argv_sha256': '319b095d3bfe8bf9f9aa72a47de0fc31fbf9094f5c2ae5bca0a74b7280840a30',
 'strict_inputs_sha256': '4abae26e311352fa8726bd1d53e43a0d7ac647c6110bcb4cc28942519d641171',
 'strict_stdout_sha256': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
 'tracked_keys_sha256': '49372b302d629ba8f93fab587ad86806792359acdf281a7f191ca79d37582709',
 'tracked_sha256': {'VX_config.toml': 'a1c49de52a0373b5f74706528d46bea1181c54f7769dd03994e033c7ddd710bf',
                    'VX_types.toml': 'f8eb0b3343f66ebe0a3c9030c8c9150c13638e7c23744b00b2fcf8ce005d5f23',
                    'ci/gen_config.py': 'b710a1b80c89d327adf079e61aec9f5d4f950d89342b633b6b00871e50abe165',
                    'hw/dv/hbm_de/p102_rs_codeword_ref.hpp': 'f2bb9211af02e650515dfd3aba5ae386207161168029f253c98270d37e7fbe51',
                    'hw/dv/hbm_de/run_hbm3e_banked_guarded_rs_span_service.py': '7fba9731d3b351133c268258972c62a8f7ba99fe45d0121ce1370135a9bb3660',
                    'hw/dv/hbm_de/run_hbm3e_p2_response_owner.py': '51843e56694686e736ba24c9e8d2f161ff880d67664a9a23eda34ffee8903e34',
                    'hw/dv/noc_coherence/sim/derive_p130_upper_clean_release_cpp.py': '2bb35ce8b2a77c225f9533709f7fc08b613b64ea40997ce932fcf421379045e9',
                    'hw/dv/noc_coherence/sim/p2_golden_ref.cpp': '8f9681ca24c22953e34689c75e6271665cea4cf390e7653ad58fd5558d546852',
                    'hw/dv/noc_coherence/sim/p2_golden_ref.h': 'bdaad94d8386a7795659882f9b933439ac5a4e8bc598961027849bca5e28de22',
                    'hw/dv/noc_coherence/sim/run_dv.py': 'a17d250f43a7dc519ebcc04c1a09ba6b91aac147a3177215fb736f76ce0b74a3',
                    'hw/dv/noc_coherence/sim/run_p2_guarded_rs_single_die.py': '4ccee496f585ccf666706b1a4a536b23ec2e8a6a1ec27f445cd842a7841d5e96',
                    'hw/dv/noc_coherence/sim/run_p2_paired_sector_guarded_rs_storage.py': 'c31a4f28a048a930c11cf8fa1e5486b41ba59dffa19baaee7eee820f6744fa68',
                    'hw/dv/noc_coherence/sim/run_p2_typed_coherent_rs_slice.py': '32cad9b2ad03c362f3d1db81af54244addf8bf2987e7161baba9c09a0554bd9a',
                    'hw/dv/noc_coherence/sim/run_p2_upper_clean_guarded_rs_soc.py': '1484425318199cb270953ec5a178a91ca450bbb8a15fe4c7f40db2adb621d88c',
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
                    'hw/scripts/derive_l2_paired_sector_typed_slice.py': '492eaaed4d23c942e409c2b097f67dec0f6b77edd7852adb754bd2abbf75d64b',
                    'hw/scripts/derive_p129_upper_clean_backend.py': '007469889e8e2138db3cda6aa13abb6a27d90f13d57eb01f11484a2d1cbdaa9c',
                    'hw/scripts/derive_p129_upper_clean_board.py': 'bc7de790dd0c16e6376079928fce4c86c4618550f358d4838267beed81f9ac5a',
                    'hw/scripts/derive_p129_upper_clean_core_guard.py': 'b2c081d32d32bbc98c7c812619c8d826d66778639b197742b4c1968a32cee9ce',
                    'hw/scripts/derive_p129_upper_clean_slice.py': 'bc42627d8f52dbe7982911fcd2426127eaf0f89b21b7165c954d24a72d717818',
                    'hw/scripts/derive_p130_upper_clean_release_core_guard.py': 'a410717ad83f5a4227698c04c347c43f5bd014dc7861ae529954cd4e5d14364b',
                    'hw/scripts/derive_p130_upper_clean_release_mount.py': '5b146187f14db954cbf7b724a6f248176b05512bd663f90d98578ce312b90e95',
                    'hw/scripts/derive_p130_upper_clean_release_slice.py': '40ca1ceb9c7fdcf8f772dada8e7aa83c2f7ddba0738d41566ec186a96a8071ad'},
 'verfiles_sha256': '830af7c6fc005c553ea535b1b36a957eeb2c56480c6ac958ad781463e2f0b701'}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def owner():
    path = ROOT / P129
    raw = path.read_bytes()
    from hashlib import sha256
    require(path.resolve(strict=True) == path and sha256(raw).hexdigest() == P129_SHA256,
            "changed published P129 verification policy")
    module = ModuleType("_p130_private_p129")
    module.__file__ = str(path)
    exec(compile(raw, str(path), "exec", dont_inherit=True), vars(module))
    require(module.ROOT == ROOT and module.RUNNER == path and module.NATIVE_ROLE == P129,
            "changed P129 policy location")
    return module


def load_workflow():
    previous, native = owner(), owner()
    work = previous.load_workflow()
    previous_direct, old_roles, implicit = previous.seal(work)
    _, _, _, scope, span = work
    require((previous.FLOOR, previous.CAP, previous.ABORT, previous.START)
            == (FLOOR, CAP, ABORT, START) and previous.MODE_ARGS == MODE_ARGS
            and tuple(previous.PLAN[17:]) == ("lint", "translate", "strict-driver", "compile",
                "simulate-mounted", "simulate-upper-media-error", "simulate-wrong-first",
                "git-root-after", "git-head-after", "git-status-after", "git-index-after"),
            "published P129 bounded tool or native plan changed")
    plan = (*previous.PLAN[:17], *PLAN_SUFFIX, *previous.PLAN[17:])
    scope.PLAN = plan
    # Private instance only. Reuse exact command and native dependency
    # policies with the new module and generated driver's designated role.
    native.TOP, native.MODEL, native.DRIVER = TOP, MODEL, DRIVER
    require(old_roles[64:] == (previous.GUARD, previous.FSM, previous.SLICE, previous.BACKEND,
                               previous.MESH, previous.SOC, previous.BOARD) and len(implicit) == 17,
            "changed exact last seven explicit P129 positions")
    roles = (*old_roles[:64], *NEW_HDL)
    require(len(roles) == len(set(roles)) == 71 and len(plan) == 32, "changed unique P130 role/process plan")
    return previous, native, work, previous_direct, old_roles, roles, implicit, plan


def canonical_roles(previous, work, old_roles, implicit):
    p114, p118, origin, _, _ = work
    return previous.tracked_roles(p114, p118, origin, old_roles, implicit) | {P129, *OVERLAYS}


def shape(previous, mode, raw, direct=None):
    if mode != "mounted":
        require(mode in ("upper_media_error", "wrong_first"), "unexpected legacy release mode")
        result = previous.receipt_row(mode, raw, previous.DIRECT)
    else:
        fields = (*previous.MODE_FIELDS, *RELEASE_FIELDS)
        start = TERMINALS[mode].encode("ascii")
        require(raw.startswith(start) and raw.endswith(b"\n") and raw.count(b"\n") == 1,
                "missing unique mounted P130 receipt")
        words = raw[len(start):-1].decode("ascii").split(" ")
        require(all(re.fullmatch(r"[a-z0-9_]+=(?:0|[1-9][0-9]*)", word) for word in words),
                "malformed native release field")
        pairs = tuple(word.split("=", 1) for word in words)
        require(tuple(key for key, _ in pairs) == fields, "changed exact release receipt coverage/order")
        result = {key: int(value) for key, value in pairs}
        m = result
        require(m["checks"] > 0 and m["cycles"] > 0 and m["declarations"] == 1
                and m["core_accept"] == m["core_pay"] == m["legal"] + m["local_err"]
                and m["legal"] == m["guard_issue"] == m["mesh_req_in"] == m["mesh_req_out"]
                    == m["slice_accept"] == m["slice_response"] == m["core_eject"] == m["order_issue"]
                    == m["order_alloc"] == m["order_retire"] == m["sf_eval"]
                and m["storage_issue"] == m["storage_result"] == m["shared_commit"]
                and m["legal"] == m["storage_issue"] + m["release_acks"] + m["semantic_nack"]
                and m["p2_read"] == m["backing_read"] == m["foreground_read"] == m["typed_read"]
                    == m["phy_read"] == m["phy_pay"] == 2
                and m["bank_write"] == 2 and m["bank_read"] == 4
                and m["bank_ack"] == m["bank_write"] + m["bank_read"]
                and m["media_invalidate"] == m["phy_error"] == 0 and m["phy_read_lanes"] == 10
                and m["local_err"] == 9 and m["local_mesh"] == 4 and m["sf_hit"] == 6 and m["transient"] == 3
                and m["release_drop"] == m["release_last"] == 1
                and m["release_drop"] + m["release_last"] == m["release_acks"] == m["semantic_nack"] == 2,
                "mounted: real core/mesh/order/storage debts, two exact authority changes or failure checks diverge")
        require(m["peer_public_paid_older_phy_owed"] == 1
                and m["older_phy_hold"] >= 16 and m["old_public_hold_after_order_retire"] >= 8
                and m["warm_pending_denied"] >= 9 and m["closed_hold"] >= 8
                and m["exact_window_denials"] == 2 and m["high_exclusive_end"] == 1 << 32
                and 0 <= m["refresh_mask"] <= 15
                and m["release_hold_after_retire"] >= 8 and m["release_peer_denied"] >= 9
                and 0 <= m["actual_dir_way"] < 4
                and 0 < m["double_shared_at"] < m["first_release_commit_at"] < m["first_release_pay_at"]
                    < m["last_release_intake_at"] < m["last_release_commit_at"] < m["last_release_pay_at"]
                    < m["reacquire_commit_at"] < m["cycles"],
                "mounted: exact held-WB_ACK ordering, same-way last removal or SRAM reacquire absent")
    if direct is not None:
        want = direct["modes"][mode]
        require(want["counts"] == result and want["stdout_sha256"] == previous.digest(raw),
                f"{mode}: changed exact archived mounted receipt")
    return result


def mode_raw(previous, mode, counts):
    if mode != "mounted":
        return previous.mode_raw(mode, counts)
    return (TERMINALS[mode] + " ".join(f"{k}={counts[k]}" for k in (*previous.MODE_FIELDS, *RELEASE_FIELDS))
            + "\n").encode("ascii")


def seal(context):
    require(isinstance(DIRECT, dict), "actual archived P130 direct evidence is not sealed")
    previous, _, work, inherited, old_roles, roles, implicit, _ = context
    _, p118, _, _, span = work
    direct = DIRECT
    declarations = ("archive_count", "model_count", "compiler_object_count", "archive_logical_bytes", "native_checks")
    hashes = (
        "archive_sha256", "archive_member_ledger_sha256", "archive_manifest_sha256", "raw_exit_ledger_sha256",
        "strict_argv_sha256", "strict_inputs_sha256", "strict_stdout_sha256", "header_sha256", "verfiles_sha256",
        "binary_sha256", "ordered_hdl_sha256", "actual_opened_sha256", "compiler_graph_sha256",
        "model_inventory_sha256", "tracked_keys_sha256",
    )
    require(direct.get("scope") == SCOPE_NAME and direct.get("parent") == PARENT
            and direct.get("explicit_count") == len(roles) and direct.get("opened_count") ==
                len(roles) + len(implicit) + len(span.VERILATOR_OPENED)
            and direct.get("advisories") == list(p118.ADVISORIES)
            and all(type(direct.get(k)) is int and direct[k] > 0 for k in declarations)
            and all(SHA.fullmatch(direct.get(k, "")) for k in hashes)
            and all(OID.fullmatch(direct.get(k, "")) for k in ("canonical_source", "canonical_tree"))
            and direct["strict_stdout_sha256"] == previous.digest(b"")
            and direct["compiler_object_count"] == 5 and direct["archive_logical_bytes"] < CAP
            and direct.get("direct_build_kind") == "strict-corrected-cpp-relink-of-verified-asserted-r1-rtl"
            and all(SHA.fullmatch(direct.get(k, "")) for k in (
                "direct_compile_argv_sha256", "direct_link_argv_sha256", "direct_new_driver_d_sha256",
                "direct_new_driver_o_sha256", "prior_model_input_binding_sha256"))
            and isinstance(direct.get("compiled_model_origin"), dict)
            and direct["compiled_model_origin"].get("mounted_failure_exit") == 1
            and direct["compiled_model_origin"].get("mounted_failure_cycle") == 623
            and type(direct["compiled_model_origin"].get("archive_count")) is int
            and direct["model_count"] < direct["compiled_model_origin"]["archive_count"]
            and all(SHA.fullmatch(direct["compiled_model_origin"].get(k, "")) for k in (
                "archive_sha256", "archive_manifest_sha256", "archive_member_ledger_sha256",
                "binary_sha256", "mounted_failure_stdout_sha256", "held_failure_input_binding_sha256"))
            and direct["binary_sha256"] != direct["compiled_model_origin"]["binary_sha256"]
            and set(direct.get("overlay_blobs", {})) == set(OVERLAYS)
            and all(OID.fullmatch(x) for x in direct["overlay_blobs"].values())
            and set(direct.get("tracked_sha256", {})) == canonical_roles(previous, work, old_roles, implicit)
            and previous.canonical_keys(direct["tracked_sha256"]) == direct["tracked_keys_sha256"]
            and set(direct.get("generated_sha256", {})) ==
                {*inherited["generated_sha256"], *NEW_HDL, DRIVER}
            and all(SHA.fullmatch(x) for x in (*direct["tracked_sha256"].values(), *direct["generated_sha256"].values()))
            and set(direct.get("projection_stdout_sha256", {})) ==
                {*inherited["projection_stdout_sha256"], *PLAN_SUFFIX}
            and all(SHA.fullmatch(x) for x in direct["projection_stdout_sha256"].values())
            and set(direct.get("modes", {})) == set(MODE_ARGS),
            "unsealed or contradictory P130 mounted archive/source evidence")
    for mode, flags in MODE_ARGS.items():
        row = direct["modes"][mode]
        require(row["argv"] == list(flags) and row["exit_code"] == 0, f"{mode}: unsealed actual process")
        if mode != "mounted":
            require(row == inherited["modes"][mode], f"{mode}: actual old P129 byte receipt did not match")
        shape(previous, mode, mode_raw(previous, mode, row["counts"]), direct)
    require(direct["native_checks"] == sum(row["counts"]["checks"] for row in direct["modes"].values()),
            "mounted release and carried mode counts do not reconcile")
    return direct


def source_roles(context, direct, *, runner=True):
    previous, _, work, inherited, old_roles, _, implicit, _ = context
    scope = work[3]
    files, pins = previous.source_roles(work, inherited, old_roles, implicit)
    extras = {k: scope.regular(ROOT / k) for k in OVERLAYS}
    require(not files.keys() & extras.keys() and
            {k: scope.blob(path) for k, path in extras.items()} == direct["overlay_blobs"],
            "unexpected canonical checked-in P130 overlay")
    files.update(extras)
    pins.update(scope.stamp(extras))
    require(pins == direct["tracked_sha256"] and all(SAFE.fullmatch(str(p)) for p in files.values()),
            "committed P129/P130 source byte cohort changed")
    if runner:
        require(RUNNER == ROOT / NATIVE_ROLE, "expected tracked P130 runner role")
        files[NATIVE_ROLE] = scope.regular(RUNNER)
        pins[NATIVE_ROLE] = scope.sha(files[NATIVE_ROLE])
    return files, pins


def projections(context, gate, out, python, paths):
    previous, _, work, inherited, _, _, _, _ = context
    scope = work[3]
    base, frozen = previous.projections(work, gate, out, python, paths)
    require(scope.stamp(base) == inherited["generated_sha256"] and frozen == inherited["projection_stdout_sha256"],
            "fresh exact P129 generated ancestor or reversible receipt changed")
    (out / RELEASE).mkdir()
    argv = {
        "guard": (base[previous.GUARD], out / GUARD),
        "slice": ("--fsm", base[previous.FSM], "--slice", base[previous.SLICE], "--out-dir", (out / FSM).parent),
        "mount": ("--mesh", paths[previous.MESH], "--soc", paths[previous.SOC], "--slices", base[previous.BACKEND],
                  "--board", base[previous.BOARD], "--out-dir", (out / MESH).parent),
        "driver": (paths[previous.DRIVER], (out / DRIVER).parent),
    }
    receipts = dict(frozen)
    for key, role in PROJECTORS.items():
        step = "derive-release-" + key
        text = gate.step(step, (python, "-I", "-S", "-B", paths[role], *argv[key]), timeout=35)
        receipts[step] = previous.digest(text.encode())
    added = {k: scope.regular(out / k) for k in (*NEW_HDL, DRIVER)}
    require({f.relative_to(out).as_posix() for f in (out / RELEASE).rglob("*") if f.is_file()} == set(added),
            "unexpected new release derivation file or role alias")
    return {**base, **added}, receipts


def verify(args, out, report, context, direct, paths, pins):
    previous, native, work, _, _, roles, implicit, plan = context
    _, p118, origin, scope, span = work
    gate = scope.Run(out, span, None, report)
    (verilator, make, cxx, git, python), tools, tool_pins = origin.tool_roles(gate, scope, span, args)
    gate.env.update(PATH="/usr/bin:/bin", XLEN="64")
    head = scope.checkout(gate, git, paths, "before")
    require(gate.step("verilator-version", (verilator, "--version"), timeout=10) == span.VERILATOR_VERSION + "\n",
            "wrong actual frontend release")
    derived, receipts = projections(context, gate, out, python, paths)
    generated_pins = scope.stamp(derived)
    require(receipts == direct["projection_stdout_sha256"] and generated_pins == direct["generated_sha256"],
            "changed complete reversible P129/P130 source inputs")
    active = {**paths, **derived}
    active_pins = {**pins, **generated_pins}
    require(previous.ordered_sha(roles, active_pins) == direct["ordered_hdl_sha256"], "wrong actual union HDL order")
    lint, translate = native.commands(out, roles, active)
    advisories = {
        name: p118.frontend_step(gate, scope, span, name, (verilator, *argv), 100)
        for name, argv in (("lint", lint), ("translate", translate))
    }
    obj = out / "obj"
    header = scope.regular(obj / (MODEL + ".h"))
    verfiles = scope.regular(obj / (MODEL + "__verFiles.dat"))
    require(scope.sha(header) == direct["header_sha256"], "wrong actual generated release ABI")
    origin.TOP, origin.MODEL, origin.DRIVER = TOP, MODEL, DRIVER
    origin.HDL, origin.IMPLICIT = roles, implicit
    open_parser = lambda raw: origin.frontend_opens(scope, span, raw, translate, active, tools,
                                                    active_pins, direct["actual_opened_sha256"])
    raw = verfiles.read_text()
    opened = open_parser(raw)
    first = next(x for x in raw.splitlines(keepends=True) if x.startswith("S "))
    rejected_open = scope.rejected(open_parser, {
        "removed_assertion_flag": raw.replace(" --assert ", " ", 1),
        "duplicate_actual_open": raw + first, "removed_actual_open": raw.replace(first, "", 1),
    })
    require(len(opened) == direct["opened_count"], "wrong actual opened source cohort")
    incl = verilator.parent.parent / "share/verilator/include"
    strict = (cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-pedantic", "-fsyntax-only",
              "-I" + str(obj), "-I" + str(ROOT / DV), "-I" + str(ROOT / origin.HBM_DV),
              "-isystem", incl, "-isystem", incl / "vltstd", active[DRIVER], paths[GOLD])
    early = origin.retained_objects(scope, obj)
    early_pins = scope.stamp(early)
    require(gate.step("strict-driver", strict, timeout=45) == "", "strict fresh C++ did not exit quietly")
    argv = (make, "-j2", "-f", MODEL + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
            "CXX=" + str(cxx), "LINK=" + str(cxx), "OPT_FAST=-O0", "OPT_SLOW=-O0")
    build = gate.step("compile", argv, cwd=obj, timeout=300)
    graph, graph_sha, used, files = native.model_role_graph(origin, scope, obj, active, tools)
    compiles = native.validate_compile(origin, cxx, build, graph)
    require(scope.stamp(early) == early_pins and graph_sha == direct["compiler_graph_sha256"]
            and previous.canonical_keys(files) == direct["model_inventory_sha256"]
            and len(files) == direct["model_count"] and len(compiles) == direct["compiler_object_count"],
            "wrong actual compiler prerequisite/model/action closure")
    binary = scope.regular(obj / MODEL)
    with binary.open("rb") as reader:
        require(reader.read(4) == b"\x7fELF" and binary.stat().st_mode & 0o111, "wrong actual executable ELF")
    binary_sha = scope.sha(binary)
    watched = {**files, **used, **derived}
    watched_pins, opened_pins = scope.stamp(watched), scope.stamp(opened)
    for mode, flags in MODE_ARGS.items():
        require(scope.sha(binary) == binary_sha, "ELF changed before independent mode")
        label = "simulate-" + mode.replace("_", "-")
        stdout = gate.step(label, (binary, *flags), timeout=45).encode()
        counts = shape(previous, mode, stdout, direct)
        require(scope.sha(binary) == binary_sha, "ELF changed during independent mode")
        changed = stdout.replace(f" checks={counts['checks']}".encode(), f" checks={1+counts['checks']}".encode(), 1)
        controls = scope.rejected(lambda raw: shape(previous, mode, raw, direct), {
            "duplicate_PASS": stdout + stdout, "changed_check_count": changed,
        })
        report["modes"][mode] = {"argv": list(flags), "checks": counts["checks"], "counts": counts,
                                  "binary_sha256": binary_sha, "stdout_sha256": previous.digest(stdout),
                                  "rejected_output_controls": controls}
    total = sum(row["checks"] for row in report["modes"].values())
    require(tuple(report["modes"]) == tuple(MODE_ARGS) and total == direct["native_checks"]
            and scope.checkout(gate, git, paths, "after") == head and tuple(gate.steps) == plan,
            "missing fresh independent mode/process, or committed checkout changed")
    commands_role, receipts_role = "p130-commands.json", "p130-source-and-process.json"
    scope.write(out / commands_role, previous.canonical_json({
        "lint": list(map(str, (verilator, *lint))), "translate": list(map(str, (verilator, *translate))),
        "strict": list(map(str, strict)), "compile_cwd": str(obj), "compile": list(map(str, argv)),
        "simulate": {mode: [str(binary), *flags] for mode, flags in MODE_ARGS.items()},
    }))
    scope.write(out / receipts_role, previous.canonical_json({
        "checkout": head, "tracked_sha256": pins, "tool_sha256": tool_pins, "ordered_hdl": list(roles),
        "generated_sha256": generated_pins, "actual_opened_sha256": opened_pins,
        "compiler_prerequisites": graph, "steps": gate.steps,
    }))
    logs = {row["log"]: scope.regular(out / row["log"]) for row in gate.steps.values()}
    archive, members = origin.archive_outputs(scope, gate, out, {
        **files, **derived, **logs, commands_role: out / commands_role, receipts_role: out / receipts_role,
    })
    require(len(members) == direct["model_count"] + len(derived) + len(plan) + 2
            and scope.stamp(paths) == pins and span.fingerprints(tools) == tool_pins
            and scope.stamp(watched) == watched_pins and scope.stamp(opened) == opened_pins
            and all(scope.sha(out / row["log"]) == row["log_sha256"] for row in gate.steps.values()),
            "changed or incomplete actual named artifacts/source evidence")
    report.update(checkout=head, assertions_enabled=True, native_checks=total, binary_sha256=binary_sha,
                  header_sha256=scope.sha(header), verfiles_sha256=scope.sha(verfiles), ordered_hdl=list(roles),
                  tracked_sha256=pins, tool_sha256=tool_pins, frontend_diagnostics=advisories,
                  opened_sha256=opened_pins, rejected_open_controls=rejected_open, generated_sha256=generated_pins,
                  compiler_graph_sha256=graph_sha, compiler_prerequisites=graph, compiler_object_count=len(compiles),
                  native_link_count=1, exact_inherited_raw_modes=("upper_media_error", "wrong_first"),
                  native_archive=archive.name, native_archive_sha256=scope.sha(archive), archive_members=members)
    gate.sample()


def main():
    import json
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--verify-seal-only", action="store_true")
    p.add_argument("--out-dir", type=Path)
    p.add_argument("--verilator", default="verilator")
    p.add_argument("--make", default="make")
    args = p.parse_args()
    if args.verify_seal_only == (args.out_dir is not None):
        p.error("choose exactly one of --verify-seal-only and --out-dir")
    out = None
    report = {"schema_version": 1, "outcome": "fail", "scope": SCOPE, "steps": {}, "storage": {}, "modes": {},
              "bound_inherited_workflow_sha256": P129_SHA256}
    try:
        require(isinstance(DIRECT, dict), "actual archived P130 direct evidence is not sealed")
        context = load_workflow()
        previous, _, work, _, _, _, _, _ = context
        direct = seal(context)
        paths, pins = source_roles(context, direct)
        if args.verify_seal_only:
            print("P130 mounted archive, exact P129 carryover and committed sources verified")
            return 0
        target = args.out_dir.resolve()
        require(target == args.out_dir.absolute() and SAFE.fullmatch(str(target))
                and not target.is_relative_to(ROOT), "choose a canonical absolute out-of-tree directory")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "fresh named output directory required")
        out = target
        report["bound_direct"] = direct
        report["storage"].update(free_floor_bytes=FLOOR, required_initial_free_bytes=START,
                                 sampled_abort_bytes=ABORT, artifact_cap_bytes=CAP)
        verify(args, out, report, context, direct, paths, pins)
        report["outcome"] = "pass"
        receipt = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
        scope = work[3]
        ledger = {f.name: scope.sha(scope.regular(f)) for f in out.iterdir() if f.is_file()}
        ledger["summary.json"] = previous.digest(receipt)
        scope.write(out / "verification.sha256",
                    "".join(f"{sha}  {name}\n" for name, sha in sorted(ledger.items())).encode())
        scope.write(out / "summary.json", receipt)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError,
            subprocess.SubprocessError, tarfile.TarError) as error:
        report.update(outcome="fail", error=str(error))
        if out is not None:
            try:
                with (out / "summary.failed.json").open("x", encoding="utf-8") as receipt:
                    json.dump(report, receipt, sort_keys=True, indent=2)
                    receipt.write("\n")
            except OSError as write_error:
                print(f"P130 failure receipt: {write_error}", file=sys.stderr)
        print(f"P130 upper clean directory release: {error}", file=sys.stderr)
        return 1
    print("P130 upper clean directory release PASS: exact mounted and two P129 raw modes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
