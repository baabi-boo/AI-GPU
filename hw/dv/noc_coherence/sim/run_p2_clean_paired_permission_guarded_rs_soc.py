#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh named gate for the opt-in, real P133 paired clean permission mount."""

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
NATIVE_ROLE = f"{DV}/run_p2_clean_paired_permission_guarded_rs_soc.py"
P131 = f"{DV}/run_p2_disjoint_clean_guarded_rs_soc.py"
P131_SHA = "ca902d3f07f07b81af8ab401b73666943cb53b3ecd39c8c0078fadff1510988a"
PARENT = "c69c4e5cb17ee80dbbe6c1754fe4bb4a3d051e06"
ROW = "hw/rtl/coherence/dir/VX_l2_clean_paired_dir_row_pkg.sv"
DIR = "hw/rtl/coherence/dir/VX_l2_clean_paired_permission_dir.sv"
COORD = "hw/rtl/coherence/l2_slc/VX_l2_clean_paired_permission_coordinator.sv"
SLICE = "hw/rtl/coherence/dir/VX_l2_clean_paired_permission_slice.sv"
PROJECTORS = {
    "guard": f"{SCRIPT}/derive_p133_clean_paired_sector_core_guard.py",
    "storage-lane": f"{SCRIPT}/derive_p133_clean_paired_storage_lane.py",
    "mesh-backing": f"{SCRIPT}/derive_p133_paired_mesh_backing.py",
    "mount": f"{SCRIPT}/derive_p133_real_permission_mount.py",
    "board": f"{DV}/derive_p133_clean_paired_permission_board.py",
    "driver": f"{DV}/derive_p133_paired_permission_mounted_cpp.py",
}
OVERLAYS = (COORD, SLICE, *PROJECTORS.values())
EXISTING = (ROW, DIR)
SEPARATE_DV = (
    f"{DV}/tb_p2_clean_paired_sector_core_guard.cpp",
    f"{DV}/tb_l2_clean_paired_permission_coordinator.cpp",
    f"{DV}/derive_p133_coordinator_controls.py",
)
TOP = "tb_p2_clean_paired_permission_guarded_rs_soc_top"
MODEL = "V" + TOP
GOLD = f"{DV}/p2_golden_ref.cpp"
DERIVED = "derived/paired-permission"
GUARD = f"{DERIVED}/guard/VX_p2_clean_paired_sector_core_guard.sv"
LANE = f"{DERIVED}/lane/VX_l2_clean_paired_typed_storage_lane.sv"
STORAGE = f"{DERIVED}/mesh-backing/VX_p2_clean_paired_rs_storage_backend.sv"
MESH = f"{DERIVED}/mesh-backing/VX_p2_clean_paired_sector_mesh_channel.sv"
VECTORS = f"{DERIVED}/mount/VX_p2_clean_paired_permission_rs_slices_top.sv"
SOC = f"{DERIVED}/mount/VX_p2_clean_paired_permission_guarded_rs_soc_top.sv"
BOARD = f"{DERIVED}/board/{TOP}.sv"
DRIVER = f"{DERIVED}/dv/{TOP}.cpp"
NEW_SOURCES = (GUARD, LANE, STORAGE, MESH, VECTORS, SOC, BOARD, DRIVER)
OMIT_HDL = (
    "hw/rtl/coherence/dir/VX_l2_dir_sram.sv",
    "hw/rtl/coherence/dir/VX_l2_snoop_filter.sv",
    "hw/rtl/coherence/dir/VX_l2_sharer_tracker.sv",
    "hw/rtl/coherence/dir/VX_l2_dir_perf_mon.sv",
)
OMIT_IMPLICIT = (
    "hw/rtl/coherence/dir/VX_l2_ack_collector.sv",
    "hw/rtl/coherence/dir/VX_l2_race_resolver.sv",
    "hw/rtl/coherence/dir/VX_l2_snp_gen.sv",
)
MODE_ARGS = {"mounted": ()}
PROFILES = {"mounted": ("mounted",)}
PARAMETERS = {"mounted": ()}
TERMINAL = b"PASS p2_clean_paired_permission_guarded_rs_soc_mounted "
MODE_FIELDS = tuple("""
checks cycles declarations init_low_physical_rows init_high_physical_rows
core_take core_pay guard mesh_in mesh_out slice_take slice_pay order_alloc order_retire
ejection same_node_mesh shared release_ack nonreader_nack
storage_take storage_pay p2_read backing_read foreground_read typed_read phy_read phy_pay
phy_read_lanes autonomous_refresh_lanes bank_installs warm_bank_reads
dir_take dir_pay dir_lookup dir_lookup_way_reads dir_write dir_verify_reads dir_verified
dir_already dir_not_reader same_line_dir_way peer_dir_way lower_bank_row upper_bank_row
low_permission paired_permission upper_permission last_permission
early_phy_hold peer_public_paid_lower_owed upper_block_after_eject upper_total_core_block
peer_public_pay_at lower_phy_pay_at lower_local_retire_at lower_eject_at lower_public_pay_at
upper_accepted_at lower_verified_at upper_verified_at last_verified_at last_public_pay_at
""".split())
STEPS = ("mounted-lint", "mounted-translate", "mounted-strict-driver", "mounted-compile",
         "mounted-simulate-mounted")
DERIVES = tuple("derive-paired-permission-" + key for key in PROJECTORS)
SCOPE = "fresh-real-die0-p2-paired-clean-permission-sram-with-modeled-rs"
ASSUMPTIONS = ("One optional die-zero two-home real P2 mesh, disjoint home windows permitting both "
               "64-byte halves per whole-line key. Exact storage READ_HIT/READ_FILLED and independent "
               "verified P132 directory authority precede clean DATA_S; PUTS is metadata-only. "
               "No default, dirty or snoop support, hardware claim, or separate leaf/control credit.")
FLOOR, CAP = 10 << 30, 384 << 20
ABORT, START = FLOOR + (128 << 20), FLOOR + (512 << 20)
SAFE = re.compile(r"/[A-Za-z0-9_./+\-]+")
DIGEST = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")

