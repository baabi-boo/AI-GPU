#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh asserted configured gate for the opt-in upper-clean P2 mesh only.

The profile is a two-physical-core, two-home, single-die model with paired
stock SRAM and modeled guarded RS media. It is not the stock default, a
writable two-sector coherence profile, or a physical-media qualification.
"""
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
from types import ModuleType


RUNNER = Path(__file__).resolve()
ROOT = RUNNER.parents[4]
DV = "hw/dv/noc_coherence/sim"
BRIDGE = "hw/rtl/ucie/bridge"
SCRIPTS = "hw/scripts"
NATIVE_ROLE = f"{DV}/run_p2_upper_clean_guarded_rs_soc.py"
TOP = "tb_p2_upper_clean_guarded_rs_soc_top"
MODEL = "V" + TOP
DRIVER = f"{DV}/{TOP}.cpp"
GOLD = f"{DV}/p2_golden_ref.cpp"
MESH = f"{BRIDGE}/VX_p2_upper_clean_mesh_channel.sv"
SOC = f"{BRIDGE}/VX_p2_upper_clean_guarded_rs_soc_top.sv"
OLD_GUARD = f"{BRIDGE}/VX_p2_single_sector_core_guard.sv"
PROJECTORS = {name: f"{SCRIPTS}/derive_p129_upper_clean_{name}.py"
              for name in ("core_guard", "slice", "backend", "board")}
OVERLAYS = (MESH, SOC, *PROJECTORS.values(), DRIVER)
PARENT = "322bb3dd08ae2daeb38de84735225abbc6df5bfc"
SCOPE_NAME = "fresh-die0-upper-clean-real-p2-mesh-modeled-rs"
SCOPE = ("Opt-in die-zero 2x1 mesh, upper-only clean GETS and local malformed-request rejection. "
         "Modeled guarded RS backing and real RTL SRAM/directory, not physical HBM, "
         "default P2, writable two-sector coherence, or an injected SRAM UE test.")
P114 = f"{DV}/run_p2_guarded_rs_single_die.py"
P118 = f"{DV}/run_p2_typed_coherent_rs_slice.py"
POLICIES = {
    P114: "4ccee496f585ccf666706b1a4a536b23ec2e8a6a1ec27f445cd842a7841d5e96",
    P118: "32cad9b2ad03c362f3d1db81af54244addf8bf2987e7161baba9c09a0554bd9a",
}
CONFIG_INPUT = ("ci/gen_config.py", "VX_config.toml", "VX_types.toml")
CFG = "configured/hw"
UPPER = "derived/upper"
GUARD = f"{UPPER}/VX_p2_upper_clean_core_guard.sv"
FSM = f"{UPPER}/slices/VX_l2_moesi_upper_clean_typed_fsm.sv"
SLICE = f"{UPPER}/slices/VX_l2_coh_upper_clean_typed_slice_top.sv"
BACKEND_ROLES = f"{UPPER}/storage"
LANE = f"{BACKEND_ROLES}/VX_l2_upper_clean_typed_storage_lane.sv"
TYPED_BACKEND = f"{BACKEND_ROLES}/VX_p2_upper_clean_rs_storage_backend.sv"
BACKEND = f"{BACKEND_ROLES}/VX_p2_upper_clean_rs_slices_top.sv"
BOARD = f"{UPPER}/{TOP}.sv"
UPPER_GENERATED = (LANE, TYPED_BACKEND, GUARD, FSM, SLICE, BACKEND, BOARD)
ADAPTERS = (f"{BRIDGE}/VX_ucie_d2d_interleave.sv", f"{BRIDGE}/VX_p2_noc_l2_ucie_adapter.sv")
EXTRA_IMPLICIT = (
    "hw/rtl/VX_define.vh",
    "hw/rtl/libs/VX_demux.sv",
    "hw/rtl/libs/VX_fifo_queue.sv",
    "hw/rtl/libs/VX_find_first.sv",
    "hw/rtl/libs/VX_onehot_encoder.sv",
    "hw/rtl/libs/VX_onehot_mux.sv",
    "hw/rtl/libs/VX_pending_size.sv",
    "hw/rtl/libs/VX_rr_arbiter.sv",
)
ASSERTIONS = ("-DSIMULATION", "-DASSERTIONS", "--assert")
MODE_ARGS = {
    "mounted": (),
    "upper_media_error": ("--upper-media-error",),
    "wrong_first": ("--wrong-first",),
}
MODE_FIELDS = tuple("""
checks cycles declarations core_accept core_pay legal local_err public_hold guard_issue mesh_req_in
mesh_req_out slice_accept slice_response core_eject order_issue order_alloc order_retire sf_eval sf_hit
transient shared_commit media_invalidate storage_issue storage_result p2_read backing_read foreground_read
typed_read phy_read phy_pay phy_error phy_read_lanes bank_write bank_read bank_ack refresh_mask closed_hold
older_phy_hold peer_public_paid_older_phy_owed old_public_hold_after_order_retire warm_pending_denied
exact_window_denials high_exclusive_end
""".split())
PLAN = (
    "git-root-before", "git-head-before", "git-status-before", "git-index-before", "verilator-version",
    "configure-config", "configure-types", "derive-span", "derive-addr26", "manifest-addr26",
    "derive-owner", "manifest-owner", "derive-paired-slice", "derive-upper-guard",
    "derive-upper-slices", "derive-upper-backend", "derive-upper-board",
    "lint", "translate", "strict-driver", "compile",
    *("simulate-" + mode.replace("_", "-") for mode in MODE_ARGS),
    "git-root-after", "git-head-after", "git-status-after", "git-index-after",
)
FLOOR = 10 << 30
CAP = 384 << 20
ABORT = FLOOR + (128 << 20)
START = ABORT + CAP
SHA = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")
SAFE = re.compile(r"/[A-Za-z0-9_./+\-]+")

# Written only from the archived, actual, clean active direct run. Keeping
# this unset makes both entry points fail before constructing an output.
DIRECT = {'actual_opened_sha256': '1a64a1e7761e80296c651bebfce173aaa07f60b67d1a705d698d79e7336d602a',
 'advisories': ['11fbe6e5b6a2ebcd1fe0dc3be7a1f3f097acb8c672d1247596d626e52dcc01c5',
                'c619e5a99cc6390b1c7628e79dcf8bb7e7221a75671338036440ed058b9ccb78',
                '2026bb11944d5ee2dfaf7ac0c2ead4c270f62aaaaafd7895cb07fe9b3bce89c4'],
 'archive_count': 113,
 'archive_manifest_sha256': '0dbf992aafc2fa89dc67d94a9eac00bc4afa76d0ba8923edc7e3abba7803d503',
 'archive_member_ledger_sha256': '09ba28f6fb1a95414941931daca6de8ca2b94e0bb249f7ff4dcc78fc536264c4',
 'archive_sha256': 'b22ca0d4531ea7473a3300f1a386b9ab2e978ede54bea862aae05bff602865dc',
 'binary_sha256': 'ab684a6d8bedf33ac03c31824851fd878857677787d8076285cb3e5574ffd8c8',
 'canonical_source': '4f90504d743124c6a5473c6a8f5e4c762479aa90',
 'canonical_tree': '4b8f10bb093311e2af77538ca438e315128e77a8',
 'compiler_graph_sha256': '735d324bc1dc6d6dbb27dbc30512cda0b6209b3fcde3efa514e73956496157c5',
 'compiler_object_count': 5,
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
                      'derived/upper/VX_p2_upper_clean_core_guard.sv': 'e863ab00d3572bddd1700880222f6eb9e10c47fae4b11061591d6ce7f275a18e',
                      'derived/upper/slices/VX_l2_coh_upper_clean_typed_slice_top.sv': '01e0c57ad4a18af1e3786ad61a61e11d8eefa0be8e9890eabc2922efcae71ed5',
                      'derived/upper/slices/VX_l2_moesi_upper_clean_typed_fsm.sv': '5472b69c2b790e0ec45e0d0aaf6e0256a600aa524463573f74d05de9e53e73de',
                      'derived/upper/storage/VX_l2_upper_clean_typed_storage_lane.sv': 'f12dd8a00781a52a016833ed229db8011f1f9daebca21a9a08b543e56bd215f0',
                      'derived/upper/storage/VX_p2_upper_clean_rs_slices_top.sv': '255d017706ebaad6088f7461f7c915521a09f003449715bf8b7f0c51585996b5',
                      'derived/upper/storage/VX_p2_upper_clean_rs_storage_backend.sv': '65983daeb11c93c51855b58d852ad543a1261744e1482eace5f774e35d02895d',
                      'derived/upper/tb_p2_upper_clean_guarded_rs_soc_top.sv': 'bc7f9f8edefff154664208c39e6c162f4df49505caa6f0269ff3ba217aa70134'},
 'header_sha256': '96adfcf369ea04f8cab5b23abd5a0a8c85fd222efdf5b9f7f26cf1a94d87b86c',
 'max_logical_artifact_bytes': 220524270,
 'min_available_bytes': 11077578752,
 'model_count': 98,
 'model_inventory_sha256': '031c65a327e5a65b44c3e40dfb1b8040609d8950c540bb07de148bf7ae226c40',
 'modes': {'mounted': {'argv': [],
                       'counts': {'backing_read': 2,
                                  'bank_ack': 4,
                                  'bank_read': 2,
                                  'bank_write': 2,
                                  'checks': 13375,
                                  'closed_hold': 8,
                                  'core_accept': 13,
                                  'core_eject': 4,
                                  'core_pay': 13,
                                  'cycles': 491,
                                  'declarations': 1,
                                  'exact_window_denials': 2,
                                  'foreground_read': 2,
                                  'guard_issue': 4,
                                  'high_exclusive_end': 4294967296,
                                  'legal': 4,
                                  'local_err': 9,
                                  'media_invalidate': 0,
                                  'mesh_req_in': 4,
                                  'mesh_req_out': 4,
                                  'old_public_hold_after_order_retire': 8,
                                  'older_phy_hold': 16,
                                  'order_alloc': 4,
                                  'order_issue': 4,
                                  'order_retire': 4,
                                  'p2_read': 2,
                                  'peer_public_paid_older_phy_owed': 1,
                                  'phy_error': 0,
                                  'phy_pay': 2,
                                  'phy_read': 2,
                                  'phy_read_lanes': 10,
                                  'public_hold': 53,
                                  'refresh_mask': 15,
                                  'sf_eval': 4,
                                  'sf_hit': 2,
                                  'shared_commit': 4,
                                  'slice_accept': 4,
                                  'slice_response': 4,
                                  'storage_issue': 4,
                                  'storage_result': 4,
                                  'transient': 2,
                                  'typed_read': 2,
                                  'warm_pending_denied': 9},
                       'exit_code': 0,
                       'stdout_sha256': '074c1d9fa5fdaef5ab6f348cef3718b4a3887ac30b8a83965d2c25519f7eff24'},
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
 'native_checks': 17237,
 'opened_count': 91,
 'ordered_hdl_sha256': '37f01cb41fb6b6bb88d13e16da57a242936f16b16ab94767e7d789832041102e',
 'overlay_blobs': {'hw/dv/noc_coherence/sim/tb_p2_upper_clean_guarded_rs_soc_top.cpp': '081ec3fc224421b1d6acb5dfe17275d60cfb9daf',
                   'hw/rtl/ucie/bridge/VX_p2_upper_clean_guarded_rs_soc_top.sv': '7380e35e2e8fce14cd8e61d7dd0dc7d6a3f87711',
                   'hw/rtl/ucie/bridge/VX_p2_upper_clean_mesh_channel.sv': '93b5a39a37e51d91657406a79c94990d17c51563',
                   'hw/scripts/derive_p129_upper_clean_backend.py': '533cc1fd9264b11169cbca6f8b3b5368cc78b894',
                   'hw/scripts/derive_p129_upper_clean_board.py': 'c3536f46a483e36a3fc7b1a8a91d05de8ee5f6ae',
                   'hw/scripts/derive_p129_upper_clean_core_guard.py': '591fec24840af3456f31410d58db0f25fea8f8c3',
                   'hw/scripts/derive_p129_upper_clean_slice.py': '5f5dba354eded29246091f336b20fbcec9cba3be'},
 'parent': '322bb3dd08ae2daeb38de84735225abbc6df5bfc',
 'projection_stdout_sha256': {'derive-upper-backend': '21b4c0346cdd8860a943da3f7342dc312b9e5b979bddc0b205289a742a302ad1',
                              'derive-upper-board': '0c4a2ccb8812d85f3e332906ca7537d0023a1f286a1d017c52642cc36ee9fa49',
                              'derive-upper-guard': '75ebe58d06235199fe087598c34a1b2866e418aa8e714390c88c47c0966768c2',
                              'derive-upper-slices': '3c84af10c504b0cf506362eabab410746ae5003ca43729bd3a0e54c34d80a84a'},
 'raw_exit_ledger_sha256': '40bf94074efffb23c6c8343f951714ffdca05861af9a8b9d20d6a270e4ba0af5',
 'scope': 'fresh-die0-upper-clean-real-p2-mesh-modeled-rs',
 'strict_argv_sha256': 'c57c5527b599f87b026c71c428911a2c4dfa292b8a390e8215acc24699b825f8',
 'strict_inputs_sha256': '80af5bdb12253f2a89fd15b67349d54d16779d90b9b75a3f4f47f280fffa7aee',
 'strict_stdout_sha256': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
 'tracked_keys_sha256': 'b511393c1c458ee12531c93bb8f8079176658a08fa9f59a3f3ff1b3fc9ff2375',
 'tracked_sha256': {'VX_config.toml': 'a1c49de52a0373b5f74706528d46bea1181c54f7769dd03994e033c7ddd710bf',
                    'VX_types.toml': 'f8eb0b3343f66ebe0a3c9030c8c9150c13638e7c23744b00b2fcf8ce005d5f23',
                    'ci/gen_config.py': 'b710a1b80c89d327adf079e61aec9f5d4f950d89342b633b6b00871e50abe165',
                    'hw/dv/hbm_de/p102_rs_codeword_ref.hpp': 'f2bb9211af02e650515dfd3aba5ae386207161168029f253c98270d37e7fbe51',
                    'hw/dv/hbm_de/run_hbm3e_banked_guarded_rs_span_service.py': '7fba9731d3b351133c268258972c62a8f7ba99fe45d0121ce1370135a9bb3660',
                    'hw/dv/hbm_de/run_hbm3e_p2_response_owner.py': '51843e56694686e736ba24c9e8d2f161ff880d67664a9a23eda34ffee8903e34',
                    'hw/dv/noc_coherence/sim/p2_golden_ref.cpp': '8f9681ca24c22953e34689c75e6271665cea4cf390e7653ad58fd5558d546852',
                    'hw/dv/noc_coherence/sim/p2_golden_ref.h': 'bdaad94d8386a7795659882f9b933439ac5a4e8bc598961027849bca5e28de22',
                    'hw/dv/noc_coherence/sim/run_dv.py': 'a17d250f43a7dc519ebcc04c1a09ba6b91aac147a3177215fb736f76ce0b74a3',
                    'hw/dv/noc_coherence/sim/run_p2_guarded_rs_single_die.py': '4ccee496f585ccf666706b1a4a536b23ec2e8a6a1ec27f445cd842a7841d5e96',
                    'hw/dv/noc_coherence/sim/run_p2_paired_sector_guarded_rs_storage.py': 'c31a4f28a048a930c11cf8fa1e5486b41ba59dffa19baaee7eee820f6744fa68',
                    'hw/dv/noc_coherence/sim/run_p2_typed_coherent_rs_slice.py': '32cad9b2ad03c362f3d1db81af54244addf8bf2987e7161baba9c09a0554bd9a',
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
                    'hw/scripts/derive_p129_upper_clean_slice.py': 'bc42627d8f52dbe7982911fcd2426127eaf0f89b21b7165c954d24a72d717818'},
 'verfiles_sha256': '272f17f90d0ef2e33a1dcfdaf004a84dc341e549ac2c0c7ebf6d6dbf174ada61'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical_json(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def canonical_keys(roles):
    return digest("".join(key + "\n" for key in sorted(roles)).encode("ascii"))


def ordered_sha(roles, pins):
    return digest("".join(f"{role}\t{pins[role]}\n" for role in roles).encode("ascii"))


def private_module(role):
    path = ROOT / role
    raw = path.read_bytes()
    require(path.resolve(strict=True) == path and digest(raw) == POLICIES[role],
            f"changed published workflow: {role}")
    module = ModuleType("_p129_private_" + path.stem)
    module.__file__ = str(path)
    exec(compile(raw, str(path), "exec", dont_inherit=True), vars(module))
    require(module.ROOT == ROOT and module.RUNNER == path, f"wrong frozen workflow root: {role}")
    return module


def load_workflow():
    p114, p118 = map(private_module, (P114, P118))
    origin, scope, span = p118.private_workflow()
    require(p114.FLOOR == span.FLOOR == FLOOR and p114.ABORT == span.ABORT == ABORT,
            "wrong published free-space envelope")
    scope.PLAN, span.CAP, span.START = PLAN, CAP, START
    return p114, p118, origin, scope, span


def role_order(p114, p118):
    excluded = {*p118.PAIR, p118.PRODUCT, p118.BOARD}
    replace = {p118.LANE: LANE, p118.BACKEND: TYPED_BACKEND}
    frozen = tuple(replace.get(role, role) for role in p118.HDL if role not in excluded)
    require((frozen[25], frozen[26]) == (LANE, TYPED_BACKEND), "inherited explicit storage lane/backend ordinals changed")
    routed = tuple(role for role in p114.legacy_roles()
                   if role not in frozen and (role.startswith("hw/rtl/noc/") or role in ADAPTERS))
    roles = (*frozen, *routed, GUARD, FSM, SLICE, BACKEND, MESH, SOC, BOARD)
    implicit = (*p118.IMPLICIT, *EXTRA_IMPLICIT, *(f"{CFG}/{name}" for name in p114.HEADERS))
    require(len(frozen) == len(routed) == 32 and len(set(roles)) == len(roles) == 71
            and len(set(implicit)) == len(implicit) == 17 and not set(roles) & set(implicit),
            "changed P118/P114 mounted source order")
    return roles, implicit


def tracked_roles(p114, p118, origin, roles, implicit):
    opened = {r for r in (*roles, *implicit) if r.startswith("hw/")}
    # Freeze build inputs actually used; unrelated historical fixture
    # products, boards and C++ never enter the configured build.
    prep = {
        P114, P118, p114.LEGACY, p118.ANCESTOR, origin.WORKFLOW, origin.TOOLS,
        origin.SPAN_PROJECT, origin.ADDR_PROJECT, origin.OWNER_PROJECT,
        origin.SPAN_SOURCE, origin.RS_PATROL, origin.RS_CODEWORD, origin.SCRUB_PATROL,
        origin.ORIG_ADDR26, origin.ORIG_OWNER, p118.PROJECTOR, p118.OLD_FSM, p118.OLD_SLICE,
        p118.PRODUCT, p118.BOARD, p118.LANE, p118.BACKEND, OLD_GUARD, GOLD, origin.GOLD_H, origin.RS_ORACLE, *CONFIG_INPUT,
    }
    return opened | prep | set(OVERLAYS)


def source_roles(workflow, direct, roles, implicit, *, runner=True):
    p114, p118, origin, scope, _ = workflow
    keys = tracked_roles(p114, p118, origin, roles, implicit)
    require(set(direct["tracked_sha256"]) == keys, "wrong complete tracked source roles")
    paths = {k: scope.regular(ROOT / k) for k in sorted(keys)}
    pins = scope.stamp(paths)
    ancestor = {**p114.PINNED_ANCESTRY, **origin.PINS, **p118.PINS, **POLICIES}
    require(all(ancestor[k] == pins[k] for k in keys & ancestor.keys())
            and pins == direct["tracked_sha256"]
            and all(SAFE.fullmatch(str(path)) for path in paths.values())
            and {k: scope.blob(paths[k]) for k in OVERLAYS} == direct["overlay_blobs"],
            "changed source closure or untracked canonical overlay")
    if runner:
        entries = {NATIVE_ROLE: scope.regular(RUNNER)}
        require(RUNNER == ROOT / NATIVE_ROLE, "runner is not at its tracked role")
        paths.update(entries)
        pins.update(scope.stamp(entries))
    return paths, pins


def receipt_row(mode, raw, direct=None):
    prefix = ("PASS p2_upper_clean_guarded_rs_soc_" + mode + " ").encode("ascii")
    require(raw.startswith(prefix) and raw.endswith(b"\n") and raw.count(b"\n") == 1,
            f"{mode}: malformed or duplicate single mounted receipt")
    fields = raw[len(prefix):-1].decode("ascii").split(" ")
    require(all(re.fullmatch(r"[a-z0-9_]+=(?:0|[1-9][0-9]*)", x) for x in fields),
            f"{mode}: bad mounted receipt field")
    entries = tuple(x.split("=", 1) for x in fields)
    require(tuple(x[0] for x in entries) == MODE_FIELDS, f"{mode}: changed measured field order/coverage")
    m = {k: int(v) for k, v in entries}
    require(m["checks"] > 0 and m["cycles"] > 0 and m["declarations"] == 1
            and m["core_accept"] == m["core_pay"] == m["legal"] + m["local_err"]
            and m["legal"] == m["guard_issue"] == m["mesh_req_in"] == m["mesh_req_out"] == m["slice_accept"]
                == m["slice_response"] == m["core_eject"] == m["order_issue"] == m["order_alloc"]
                == m["order_retire"] == m["sf_eval"] == m["storage_issue"] == m["storage_result"]
            and m["p2_read"] == m["backing_read"] == m["foreground_read"] == m["typed_read"]
                == m["phy_read"] == m["phy_pay"] == m["transient"]
            and m["bank_ack"] == m["bank_write"] + m["bank_read"] and 0 <= m["refresh_mask"] <= 15,
            f"{mode}: actual core, mesh, directory, backing or SRAM debts do not reconcile")
    if mode == "mounted":
        require(m["legal"] == m["shared_commit"] == 4 and m["local_err"] == 9
                and m["phy_read"] == m["bank_write"] == m["bank_read"] == m["sf_hit"] == 2
                and m["phy_error"] == m["media_invalidate"] == 0 and m["phy_read_lanes"] == 10
                and m["peer_public_paid_older_phy_owed"] == 1
                and m["older_phy_hold"] >= 16 and m["old_public_hold_after_order_retire"] >= 8
                and m["warm_pending_denied"] >= 9 and m["closed_hold"] >= 8
                and m["exact_window_denials"] == 2 and m["high_exclusive_end"] == 1 << 32,
                "mounted: crossed homes, independently paid peer, actual cold/warm upper rows or bounds absent")
    elif mode == "upper_media_error":
        require(m["legal"] == m["phy_read"] == m["phy_error"] == m["media_invalidate"] == 1
                and m["phy_read_lanes"] == 2 and not any(m[k] for k in (
                    "local_err", "shared_commit", "sf_hit", "bank_write", "bank_read",
                    "peer_public_paid_older_phy_owed", "high_exclusive_end")),
                "upper_media_error: no exact failed READ/typed NACK, or failure escaped into cache state")
    elif mode == "wrong_first":
        require(m["legal"] == m["phy_read"] == m["bank_ack"] == m["phy_error"] == m["media_invalidate"]
                == m["shared_commit"] == m["sf_hit"] == m["phy_read_lanes"] == m["high_exclusive_end"] == 0
                and m["local_err"] == 1 and m["closed_hold"] >= 8 and m["refresh_mask"] == 15,
                "wrong_first: closed media accepted demand, lost local ERR or lost independent actual refresh")
    else:
        raise ValueError(f"unexpected mode {mode}")
    if direct is not None:
        want = direct["modes"][mode]
        require(want["counts"] == m and want["stdout_sha256"] == digest(raw),
                f"{mode}: changed exact independent direct receipt")
    return m


def mode_raw(mode, row):
    return ("PASS p2_upper_clean_guarded_rs_soc_" + mode + " " +
            " ".join(f"{k}={row[k]}" for k in MODE_FIELDS) + "\n").encode("ascii")


def seal(workflow):
    require(isinstance(DIRECT, dict), "actual archived P129 direct evidence is not sealed")
    p114, p118, origin, _, span = workflow
    roles, implicit = role_order(p114, p118)
    direct = DIRECT
    numeric = (
        "archive_count", "model_count", "compiler_object_count",
        "min_available_bytes", "max_logical_artifact_bytes", "native_checks",
    )
    hashes = (
        "archive_sha256", "archive_member_ledger_sha256", "archive_manifest_sha256",
        "raw_exit_ledger_sha256", "strict_argv_sha256", "strict_inputs_sha256", "strict_stdout_sha256",
        "header_sha256", "verfiles_sha256", "binary_sha256", "ordered_hdl_sha256",
        "actual_opened_sha256", "compiler_graph_sha256", "model_inventory_sha256", "tracked_keys_sha256",
    )
    require(direct.get("scope") == SCOPE_NAME and direct.get("parent") == PARENT
            and direct.get("explicit_count") == len(roles) and direct.get("opened_count") ==
                len(roles) + len(implicit) + len(span.VERILATOR_OPENED)
            and direct.get("advisories") == list(p118.ADVISORIES)
            and all(type(direct.get(k)) is int and direct[k] > 0 for k in numeric)
            and all(SHA.fullmatch(direct.get(k, "")) for k in hashes)
            and all(OID.fullmatch(direct.get(k, "")) for k in ("canonical_source", "canonical_tree"))
            and direct["strict_stdout_sha256"] == digest(b"")
            and direct["model_count"] < direct["archive_count"]
            and direct["compiler_object_count"] == 5
            and direct["min_available_bytes"] >= ABORT and direct["max_logical_artifact_bytes"] < CAP
            and set(direct.get("overlay_blobs", {})) == set(OVERLAYS)
            and all(OID.fullmatch(x) for x in direct["overlay_blobs"].values())
            and set(direct.get("tracked_sha256", {})) == tracked_roles(p114, p118, origin, roles, implicit)
            and canonical_keys(direct["tracked_sha256"]) == direct["tracked_keys_sha256"]
            and set(direct.get("generated_sha256", {})) ==
                {*origin.GENERATED, *p118.PAIR, *UPPER_GENERATED, *(f"{CFG}/{name}" for name in p114.HEADERS)}
            and all(SHA.fullmatch(x) for x in (*direct["tracked_sha256"].values(), *direct["generated_sha256"].values()))
            and set(direct.get("projection_stdout_sha256", {})) ==
                {"derive-upper-guard", "derive-upper-slices", "derive-upper-backend", "derive-upper-board"}
            and all(SHA.fullmatch(x) for x in direct["projection_stdout_sha256"].values())
            and set(direct.get("modes", {})) == set(MODE_ARGS),
            "unsealed, incomplete, or contradictory actual P129 measurement")
    for mode, args in MODE_ARGS.items():
        row = direct["modes"][mode]
        require(row["exit_code"] == 0 and row["argv"] == list(args), f"{mode}: bad actual direct exit or argv")
        receipt_row(mode, mode_raw(mode, row["counts"]), direct)
    require(sum(direct["modes"][mode]["counts"]["checks"] for mode in MODE_ARGS) == direct["native_checks"],
            "wrong sum of independent actual direct modes")
    return direct, roles, implicit


def projections(workflow, gate, out, python, paths):
    p114, p118, origin, scope, _ = workflow
    config = out / CFG
    config.mkdir(parents=True)
    for name, options in (("config", ()), ("types", ("--resolved",))):
        symbol = "VX_" + name
        raw = gate.step("configure-" + name, (python, "-B", paths[CONFIG_INPUT[0]], "--config",
                        paths[symbol + ".toml"], "--xlen", "64", "--format", "verilog",
                        *options, "--output", config / (symbol + ".vh")), timeout=30)
        require(not raw, "configured source generation was not quiet")
    headers = {name: scope.regular(config / name) for name in p114.HEADERS}
    require(scope.stamp(headers) == p114.HEADERS, "changed actual configured RV64 type/configuration bytes")
    base = p118.projections(origin, scope, gate, out, python, paths)
    (out / UPPER).mkdir()
    lower_fsm = next(k for k in p118.PAIR if k.endswith("typed_fsm.sv"))
    lower_slice = next(k for k in p118.PAIR if k.endswith("typed_slice_top.sv"))
    operations = (
        ("derive-upper-guard", "core_guard", paths[OLD_GUARD], out / GUARD),
        ("derive-upper-slices", "slice", "--fsm", base[lower_fsm],
         "--slice", base[lower_slice], "--out-dir", (out / FSM).parent),
        ("derive-upper-backend", "backend", "--slices", paths[p118.PRODUCT], "--lane", paths[p118.LANE],
         "--backend", paths[p118.BACKEND], "--out-dir", out / BACKEND_ROLES),
        ("derive-upper-board", "board", paths[p118.BOARD], out / BOARD),
    )
    receipts = {}
    for step, key, *args in operations:
        raw = gate.step(step, (python, "-I", "-S", "-B", paths[PROJECTORS[key]], *args), timeout=35)
        receipts[step] = digest(raw.encode())
    result = {**base, **{f"{CFG}/{k}": v for k, v in headers.items()},
              **{role: scope.regular(out / role) for role in UPPER_GENERATED}}
    actual_files = {f.relative_to(out).as_posix()
                    for d in ("derived", "configured") for f in (out / d).rglob("*")
                    if f.is_file()}
    require(actual_files == set(result), "unexpected local derived output roles")
    return result, receipts


def commands(out, roles, files):
    rtl = ROOT / "hw/rtl"
    common = ("--language", "1800-2012", *ASSERTIONS, "-Wall", "-Wno-fatal",
              "--top-module", TOP, "-I" + str(out / CFG), "-I" + str(rtl),
              "-I" + str(rtl / "libs"), "-I" + str(rtl / "coherence/dir"),
              "-y", rtl / "libs", "-y", rtl / "coherence/dir")
    hdl = tuple(files[k] for k in roles)
    flags = "-std=c++17 -I" + str(ROOT / DV) + " -I" + str(ROOT / "hw/dv/hbm_de") + " -g0"
    return (("--lint-only", *common, "--Mdir", out / "lint.obj", *hdl),
            ("--cc", "--exe", "--output-split", "20000", *common, "--Mdir", out / "obj",
             "-CFLAGS", flags, *hdl, files[DRIVER], files[GOLD]))


def model_role_graph(origin, scope, obj, paths, tools):
    graph, graph_sha, used = origin.compiler_graph(scope, obj, paths, tools)
    files = origin.retained_objects(scope, obj)
    model = {k for k in files if k.endswith((".cpp", ".h")) and k not in {f"obj/{MODEL}__ALL.cpp", f"obj/{MODEL}__pch.h"}}
    unity = graph[MODEL + "__ALL"]
    require({k for k in unity if k.startswith("obj/")} == model | {f"obj/{MODEL}__ALL.cpp", f"obj/{MODEL}__pch.h"},
            "a split generated C++ input was not consumed by the one measured unity object")
    require(not any(Path(k).suffix in (".gch", ".pch") for k in files),
            "unexpected compiled binary PCH payload")
    return graph, graph_sha, used, files


def validate_compile(origin, cxx, log, graph):
    compiled = origin.compile_actions(log, cxx, graph)
    for line in log.splitlines():
        if line.startswith(str(cxx) + " "):
            args = shlex.split(line)
            if "-c" in args and args[args.index("-o") + 1] in {TOP + ".o", "p2_golden_ref.o", MODEL + "__ALL.o"}:
                require([x for x in args if re.fullmatch(r"-O(?:[0-3sfgz]|fast)", x)] == ["-O0"],
                        "the DUT unity or standalone driver/oracle did not use measured -O0")
    return compiled


def verify(args, out, report, workflow, direct, roles, implicit, paths, pins):
    _, p118, origin, scope, span = workflow
    gate = scope.Run(out, span, None, report)
    (verilator, make, cxx, git, python), tools, tool_pins = origin.tool_roles(gate, scope, span, args)
    gate.env.update(PATH="/usr/bin:/bin", XLEN="64")
    head = scope.checkout(gate, git, paths, "before")
    require(gate.step("verilator-version", (verilator, "--version"), timeout=10) == span.VERILATOR_VERSION + "\n",
            "wrong actual frontend release")
    derived, receipts = projections(workflow, gate, out, python, paths)
    require(receipts == direct["projection_stdout_sha256"]
            and scope.stamp(derived) == direct["generated_sha256"],
            "changed complete generated HDL, configured headers or inverse receipts")
    active = {**paths, **derived}
    active_pins = {**pins, **scope.stamp(derived)}
    require(ordered_sha(roles, active_pins) == direct["ordered_hdl_sha256"], "different real union HDL order or bytes")
    lint, translate = commands(out, roles, active)
    advisory = {
        name: p118.frontend_step(gate, scope, span, name, (verilator, *argv), 100)
        for name, argv in (("lint", lint), ("translate", translate))
    }
    obj = out / "obj"
    header = scope.regular(obj / (MODEL + ".h"))
    verfiles = scope.regular(obj / (MODEL + "__verFiles.dat"))
    require(scope.sha(header) == direct["header_sha256"], "actual RTL projection changed the measured ABI")
    origin.TOP, origin.MODEL, origin.DRIVER = TOP, MODEL, DRIVER
    origin.HDL, origin.IMPLICIT = roles, implicit
    open_parser = lambda raw: origin.frontend_opens(scope, span, raw, translate, active, tools,
                                                   active_pins, direct["actual_opened_sha256"])
    frontend = verfiles.read_text()
    actual = open_parser(frontend)
    first = next(x for x in frontend.splitlines(keepends=True) if x.startswith("S "))
    open_controls = scope.rejected(open_parser, {
        "removed_assertion_flag": frontend.replace(" --assert ", " ", 1),
        "duplicate_actual_open": frontend + first,
        "removed_actual_open": frontend.replace(first, "", 1),
    })
    require(len(actual) == direct["opened_count"], "incomplete actual source-open inventory")
    incl = verilator.parent.parent / "share/verilator/include"
    strict = (cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-pedantic", "-fsyntax-only",
              "-I" + str(obj), "-I" + str(ROOT / DV), "-I" + str(ROOT / origin.HBM_DV),
              "-isystem", incl, "-isystem", incl / "vltstd", paths[DRIVER], paths[GOLD])
    early = origin.retained_objects(scope, obj)
    early_pins = scope.stamp(early)
    require(gate.step("strict-driver", strict, timeout=45) == "", "strict driver/oracle check was not silent")
    argv = (make, "-j2", "-f", MODEL + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
            "CXX=" + str(cxx), "LINK=" + str(cxx), "OPT_FAST=-O0", "OPT_SLOW=-O0")
    build = gate.step("compile", argv, cwd=obj, timeout=300)
    graph, graph_sha, used, files = model_role_graph(origin, scope, obj, paths, tools)
    compiles = validate_compile(origin, cxx, build, graph)
    require(scope.stamp(early) == early_pins and graph_sha == direct["compiler_graph_sha256"]
            and canonical_keys(files) == direct["model_inventory_sha256"]
            and len(files) == direct["model_count"] and len(compiles) == direct["compiler_object_count"],
            "actual model, compiler action or dependency provenance differs")
    binary = scope.regular(obj / MODEL)
    with binary.open("rb") as stream:
        require(stream.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "actual model is not an ELF")
    binary_sha = scope.sha(binary)
    watched = {**files, **used, **derived}
    watched_pins, opened_pins = scope.stamp(watched), scope.stamp(actual)
    for mode, flags in MODE_ARGS.items():
        require(scope.sha(binary) == binary_sha, "binary changed before owned mode")
        label = "simulate-" + mode.replace("_", "-")
        raw = gate.step(label, (binary, *flags), timeout=45).encode()
        counts = receipt_row(mode, raw, direct)
        require(scope.sha(binary) == binary_sha, "binary changed during owned mode")
        rejected = scope.rejected(lambda x: receipt_row(mode, x, direct), {
            "duplicate_PASS": raw + raw,
            "changed_measured_checks": raw.replace(f" checks={counts['checks']}".encode(),
                                                   f" checks={1 + counts['checks']}".encode(), 1),
        })
        report["modes"][mode] = {"argv": list(flags), "counts": counts, "checks": counts["checks"],
                                  "binary_sha256": binary_sha, "stdout_sha256": digest(raw),
                                  "rejected_output_controls": rejected}
    checks = sum(item["checks"] for item in report["modes"].values())
    require(tuple(report["modes"]) == tuple(MODE_ARGS) and checks == direct["native_checks"]
            and scope.checkout(gate, git, paths, "after") == head and tuple(gate.steps) == PLAN,
            "unsettled checkout or missing fresh named mode/process")
    commands_role = "p129-commands.json"
    receipts_role = "p129-source-and-process.json"
    scope.write(out / commands_role, canonical_json({
        "lint": list(map(str, (verilator, *lint))), "translate": list(map(str, (verilator, *translate))),
        "strict": list(map(str, strict)), "compile_cwd": str(obj), "compile": list(map(str, argv)),
        "simulate": {mode: [str(binary), *flags] for mode, flags in MODE_ARGS.items()},
    }))
    scope.write(out / receipts_role, canonical_json({
        "checkout": head, "tracked_sha256": pins, "tool_sha256": tool_pins, "ordered_hdl": list(roles),
        "actual_opened_sha256": opened_pins, "compiler_prerequisites": graph, "steps": gate.steps,
    }))
    logs = {x["log"]: scope.regular(out / x["log"]) for x in gate.steps.values()}
    archive, archived = origin.archive_outputs(scope, gate, out, {
        **files, **derived, **logs, commands_role: out / commands_role, receipts_role: out / receipts_role,
    })
    require(len(archived) == direct["model_count"] + len(derived) + len(PLAN) + 2,
            "incomplete restorable named archive")
    require(scope.stamp(paths) == pins and span.fingerprints(tools) == tool_pins
            and scope.stamp(watched) == watched_pins and scope.stamp(actual) == opened_pins
            and all(scope.sha(out / row["log"]) == row["log_sha256"] for row in gate.steps.values()),
            "an actual named source, tool, model, or raw process changed after execution")
    report.update(checkout=head, native_checks=checks, assertions_enabled=True, binary_sha256=binary_sha,
                  ordered_hdl=list(roles), tracked_sha256=pins, tool_sha256=tool_pins,
                  header_sha256=scope.sha(header), verfiles_sha256=scope.sha(verfiles),
                  frontend_diagnostics=advisory, opened_sha256=opened_pins,
                  rejected_open_controls=open_controls, compiler_graph_sha256=graph_sha,
                  compiler_prerequisites=graph, compiler_object_count=len(compiles), native_link_count=1,
                  generated_sha256=scope.stamp(derived), native_archive=archive.name,
                  native_archive_sha256=scope.sha(archive), archive_members=archived)
    gate.sample()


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
    report = {"schema_version": 1, "outcome": "fail", "scope": SCOPE, "steps": {}, "storage": {},
              "modes": {}}
    try:
        require(isinstance(DIRECT, dict), "actual archived P129 direct evidence is not sealed")
        workflow = load_workflow()
        direct, roles, implicit = seal(workflow)
        paths, pins = source_roles(workflow, direct, roles, implicit)
        if args.verify_seal_only:
            print("P129 direct/archive/committed byte inputs match the configured source seal")
            return 0
        target = args.out_dir.resolve()
        require(target == args.out_dir.absolute() and SAFE.fullmatch(str(target))
                and not target.is_relative_to(ROOT) and target != ROOT and ROOT not in target.parents,
                "choose a canonical absolute out-of-tree directory")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "fresh named output directory required")
        out = target
        report["bound_direct"] = direct
        report["storage"].update(free_floor_bytes=FLOOR, required_initial_free_bytes=START,
                                 sampled_abort_bytes=ABORT, artifact_cap_bytes=CAP)
        verify(args, out, report, workflow, direct, roles, implicit, paths, pins)
        report["outcome"] = "pass"
        receipt = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
        scope = workflow[3]
        ledger = {file.name: scope.sha(scope.regular(file)) for file in out.iterdir() if file.is_file()}
        ledger["summary.json"] = digest(receipt)
        scope.write(out / "verification.sha256",
                    "".join(f"{sha}  {name}\n" for name, sha in sorted(ledger.items())).encode())
        scope.write(out / "summary.json", receipt)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError, subprocess.SubprocessError,
            tarfile.TarError) as error:
        report.update(outcome="fail", error=str(error))
        if out is not None:
            try:
                with (out / "summary.failed.json").open("x", encoding="utf-8") as stream:
                    json.dump(report, stream, sort_keys=True, indent=2)
                    stream.write("\n")
            except OSError as write_error:
                print(f"P129 failure receipt: {write_error}", file=sys.stderr)
        print(f"P129 upper-clean guarded RS SoC: {error}", file=sys.stderr)
        return 1
    print("P129 upper-clean guarded RS SoC PASS: all three exact fresh configured modeled modes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