# Replaced only by independently read actual archive/source evidence. Both
# entry points fail before creating an output or starting a subprocess here.
DIRECT = {'advisories': ['11fbe6e5b6a2ebcd1fe0dc3be7a1f3f097acb8c672d1247596d626e52dcc01c5',
                'c619e5a99cc6390b1c7628e79dcf8bb7e7221a75671338036440ed058b9ccb78',
                '2026bb11944d5ee2dfaf7ac0c2ead4c270f62aaaaafd7895cb07fe9b3bce89c4'],
 'canonical_source': '4f3cc6d7c6dbeb6c7e48575c0b4162380c20c70b',
 'canonical_tree': '51157c6726ea50ac6fe33e50ebf84dcb9c771484',
 'explicit_count': 70,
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
                      'derived/paired-permission/board/tb_p2_clean_paired_permission_guarded_rs_soc_top.sv': '1c57c05069537512b77b6aacca651fe189c2412b2a88759efef45b124c2a0a4f',
                      'derived/paired-permission/dv/tb_p2_clean_paired_permission_guarded_rs_soc_top.cpp': 'dff85df6ab6bc5dcc3e4403866cf30a56a56f6a4e4ff8915cfbde0e622679aae',
                      'derived/paired-permission/guard/VX_p2_clean_paired_sector_core_guard.sv': 'c65043486d9b763eccbaf49608fd6efa3642875858ce747852c70b6fb15ddef9',
                      'derived/paired-permission/lane/VX_l2_clean_paired_typed_storage_lane.sv': '1e92594b2523f88bec7b413623195f9624c8bfbbea0dc0c8b890cd4c45c439c8',
                      'derived/paired-permission/mesh-backing/VX_p2_clean_paired_rs_storage_backend.sv': '2d1e27e03ed0e786a7ea6a53a7acb92a5497c11534582381e121307de7451938',
                      'derived/paired-permission/mesh-backing/VX_p2_clean_paired_sector_mesh_channel.sv': '10b89122ee93dc7d724e4e76b01602617910d3d09ca2d0a5fb7cbb94bb081e8d',
                      'derived/paired-permission/mount/VX_p2_clean_paired_permission_guarded_rs_soc_top.sv': 'c949a5980b298ac138edcdbcd5e8e9ea33058364cb041bb7aeb6f76b8fd6e9e5',
                      'derived/paired-permission/mount/VX_p2_clean_paired_permission_rs_slices_top.sv': '2b9f897b4c5c4abc9738a80d5a36c2faab87283655c425726123c0d3db9322d0',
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
 'native_checks': 55958,
 'ordered_hdl_sha256': 'c756c4ed395132ae15e8617deb9985c13687845af02ce31f60440afbd2e644b1',
 'overlay_blobs': {'hw/dv/noc_coherence/sim/derive_p133_clean_paired_permission_board.py': '3b666d951cbce29a7f5bd889849f1e067af2683b',
                   'hw/dv/noc_coherence/sim/derive_p133_paired_permission_mounted_cpp.py': '99d70fb698e565b61672080adef0e63cb4104d6f',
                   'hw/rtl/coherence/dir/VX_l2_clean_paired_permission_slice.sv': '6c637f5bc828e9f860259caf6f235a15d72b0d4a',
                   'hw/rtl/coherence/l2_slc/VX_l2_clean_paired_permission_coordinator.sv': '1cd930c5f6c760601d72f154ad95f01acbb64e04',
                   'hw/scripts/derive_p133_clean_paired_sector_core_guard.py': '312ada80daa461d5ab714dfdfc060fa8c1ea71ae',
                   'hw/scripts/derive_p133_clean_paired_storage_lane.py': 'a6744a910b30067dee227bf57f6be11baf373a84',
                   'hw/scripts/derive_p133_paired_mesh_backing.py': 'a0208ef21e95d38c94e305de6763c3260e0ec388',
                   'hw/scripts/derive_p133_real_permission_mount.py': '5cfd3e6c721ee97bac1a40b3276242ce95ee46b8'},
 'parent': 'c69c4e5cb17ee80dbbe6c1754fe4bb4a3d051e06',
 'profiles': {'mounted': {'actual_opened_sha256': '1610221bd0ac09b194bdd9859fcf675506317e48ce3a069ec637e5fa68c7f9ec',
                          'archive_count': 18,
                          'archive_manifest_sha256': '15812497055a3a3ace8a38c8242434e001ae71c0a79f0108058b37b807ebaab2',
                          'archive_member_ledger_sha256': '5b3a47953eb8d0255010c944b663f77b7c4159571f7c77df7d13a6463f250414',
                          'archive_sha256': 'da071aa61e1fd97e33cf63dbe54f905bd30f57d96e43bfd942e913c06afd4a68',
                          'binary_sha256': '0bec17d0b5f689225def7c7368030257387c70c62aa32c3bbda101d626fecdf0',
                          'direct_build_kind': 'asserted-rtl-static-libraries-plus-fresh-strict-driver-link',
                          'header_sha256': '141b27d40760cd089e5043fa5583d5beaacccf881bc72f724aea7d9243fca7c0',
                          'max_logical_artifact_bytes': 260706741,
                          'min_available_bytes': 11063074816,
                          'model_origins': {'compiled_libraries': {'archive_count': 118,
                                                                   'manifest_sha256': '2569962b1d16ec4084c9967d40bd645c3b72ecdc606077b3ebd79e0f9e9d1c1f',
                                                                   'members_sha256': '172c62f050639de6798f2d5a3efdfea863773fed5c68010c37166a3114c4884e',
                                                                   'sha256': 'ff00ba1c0e67ceba9695e382084a1af57f20f101fe22780044e13ec5422e7841',
                                                                   'verified_member_ledger_sha256': 'e84266efd1173bf9277c4274378c48a8a1843509543eea105317ca12e8a8379e'},
                                            'translated_rtl': {'archive_count': 103,
                                                               'manifest_sha256': 'a60b847ffe2e107d7e8b0f63ab0d6ea7516c9ac3976e96a4f806c8b402d8ff66',
                                                               'members_sha256': 'cf5c250760bb5d6542330a24cd195ddd03fd85823d127b6f891019cccee7dab2',
                                                               'sha256': '702ffc7d5eadd06224448e47424d8e7ce69b022934572232fa829defd7411a51',
                                                               'verified_member_ledger_sha256': '8a6bfc0df1e131b58550dce541523c033f49fd32368cf45ff8b0812362bede34'}},
                          'modes': {'mounted': {'argv': [],
                                                'counts': {'autonomous_refresh_lanes': 15,
                                                           'backing_read': 3,
                                                           'bank_installs': 3,
                                                           'checks': 55958,
                                                           'core_pay': 7,
                                                           'core_take': 7,
                                                           'cycles': 610,
                                                           'declarations': 1,
                                                           'dir_already': 1,
                                                           'dir_lookup': 7,
                                                           'dir_lookup_way_reads': 28,
                                                           'dir_not_reader': 1,
                                                           'dir_pay': 7,
                                                           'dir_take': 7,
                                                           'dir_verified': 5,
                                                           'dir_verify_reads': 5,
                                                           'dir_write': 5,
                                                           'early_phy_hold': 16,
                                                           'ejection': 7,
                                                           'foreground_read': 3,
                                                           'guard': 7,
                                                           'init_high_physical_rows': 32,
                                                           'init_low_physical_rows': 32,
                                                           'last_permission': 0,
                                                           'last_public_pay_at': 601,
                                                           'last_verified_at': 581,
                                                           'low_permission': 32850,
                                                           'lower_bank_row': 4,
                                                           'lower_eject_at': 279,
                                                           'lower_local_retire_at': 266,
                                                           'lower_phy_pay_at': 201,
                                                           'lower_public_pay_at': 289,
                                                           'lower_verified_at': 263,
                                                           'mesh_in': 7,
                                                           'mesh_out': 7,
                                                           'nonreader_nack': 1,
                                                           'order_alloc': 7,
                                                           'order_retire': 7,
                                                           'p2_read': 3,
                                                           'paired_permission': 32886,
                                                           'peer_dir_way': 0,
                                                           'peer_public_paid_lower_owed': 1,
                                                           'peer_public_pay_at': 192,
                                                           'phy_pay': 3,
                                                           'phy_read': 3,
                                                           'phy_read_lanes': 11,
                                                           'release_ack': 2,
                                                           'same_line_dir_way': 0,
                                                           'same_node_mesh': 3,
                                                           'shared': 4,
                                                           'slice_pay': 7,
                                                           'slice_take': 7,
                                                           'storage_pay': 4,
                                                           'storage_take': 4,
                                                           'typed_read': 3,
                                                           'upper_accepted_at': 290,
                                                           'upper_bank_row': 5,
                                                           'upper_block_after_eject': 8,
                                                           'upper_permission': 32868,
                                                           'upper_total_core_block': 97,
                                                           'upper_verified_at': 389,
                                                           'warm_bank_reads': 1},
                                                'exit_code': 0,
                                                'fields': ['checks',
                                                           'cycles',
                                                           'declarations',
                                                           'init_low_physical_rows',
                                                           'init_high_physical_rows',
                                                           'core_take',
                                                           'core_pay',
                                                           'guard',
                                                           'mesh_in',
                                                           'mesh_out',
                                                           'slice_take',
                                                           'slice_pay',
                                                           'order_alloc',
                                                           'order_retire',
                                                           'ejection',
                                                           'same_node_mesh',
                                                           'shared',
                                                           'release_ack',
                                                           'nonreader_nack',
                                                           'storage_take',
                                                           'storage_pay',
                                                           'p2_read',
                                                           'backing_read',
                                                           'foreground_read',
                                                           'typed_read',
                                                           'phy_read',
                                                           'phy_pay',
                                                           'phy_read_lanes',
                                                           'autonomous_refresh_lanes',
                                                           'bank_installs',
                                                           'warm_bank_reads',
                                                           'dir_take',
                                                           'dir_pay',
                                                           'dir_lookup',
                                                           'dir_lookup_way_reads',
                                                           'dir_write',
                                                           'dir_verify_reads',
                                                           'dir_verified',
                                                           'dir_already',
                                                           'dir_not_reader',
                                                           'same_line_dir_way',
                                                           'peer_dir_way',
                                                           'lower_bank_row',
                                                           'upper_bank_row',
                                                           'low_permission',
                                                           'paired_permission',
                                                           'upper_permission',
                                                           'last_permission',
                                                           'early_phy_hold',
                                                           'peer_public_paid_lower_owed',
                                                           'upper_block_after_eject',
                                                           'upper_total_core_block',
                                                           'peer_public_pay_at',
                                                           'lower_phy_pay_at',
                                                           'lower_local_retire_at',
                                                           'lower_eject_at',
                                                           'lower_public_pay_at',
                                                           'upper_accepted_at',
                                                           'lower_verified_at',
                                                           'upper_verified_at',
                                                           'last_verified_at',
                                                           'last_public_pay_at'],
                                                'stdout_sha256': 'd595d7c7e57a3c20e2977a86357d449d698834b9b72c02376bb92338950a7354'}},
                          'opened_count': 87,
                          'parameters': [],
                          'raw_exit_ledger_sha256': 'ef8d31a52ba9247dcc28f9858790b8c04497741757dc904549ecbecf977268c5',
                          'rtl_unity_graph_sha256': '64ff810cfe075d199029fc2783e6a0dbc6351231412e6a0c993f8e98f9f4722b',
                          'start_available_bytes': 11324153856,
                          'strict_argv_sha256': '96aa27d5a078eba07fd976b3a6fb7ee378d2daa1a7039eaf7a4dfdc7958e16f6',
                          'strict_inputs_sha256': '020092c6383b626012db895e78649f7b5d62297dddb7377b6bda9e3ca7252a11',
                          'strict_stdout_sha256': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
                          'verfiles_sha256': 'e9119e0264f3bd07df934a0f8597dfeb585deb071b55ee23b8b0cf0416adbef8'}},
 'projection_stdout_sha256': {'derive-disjoint-board': '9f77551ddaf6fe81cd95edefbdd77a248f1ffcb71a4d7b01ea4ff2b1e2f3fa17',
                              'derive-disjoint-driver': '1d4074f35354ffd1e1082dfc54a3b54c16f5d75647a6fa32ecb7dda15758f58f',
                              'derive-disjoint-guard': '2c5879d92c6c7801083d98bacc2358fffa9213a2a5ba84b47260067ffc0d4463',
                              'derive-disjoint-mount': '1ad4d106db0efaffb6e0500c5b8f8d19d47765924a2b19de8a59b94290187f96',
                              'derive-disjoint-slice': 'f8d23756530089d07c75e23da91deb20eb5e6b5f2f0f3bc9a193934a5a1a30cd',
                              'derive-disjoint-storage': '516a36e74c54da60ed54547dfd0f2c5119cdb70b53dd6d75919b595e2dec8dc6',
                              'derive-paired-permission-board': '38791e96d502e97db9e073c410897b5a15e0941088a2a308560d2dba09a20118',
                              'derive-paired-permission-driver': '82b4d593def4af3da66369c5c191e4dcbcbd0db13764b27808e243868eed69b9',
                              'derive-paired-permission-guard': 'e6eb2f26994d452973396fde93ed5a523583e1fee2f302744bb4ffdb3abeb07c',
                              'derive-paired-permission-mesh-backing': '26b4ef8ad4b30a8c8bf74d93dda6b10ef0a3b207bf63621f65aedcd849307760',
                              'derive-paired-permission-mount': '9a92ce515de860c5df33043b4d135d46f5e37b055d402ea59aac77dd910cd036',
                              'derive-paired-permission-storage-lane': '2f5bc804f6534a4697ac7e3948c071869d22a966f4c581f977e5e32974b12219',
                              'derive-release-driver': '2c12cea26bfe9423189f81f0ad16fbdac33b7685b29afbf2a5d7b032c06b0533',
                              'derive-release-guard': '4e238c3ef6dff963f1653199649ca8ea6e2d18f263dc5ba9c42a2cc05adc039b',
                              'derive-release-mount': 'fe6926dceb2badbf55d98191b89fe53ec4b5c00198b199432550f65aa16a7002',
                              'derive-release-slice': '1b656b68ac11c6ed6f2a26690fc7872a6339a75563b15c6f2e2fbda62a35dbff',
                              'derive-upper-backend': '21b4c0346cdd8860a943da3f7342dc312b9e5b979bddc0b205289a742a302ad1',
                              'derive-upper-board': '0c4a2ccb8812d85f3e332906ca7537d0023a1f286a1d017c52642cc36ee9fa49',
                              'derive-upper-guard': '75ebe58d06235199fe087598c34a1b2866e418aa8e714390c88c47c0966768c2',
                              'derive-upper-slices': '3c84af10c504b0cf506362eabab410746ae5003ca43729bd3a0e54c34d80a84a'},
 'scope': 'fresh-real-die0-p2-paired-clean-permission-sram-with-modeled-rs',
 'separate_dv_blobs': {'hw/dv/noc_coherence/sim/derive_p133_coordinator_controls.py': '77406db041afdb109617132090ba348cd37b99f5',
                       'hw/dv/noc_coherence/sim/tb_l2_clean_paired_permission_coordinator.cpp': '546024ae053c27305c93b31404e9697bd1382110',
                       'hw/dv/noc_coherence/sim/tb_p2_clean_paired_sector_core_guard.cpp': 'ec40e30121783023892ddc760922184d8cbdc6d2'},
 'tracked_keys_sha256': 'dd167d24a816df841e10fce6140a7e36474da5c747d015cde7582b5af010d85a',
 'tracked_sha256': {'VX_config.toml': 'a1c49de52a0373b5f74706528d46bea1181c54f7769dd03994e033c7ddd710bf',
                    'VX_types.toml': 'f8eb0b3343f66ebe0a3c9030c8c9150c13638e7c23744b00b2fcf8ce005d5f23',
                    'ci/gen_config.py': 'b710a1b80c89d327adf079e61aec9f5d4f950d89342b633b6b00871e50abe165',
                    'hw/dv/hbm_de/p102_rs_codeword_ref.hpp': 'f2bb9211af02e650515dfd3aba5ae386207161168029f253c98270d37e7fbe51',
                    'hw/dv/hbm_de/run_hbm3e_banked_guarded_rs_span_service.py': '7fba9731d3b351133c268258972c62a8f7ba99fe45d0121ce1370135a9bb3660',
                    'hw/dv/hbm_de/run_hbm3e_p2_response_owner.py': '51843e56694686e736ba24c9e8d2f161ff880d67664a9a23eda34ffee8903e34',
                    'hw/dv/noc_coherence/sim/derive_p130_upper_clean_release_cpp.py': '2bb35ce8b2a77c225f9533709f7fc08b613b64ea40997ce932fcf421379045e9',
                    'hw/dv/noc_coherence/sim/derive_p131_disjoint_clean_board.py': '393ac69fad083525f5ee14b0f84e87d19d8c6c5a7037b99ad31fcb954cc24c02',
                    'hw/dv/noc_coherence/sim/derive_p131_disjoint_clean_cpp.py': '9a3be0288ab6dc427cdd373c80c4f17b02f14a51f3551b23915a8ae68d556432',
                    'hw/dv/noc_coherence/sim/derive_p133_clean_paired_permission_board.py': 'aad9f2f69775ee93c7542af053387f69e030771b4b32106ba334f8e391db1b91',
                    'hw/dv/noc_coherence/sim/derive_p133_paired_permission_mounted_cpp.py': 'e1b652b772b34f55d00e54204227ed2536d81a6591d4a4e2440ce593b9f6ac2f',
                    'hw/dv/noc_coherence/sim/p2_golden_ref.cpp': '8f9681ca24c22953e34689c75e6271665cea4cf390e7653ad58fd5558d546852',
                    'hw/dv/noc_coherence/sim/p2_golden_ref.h': 'bdaad94d8386a7795659882f9b933439ac5a4e8bc598961027849bca5e28de22',
                    'hw/dv/noc_coherence/sim/run_dv.py': 'a17d250f43a7dc519ebcc04c1a09ba6b91aac147a3177215fb736f76ce0b74a3',
                    'hw/dv/noc_coherence/sim/run_p2_disjoint_clean_guarded_rs_soc.py': 'ca902d3f07f07b81af8ab401b73666943cb53b3ecd39c8c0078fadff1510988a',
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
                    'hw/rtl/coherence/dir/VX_l2_clean_paired_dir_row_pkg.sv': 'aa9c909816d0d53c51bba6b8edc66a9d58eb0706d1633e1657b0979382898b85',
                    'hw/rtl/coherence/dir/VX_l2_clean_paired_permission_dir.sv': 'ed8925e28096293c2c1d9c1e0b746594c2f57d76a61e1c01b5e4445fefc01152',
                    'hw/rtl/coherence/dir/VX_l2_clean_paired_permission_slice.sv': 'a94899981c90088bc883c2c4302eb3cdbf4745e87d4c68e1e892e739d3feb2ef',
                    'hw/rtl/coherence/dir/VX_l2_coh_order_q.sv': '33563717710ede34e3e1fed043246d91e97e812c86ce2601dbb1f1324cb0d3b8',
                    'hw/rtl/coherence/dir/VX_l2_coh_slice_top.sv': '99b2f44281de486903c0e8a2fa83d89e2ab5b47d686a7f4d53a1a90115370892',
                    'hw/rtl/coherence/dir/VX_l2_dir_perf_mon.sv': '2c8ce1859f1916d3390b1baf83f3edb9f29ca67a8d8a5da04f70be1639243021',
                    'hw/rtl/coherence/dir/VX_l2_dir_sram.sv': '279a61e10f1c888074c6ac5f1c27aa047d1a098c1723de4e4674dc2ac7aad742',
                    'hw/rtl/coherence/dir/VX_l2_moesi_fsm.sv': 'ac64cce1eca02fa5d4d05a111b14654185fde8facd24f5b330a7e0c229a2925d',
                    'hw/rtl/coherence/dir/VX_l2_race_resolver.sv': '2ee9ea2b508f5de7e22e25acd7a9680d3b50a61549058448cbd532175667369c',
                    'hw/rtl/coherence/dir/VX_l2_sharer_tracker.sv': '94c8587f1ef6297e98c1af873d626c5ba8cf92711bec610d8bb51dcc11e43ec1',
                    'hw/rtl/coherence/dir/VX_l2_snoop_filter.sv': 'ec4b21635770eb8cf507a6b7759d1454639e5f7c005b8588ecb28e2d67681a5b',
                    'hw/rtl/coherence/dir/VX_l2_snp_gen.sv': '429ffdf524e9c94a099ae84cdeefa4a7276b2f4df6628c6ace05401a863d3f66',
                    'hw/rtl/coherence/l2_slc/VX_l2_clean_paired_permission_coordinator.sv': 'cff137756d3e50e95e63afc29f7db613b70bc1356e6a2a957e474a231c4711b3',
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
                    'hw/scripts/derive_p131_disjoint_clean_storage.py': '75eae6e424aa5ded03afdeaa676c181157c838a048c9fcc061d49128beb3e842',
                    'hw/scripts/derive_p133_clean_paired_sector_core_guard.py': '008265af9585151428a06d7080a5abae0dcffaad5440f6d50be9a4bdaf8210f8',
                    'hw/scripts/derive_p133_clean_paired_storage_lane.py': '41ac1d94caa16d57e799f9685b9480e0cd9bbf0b3b8fdea1707bf4b33cfd8ed9',
                    'hw/scripts/derive_p133_paired_mesh_backing.py': 'd3da93ac4abd5c0e7e8e0865e00d536dbb462de34a6202742bf537ccb8ac38a3',
                    'hw/scripts/derive_p133_real_permission_mount.py': '16faada265a0f4afd26ab811179e129bd9832da97e5ecb79f013d4cfd5e8a634'}}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(raw):
    return sha256(raw).hexdigest()


def read_p131():
    path = ROOT / P131
    raw = path.read_bytes()
    require(path.resolve(strict=True) == path and digest(raw) == P131_SHA,
            "changed published P131 configured workflow")
    previous = ModuleType("_p133_pinned_p131")
    previous.__file__ = str(path)
    exec(compile(raw, str(path), "exec", dont_inherit=True), vars(previous))
    require(previous.ROOT == ROOT and previous.RUNNER == path and previous.NATIVE_ROLE == P131,
            "different published P131 rooted workflow")
    return previous


def load_context():
    previous = read_p131()
    frozen = previous.load_context()
    old = previous.seal(frozen)
    _, _, _, p129, native, origin, scope, span, p118, old_roles, old_implicit, prefix, prior_plan = frozen
    before = {previous.POLICY: (ROW,), previous.SLICE: (DIR, COORD)}
    swap = {
        previous.GUARD: GUARD, previous.LANE: LANE, previous.STORAGE: STORAGE,
        previous.SLICE: SLICE, previous.BACKEND: VECTORS, previous.MESH: MESH,
        previous.SOC: SOC, previous.BOARD: BOARD,
    }
    omit = {*OMIT_HDL, previous.FSM}
    require(len(old_roles) == 72 and len(old_implicit) == 17 and len(prefix) == 27
            and len(prior_plan) == 43 and set(swap) | set(before) | omit <= set(old_roles)
            and set(OMIT_IMPLICIT) <= set(old_implicit) and not set(swap) & omit
            and (span.FLOOR, span.CAP, span.ABORT, span.START) == (FLOOR, CAP, ABORT, START),
            "inherited P131 actual source/process policy changed")
    roles = tuple(new for key in old_roles if key not in omit
                  for new in (*before.get(key, ()), swap.get(key, key)))
    implicit = tuple(key for key in old_implicit if key not in OMIT_IMPLICIT)
    require(len(roles) == len(set(roles)) == 70 and len(implicit) == 14
            and not set(roles) & set(implicit) and len(span.VERILATOR_OPENED) == 3,
            "wrong exact P133 explicit/implicit HDL plan")
    prefix = (*prefix, *DERIVES)
    plan = (*prefix, *STEPS, *prior_plan[-4:])
    require(len(plan) == len(set(plan)) == 42, "wrong exact P133 named process sequence")
    scope.PLAN = plan
    native.TOP, native.MODEL, native.DRIVER = TOP, MODEL, DRIVER
    origin.TOP, origin.MODEL, origin.DRIVER = TOP, MODEL, DRIVER
    origin.HDL, origin.IMPLICIT = roles, implicit
    return previous, frozen, old, p129, native, origin, scope, span, p118, roles, implicit, prefix, plan


def tracked_keys(context):
    previous, frozen = context[:2]
    return previous.tracked_keys(frozen) | {P131, *EXISTING, *OVERLAYS}


def source_roles(context, direct, *, runner=True):
    previous, frozen, old, _, _, _, scope, _, _, _, _, _, _ = context
    files, pins = previous.source_roles(frozen, old)
    additions = {role: scope.regular(ROOT / role) for role in (*EXISTING, *OVERLAYS)}
    require(not additions.keys() & files.keys()
            and {key: scope.blob(additions[key]) for key in OVERLAYS} == direct["overlay_blobs"],
            "wrong exact live P132/P133 source roles")
    files.update(additions)
    pins.update(scope.stamp(additions))
    require(pins == direct["tracked_sha256"] and all(SAFE.fullmatch(str(path)) for path in files.values()),
            "unbound P133 tracked source bytes")
    if runner:
        require(RUNNER == ROOT / NATIVE_ROLE, "expected tracked P133 configured entry point")
        files[NATIVE_ROLE] = scope.regular(RUNNER)
        pins[NATIVE_ROLE] = scope.sha(RUNNER)
    return files, pins


def project(context, gate, out, python, paths):
    previous, frozen_context, old, _, _, _, scope, _, _, _, _, _, _ = context
    frozen, receipts = previous.project(frozen_context, gate, out, python, paths)
    require(scope.stamp(frozen) == old["generated_sha256"] and receipts == old["projection_stdout_sha256"],
            "fresh P131/P130/P129 regeneration or inverse receipt changed")
    (out / DERIVED).mkdir()
    argv = {
        "guard": ("--source", frozen[previous.GUARD], "--out-dir", (out / GUARD).parent),
        "storage-lane": ("--source", frozen[previous.LANE], "--out-dir", (out / LANE).parent),
        "mesh-backing": ("--mesh", frozen[previous.MESH], "--backend", frozen[previous.STORAGE],
                         "--out-dir", (out / MESH).parent),
        "mount": ("--top", frozen[previous.SOC], "--slices", frozen[previous.BACKEND], "--leaf", paths[SLICE],
                  "--out-dir", (out / SOC).parent),
        "board": ("--source", frozen[previous.BOARD], "--slice", paths[SLICE], "--out-dir", (out / BOARD).parent),
        "driver": (frozen[previous.DRIVER], (out / DRIVER).parent),
    }
    combined = dict(receipts)
    for key, step in zip(PROJECTORS, DERIVES):
        result = gate.step(step, (python, "-I", "-S", "-B", paths[PROJECTORS[key]], *argv[key]), timeout=35)
        combined[step] = digest(result.encode("utf-8"))
    new = {key: scope.regular(out / key) for key in NEW_SOURCES}
    require({p.relative_to(out).as_posix() for p in (out / DERIVED).rglob("*") if p.is_file()} == set(new),
            "unexpected generated P133 mount path")
    return {**frozen, **new}, combined


def shape(mode, raw, bound=None):
    require(mode == "mounted" and isinstance(raw, bytes) and raw.startswith(TERMINAL)
            and raw.endswith(b"\n") and raw.count(b"\n") == 1, "wrong exact P133 mounted terminal")
    words = raw[len(TERMINAL):-1].decode("ascii").split(" ")
    pairs = [re.fullmatch(r"([a-z][a-z0-9_]+)=(0|[1-9][0-9]*)", word) for word in words]
    require(all(pairs) and tuple(row[1] for row in pairs) == MODE_FIELDS, "wrong mounted counter schema")
    c = {row[1]: int(row[2]) for row in pairs}
    require(c["checks"] > 0 and c["cycles"] > 0 and c["declarations"] == 1
            and c["init_low_physical_rows"] == c["init_high_physical_rows"] == 4 * 8
            and 0 < c["same_node_mesh"] < c["core_take"]
            and c["core_take"] == c["core_pay"] == c["guard"] == c["mesh_in"] == c["mesh_out"]
                == c["slice_take"] == c["slice_pay"] == c["order_alloc"] == c["order_retire"] == c["ejection"]
                == c["dir_take"] == c["dir_pay"] == c["dir_lookup"]
            and c["dir_lookup_way_reads"] == 4 * c["dir_lookup"]
            and c["shared"] + c["release_ack"] + c["nonreader_nack"] == c["core_pay"]
            and c["dir_write"] == c["dir_verify_reads"] == c["dir_verified"]
            and c["dir_verified"] + c["dir_already"] + c["dir_not_reader"] == c["dir_pay"]
            and c["dir_already"] > 0 and c["nonreader_nack"] == c["dir_not_reader"] > 0
            and c["shared"] == c["storage_take"] == c["storage_pay"] == c["bank_installs"] + c["warm_bank_reads"]
            and c["bank_installs"] == c["p2_read"] == c["backing_read"] == c["foreground_read"]
                == c["typed_read"] == c["phy_read"] == c["phy_pay"] > 0
            and c["warm_bank_reads"] > 0 and 0 < c["phy_read_lanes"] <= 15
            and 0 <= c["autonomous_refresh_lanes"] <= 15,
            "actual mounted permission, order, SRAM or media receipts did not reconcile")
    require(0 <= c["same_line_dir_way"] < 4 and 0 <= c["peer_dir_way"] < 4
            and (c["lower_bank_row"], c["upper_bank_row"]) == (4, 5)
            and (c["low_permission"], c["paired_permission"], c["upper_permission"], c["last_permission"])
                == (0x8052, 0x8076, 0x8064, 0)
            and c["early_phy_hold"] > 0 and c["peer_public_paid_lower_owed"] > 0
            and 0 < c["upper_block_after_eject"] < c["upper_total_core_block"]
            and 0 < c["peer_public_pay_at"] < c["lower_phy_pay_at"] < c["lower_verified_at"]
            and c["lower_verified_at"] < c["lower_local_retire_at"] <= c["lower_eject_at"]
            and c["lower_eject_at"] < c["lower_public_pay_at"] < c["upper_accepted_at"]
            and c["upper_accepted_at"] < c["upper_verified_at"] < c["last_verified_at"]
            and c["last_verified_at"] < c["last_public_pay_at"] <= c["cycles"],
            "missing actual cross-home/held-owner or selected sibling mutation order")
    if bound is not None:
        require(bound["fields"] == list(MODE_FIELDS) and c == bound["counts"]
                and digest(raw) == bound["stdout_sha256"], "different exact P133 mounted raw result")
    return MODE_FIELDS, c


def mode_raw(row):
    body = " ".join(f"{key}={row['counts'][key]}" for key in row["fields"]).encode("ascii")
    return TERMINAL + body + b"\n"


def seal(context):
    direct = DIRECT
    require(isinstance(direct, dict), "actual P133 mounted source/model/driver archives are not yet sealed")
    _, _, old, p129, _, _, _, span, p118, roles, implicit, _, _ = context
    require(direct.get("scope") == SCOPE and direct.get("parent") == PARENT
            and direct.get("explicit_count") == len(roles)
            and direct.get("advisories") == list(p118.ADVISORIES)
            and all(OID.fullmatch(direct.get(k, "")) for k in ("canonical_source", "canonical_tree"))
            and DIGEST.fullmatch(direct.get("ordered_hdl_sha256", ""))
            and set(direct.get("overlay_blobs", {})) == set(OVERLAYS)
            and set(direct.get("separate_dv_blobs", {})) == set(SEPARATE_DV)
            and all(OID.fullmatch(v) for key in ("overlay_blobs", "separate_dv_blobs")
                    for v in direct[key].values())
            and set(direct.get("tracked_sha256", {})) == tracked_keys(context)
            and p129.canonical_keys(direct["tracked_sha256"]) == direct.get("tracked_keys_sha256")
            and set(direct.get("generated_sha256", {})) == {*old["generated_sha256"], *NEW_SOURCES}
            and set(direct.get("projection_stdout_sha256", {})) == {*old["projection_stdout_sha256"], *DERIVES}
            and all(DIGEST.fullmatch(v) for key in ("tracked_sha256", "generated_sha256", "projection_stdout_sha256")
                    for v in direct[key].values())
            and set(direct.get("profiles", {})) == {"mounted"}, "unsealed P133 canonical source or profile evidence")
    row = direct["profiles"]["mounted"]
    hashes = ("archive_sha256", "archive_member_ledger_sha256", "archive_manifest_sha256",
              "raw_exit_ledger_sha256", "strict_argv_sha256", "strict_inputs_sha256", "strict_stdout_sha256",
              "header_sha256", "verfiles_sha256", "binary_sha256", "actual_opened_sha256", "rtl_unity_graph_sha256")
    stage_hashes = ("sha256", "manifest_sha256", "members_sha256", "verified_member_ledger_sha256")
    require(row["direct_build_kind"] == "asserted-rtl-static-libraries-plus-fresh-strict-driver-link"
            and row["parameters"] == [] and set(row["modes"]) == {"mounted"}
            and row["opened_count"] == len(roles) + len(implicit) + len(span.VERILATOR_OPENED)
            and all(DIGEST.fullmatch(row.get(k, "")) for k in hashes)
            and row["strict_stdout_sha256"] == digest(b"") and row["archive_count"] > 0
            and set(row["model_origins"]) == {"translated_rtl", "compiled_libraries"}
            and all(entry["archive_count"] > 0 and all(DIGEST.fullmatch(entry.get(k, "")) for k in stage_hashes)
                    for entry in row["model_origins"].values())
            and row["start_available_bytes"] >= START and row["min_available_bytes"] >= ABORT
            and 0 < row["max_logical_artifact_bytes"] < CAP, "wrong archived P133 native direct chain")
    result = row["modes"]["mounted"]
    require(result["argv"] == [] and result["exit_code"] == 0, "direct P133 mounted process did not pass")
    _, c = shape("mounted", mode_raw(result), result)
    require(c["checks"] == direct["native_checks"], "direct P133 total includes another run")
    return direct


def commands(context, out, obj, active):
    _, _, _, _, native, _, _, _, _, roles, _, _, _ = context
    output = []
    for argv in native.commands(out, roles, active):
        i = argv.index("--Mdir")
        mdir = argv[i + 1]
        require(mdir in (out / "lint.obj", out / "obj"), "wrong inherited actual frontend output")
        output.append((*argv[:i + 1], obj if argv[0] == "--cc" else obj.parent / "lint.obj", *argv[i + 2:]))
    return tuple(output)


def verify(args, out, report, context, direct, paths, pins):
    previous, _, _, p129, native, origin, scope, span, p118, roles, _, prefix, plan = context
    gate = previous.build_gate(context, out, report)
    executable, tools, tool_pins = origin.tool_roles(gate, scope, span, args)
    verilator, make, cxx, git, python = executable
    gate.env.update(PATH="/usr/bin:/bin", XLEN="64")
    head = scope.checkout(gate, git, paths, "before")
    require(gate.step("verilator-version", (verilator, "--version"), timeout=10) == span.VERILATOR_VERSION + "\n",
            "wrong actual Verilator release")
    derived, receipts = project(context, gate, out, python, paths)
    derived_pins = scope.stamp(derived)
    active = {**paths, **derived}
    active_pins = {**pins, **derived_pins}
    require(derived_pins == direct["generated_sha256"] and receipts == direct["projection_stdout_sha256"]
            and p129.ordered_sha(roles, active_pins) == direct["ordered_hdl_sha256"],
            "wrong exact fresh P133 role generation or explicit order")
    folder = out / "mounted"
    folder.mkdir()
    obj = folder / "obj"
    view = report["profiles"]["mounted"] = {"modes": {}, "storage": {}, "parameters": []}
    gate.variant = "mounted"
    gate.sample(reserve=True)
    want = direct["profiles"]["mounted"]
    lint, translate = commands(context, out, obj, active)
    frontend = previous.FrontendStep(gate, "mounted")
    advisories = {mode: p118.frontend_step(frontend, scope, span, mode, (verilator, *argv), 100)
                  for mode, argv in (("lint", lint), ("translate", translate))}
    header = scope.regular(obj / (MODEL + ".h"))
    verfiles = scope.regular(obj / (MODEL + "__verFiles.dat"))
    require(scope.sha(header) == want["header_sha256"], "different exact generated asserted header")
    check_open = lambda text: origin.frontend_opens(scope, span, text, translate, active, tools, active_pins,
                                                   want["actual_opened_sha256"])
    raw = verfiles.read_text()
    opens = check_open(raw)
    opened = scope.stamp(opens)
    first = next(line for line in raw.splitlines(keepends=True) if line.startswith("S "))
    rejected = scope.rejected(check_open, {
        "removed_assertions": raw.replace(" --assert ", " ", 1),
        "unexpected_overlap_parameter": raw.replace(" --Mdir ", " -GINJECT_OVERLAP=1'b1 --Mdir ", 1),
        "missing_open": raw.replace(first, "", 1), "duplicate_open": raw + first,
    })
    require(len(opens) == want["opened_count"], "unclosed actual P133 Verilator reads")
    inc = verilator.parent.parent / "share/verilator/include"
    strict = (cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-pedantic", "-fsyntax-only",
              "-I" + str(obj), "-I" + str(ROOT / DV), "-I" + str(ROOT / origin.HBM_DV),
              "-isystem", inc, "-isystem", inc / "vltstd", active[DRIVER], paths[GOLD])
    initial = scope.stamp(origin.retained_objects(scope, obj))
    require(gate.step("mounted-strict-driver", strict, timeout=45) == "", "strict C++ check was not silent")
    cmd = (make, "-j2", "-f", MODEL + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
           "CXX=" + str(cxx), "LINK=" + str(cxx), "OPT_FAST=-O0", "OPT_SLOW=-O0")
    build = gate.step("mounted-compile", cmd, cwd=obj, timeout=300)
    graph, graph_sha, used, files = native.model_role_graph(origin, scope, obj, active, tools)
    compiles = native.validate_compile(origin, cxx, build, graph)
    unity = digest(p129.canonical_json(graph[MODEL + "__ALL"]))
    require(scope.stamp({key: files[key] for key in initial}) == initial and len(compiles) == 5
            and unity == want["rtl_unity_graph_sha256"], "actual fresh P133 RTL compiler closure changed")
    binary = scope.regular(obj / MODEL)
    with binary.open("rb") as stream:
        require(stream.read(4) == b"\x7fELF" and binary.stat().st_mode & 0o111, "not an actual native model ELF")
    elf = scope.sha(binary)
    saved = scope.stamp(files)
    watched = {**files, **used, **derived}
    watched_pins = scope.stamp(watched)
    raw = gate.step("mounted-simulate-mounted", (binary,), timeout=45).encode("utf-8")
    fields, counts = shape("mounted", raw, want["modes"]["mounted"])
    require(scope.sha(binary) == elf and counts["checks"] == direct["native_checks"],
            "actual model changed or default check total diverged")
    reject_raw = scope.rejected(lambda x: shape("mounted", x, want["modes"]["mounted"]), {
        "duplicate_pass": raw + raw,
        "changed_checks": raw.replace(f" checks={counts['checks']}".encode(),
                                      f" checks={counts['checks']+1}".encode(), 1),
        "changed_permission": raw.replace(f" last_permission={counts['last_permission']}".encode(),
                                          b" last_permission=1", 1),
    })
    view["modes"]["mounted"] = {"argv": [], "fields": list(fields), "counts": counts, "checks": counts["checks"],
                                "stdout_sha256": digest(raw), "binary_sha256": elf, "rejected_raw_controls": reject_raw}
    view.update(assertions_enabled=True, native_link_count=1, verified_checks=counts["checks"], binary_sha256=elf,
                header_sha256=scope.sha(header), verfiles_sha256=scope.sha(verfiles),
                actual_opened_sha256=opened, rejected_open_controls=rejected, advisories=advisories,
                compiler_graph_sha256=graph_sha, compiler_prerequisites=graph, rtl_unity_graph_sha256=unity,
                compiler_object_count=len(compiles), model_inventory_sha256=p129.canonical_keys(files),
                model_count=len(files))
    argv = folder / "commands.json"
    partial = folder / "evidence-before-archive.json"
    scope.write(argv, p129.canonical_json({
        "lint": list(map(str, (verilator, *lint))), "translate": list(map(str, (verilator, *translate))),
        "strict": list(map(str, strict)), "compile_cwd": str(obj), "compile": list(map(str, cmd)),
        "simulate": {"mounted": [str(binary)]},
    }))
    scope.write(partial, p129.canonical_json({
        "profile": "mounted", "tracked_sha256": pins, "tool_sha256": tool_pins,
        "generated_sha256": derived_pins, "model_sha256": saved, "result": view,
    }))
    steps = (*prefix, *STEPS)
    logs = {gate.steps[key]["log"]: scope.regular(out / gate.steps[key]["log"]) for key in steps}
    archive, archived = origin.archive_outputs(scope, gate, folder, {
        **files, **derived, **logs, argv.name: argv, partial.name: partial,
    })
    require(len(archived) == len(files) + len(derived) + len(logs) + 2
            and scope.stamp(paths) == pins and span.fingerprints(tools) == tool_pins
            and scope.stamp(opens) == opened and scope.stamp(watched) == watched_pins
            and all(scope.sha(out / gate.steps[k]["log"]) == gate.steps[k]["log_sha256"] for k in steps),
            "wrong P133 archive/process or post-run live bytes")
    archive_sha = scope.sha(archive)
    previous.reclaim(scope, out, obj, files, saved, archive, archived)
    require(scope.sha(archive) == archive_sha and not obj.exists(), "owned native object reclaim was not verified")
    view.update(native_archive=archive.relative_to(out).as_posix(), native_archive_sha256=archive_sha,
                archive_members=archived, model_reclaimed_after_archive=True)
    gate.sample()
    gate.variant = None
    require(scope.checkout(gate, git, paths, "after") == head and tuple(gate.steps) == plan
            and scope.stamp(paths) == pins and scope.stamp(derived) == derived_pins
            and span.fingerprints(tools) == tool_pins,
            "changed committed P133 or incomplete named check sequence")
    report.update(checkout=head, native_checks=counts["checks"], independent_model_count=1,
                  tracked_sha256=pins, tool_sha256=tool_pins, ordered_hdl=list(roles), derivative_sha256=derived_pins)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--verify-seal-only", action="store_true")
    cli.add_argument("--out-dir", type=Path)
    cli.add_argument("--verilator", default="verilator")
    cli.add_argument("--make", default="make")
    args = cli.parse_args()
    if args.verify_seal_only == (args.out_dir is not None):
        cli.error("choose --verify-seal-only or --out-dir")
    out = None
    report = {"schema_version": 1, "outcome": "fail", "scope": ASSUMPTIONS, "steps": {},
              "storage": {}, "profiles": {}, "bound_inherited_workflow_sha256": P131_SHA}
    try:
        require(isinstance(DIRECT, dict), "actual P133 mounted source/model/driver archives are not yet sealed")
        context = load_context()
        direct = seal(context)
        paths, pins = source_roles(context, direct)
        if args.verify_seal_only:
            print("P133 archived direct source/model/default-mode seals match")
            return 0
        target = args.out_dir.resolve()
        require(args.out_dir.absolute() == target and SAFE.fullmatch(str(target))
                and not target.is_relative_to(ROOT), "choose a canonical absolute out-of-tree directory")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "fresh empty named directory required")
        out = target
        report["bound_direct"] = direct
        report["storage"].update(required_initial_free_bytes=START, sampled_abort_bytes=ABORT,
                                 persistent_free_floor_bytes=FLOOR, artifact_cap_bytes=CAP)
        verify(args, out, report, context, direct, paths, pins)
        report["outcome"] = "pass"
        body = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode("utf-8")
        scope = context[6]
        ledger = {f.relative_to(out).as_posix(): scope.sha(scope.regular(f))
                  for f in out.rglob("*") if f.is_file()}
        ledger["summary.json"] = digest(body)
        scope.write(out / "verification.sha256",
                    "".join(f"{h}  {key}\n" for key, h in sorted(ledger.items())).encode("ascii"))
        scope.write(out / "summary.json", body)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError,
            subprocess.SubprocessError, tarfile.TarError) as exc:
        report.update(outcome="fail", error=str(exc))
        if out is not None:
            try:
                with (out / "summary.failed.json").open("x", encoding="utf-8") as stream:
                    json.dump(report, stream, sort_keys=True, indent=2)
                    stream.write("\n")
            except OSError as failure:
                print(f"P133 failure receipt: {failure}", file=sys.stderr)
        print(f"P133 paired clean permission gate: {exc}", file=sys.stderr)
        return 1
    print("P133 paired clean permission gate PASS: fresh mounted real SRAM and modeled RS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
