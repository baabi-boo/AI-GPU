#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh P137 optional same-home paired ingress buffer, two reset mounted runs."""

import argparse
from hashlib import sha256
import json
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
NATIVE_ROLE = f"{DV}/run_p2_clean_paired_buffer_guarded_rs_soc.py"
P135 = f"{DV}/run_p2_clean_paired_release_guarded_rs_soc.py"
P135_SHA = "4b35369da45cc88dd0246dc4e03a57fde92a4845e0c6662ae0f444b7e5b830d6"
PARENT = "281cf4ebf5eadcceed65a3d9dd719f640d749aa8"
POLICY = "hw/rtl/ucie/bridge/VX_p2_clean_same_home_buffer_policy_pkg.sv"
POLICY_SHA = "be20bd3b738c8dc46423458c02e262770b84fdf3a70fa9c10a2b76569320ee46"
PROJECTORS = {
    "mount": "hw/scripts/derive_p137_same_home_ingress_mount.py",
    "driver": f"{DV}/derive_p137_same_home_ingress_cpp.py",
}
SEPARATE_DV = {
    "four_state_policy": f"{DV}/tb_p137_policy.sv",
    "guard_sequence": f"{DV}/tb_p137_pending_guard.sv",
}
UNIT_COUNTS = {"four_state_policy": 1280, "guard_sequence": 25}
ADDED = (POLICY, *PROJECTORS.values(), *SEPARATE_DV.values())
TOP = "tb_p2_clean_paired_buffer_guarded_rs_soc_top"
MODEL = "V" + TOP
DRIVER_STEM = TOP
DERIVED = "derived/clean-paired-home-buffer"
GUARD = f"{DERIVED}/mount/VX_p2_clean_paired_buffer_core_guard.sv"
MESH = f"{DERIVED}/mount/VX_p2_clean_paired_buffer_mesh_channel.sv"
SOC = f"{DERIVED}/mount/VX_p2_clean_paired_buffer_guarded_rs_soc_top.sv"
BOARD = f"{DERIVED}/mount/{TOP}.sv"
DRIVER = f"{DERIVED}/dv/{TOP}.cpp"
NEW_SOURCES = (GUARD, MESH, SOC, BOARD, DRIVER)
MODE_ARGS = {"distinct_line": (), "same_line": ("--same-line",)}
STEPS = ("mounted-lint", "mounted-translate", "mounted-strict-driver", "mounted-compile",
         *(f"mounted-simulate-{mode.replace('_', '-')}" for mode in MODE_ARGS))
DERIVES = ("derive-paired-home-buffer-mount", "derive-paired-home-buffer-driver")
PREFIX = b"PASS p2_clean_paired_buffer_guarded_rs_soc_"
COMMON_FIELDS = tuple("""
checks cycles declarations core_take core_pay guarded_offer guarded_issue order_alloc order_retire ejection
buffer_take buffer_promote pending_samples old_phy_held after_old_eject_block phy_read phy_pay read_lane_mask
refresh_mask bank_installs dir_write dir_verified older_addr other_addr common_id other_bank other_bank_row
other_dir_set other_dir_way other_dir_word other_dir_parity old_phy_pay_at old_order_retire_at old_eject_at
old_public_pay_at old_public_held other_intake_at other_guard_offer_at other_guard_issue_at other_phy_pay_at
other_public_pay_at
""".split())
TAIL_FIELDS = {"distinct_line": ("buffered_at", "promoted_at"), "same_line": ("sibling_refused_samples",)}
SCOPE = "fresh-optional-clean-paired-same-home-ingress-one-transport-owner"
ASSUMPTIONS = ("Optional actual die-zero P2, real paired cache and directory, modeled RS backing. "
               "A distinct line may stage behind one older same-home transport; the older stock "
               "ejection pays before promotion. A same-line sibling stays fenced until actual "
               "older public pay. Neither new transport concurrency nor default, dirty/snoop, "
               "recovery or physical qualification. Focused policy/guard tests are separate.")
FLOOR, CAP = 10 << 30, 384 << 20
ABORT, START = FLOOR + (128 << 20), FLOOR + (512 << 20)
SAFE = re.compile(r"/[A-Za-z0-9_./+\-]+")
DIGEST = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")

# Exact actual imported source and native archive readback are required
# before a named process, generated source or output directory is created.
DIRECT = {'added_generated_sha256': {'derived/clean-paired-home-buffer/dv/tb_p2_clean_paired_buffer_guarded_rs_soc_top.cpp': '2aa4c072f162d0012f624691654588e47d88c35c4f4d5b715b30d25fa1a109b6',
                            'derived/clean-paired-home-buffer/mount/VX_p2_clean_paired_buffer_core_guard.sv': 'bc80369f7eaa54e881ce74226549e2cb200f170f8a4cb67498d4463d68923edd',
                            'derived/clean-paired-home-buffer/mount/VX_p2_clean_paired_buffer_guarded_rs_soc_top.sv': 'e185cf01fea823ac03506f78ad17955b197667a0bce61600fe770cc142ff309a',
                            'derived/clean-paired-home-buffer/mount/VX_p2_clean_paired_buffer_mesh_channel.sv': '005c846a69f6a40fd185529fe23ee16a3b103f07fd15c73230f480e6bca0d4bb',
                            'derived/clean-paired-home-buffer/mount/tb_p2_clean_paired_buffer_guarded_rs_soc_top.sv': '497fd543dac389b9f68cda7f04b1ad6667214407bb7932b25a65efa45bd02d71'},
 'added_projection_stdout_sha256': {'derive-paired-home-buffer-driver': '8ef3b120aa7f75cae26183b69493de84e4efc7708ba2df24740ff721bad64685',
                                    'derive-paired-home-buffer-mount': 'c3ae8497e1b29ab711b45b2c1157c674b822f72ed15d139756e0b17be312f3e7'},
 'added_source_blobs': {'hw/dv/noc_coherence/sim/derive_p137_same_home_ingress_cpp.py': 'a25282b43c4078f016641a106e1bc16de0485ca8',
                        'hw/dv/noc_coherence/sim/tb_p137_pending_guard.sv': '8d9921ec07c839de91dd95fa19bb31eb7a67a853',
                        'hw/dv/noc_coherence/sim/tb_p137_policy.sv': '512977c0b64d17f42ca4c329cec5abdae78eaf09',
                        'hw/rtl/ucie/bridge/VX_p2_clean_same_home_buffer_policy_pkg.sv': 'cfa20a4a86e11070ee70e9d920fc52e0ffcc6d9b',
                        'hw/scripts/derive_p137_same_home_ingress_mount.py': '960fba5d34fd583c652d3d0a5ec6d978b12f2b3c'},
 'added_source_sha256': {'hw/dv/noc_coherence/sim/derive_p137_same_home_ingress_cpp.py': '90bd2a155a304f3d46cf2afa9206d40fe5b6eb782802a5d7ff418b463bc1d10f',
                         'hw/dv/noc_coherence/sim/tb_p137_pending_guard.sv': 'aa9613e798a3d547a27cc16d846208e95c424e5d83bb17396939066f75d50a8c',
                         'hw/dv/noc_coherence/sim/tb_p137_policy.sv': '713882afff6421759ec875d91fa12896981564d240faf90aa0ae634b52dbd781',
                         'hw/rtl/ucie/bridge/VX_p2_clean_same_home_buffer_policy_pkg.sv': 'be20bd3b738c8dc46423458c02e262770b84fdf3a70fa9c10a2b76569320ee46',
                         'hw/scripts/derive_p137_same_home_ingress_mount.py': '6d0ad4f7593cb486a4dac7f686c934a87f1950dcf2a9f117901cb24f83de60fd'},
 'advisories': ['11fbe6e5b6a2ebcd1fe0dc3be7a1f3f097acb8c672d1247596d626e52dcc01c5',
                'c619e5a99cc6390b1c7628e79dcf8bb7e7221a75671338036440ed058b9ccb78',
                '2026bb11944d5ee2dfaf7ac0c2ead4c270f62aaaaafd7895cb07fe9b3bce89c4'],
 'canonical_source': 'e9aa02fff9dc872126ed37c6df1db3a71d172032',
 'canonical_tree': 'a4d95904c08b0aa24abe7c02511c2e75978528f5',
 'explicit_count': 72,
 'native_checks': 52885,
 'ordered_hdl_sha256': 'b6028ee02ead9989ca68ceb27a3a5787bc47febd3ea851ea11d398374d35a1e6',
 'parent': '281cf4ebf5eadcceed65a3d9dd719f640d749aa8',
 'profiles': {'mounted': {'actual_opened_sha256': '511ec4050ea81736426991f6542cf073373bbaa420a678da02ced30abb9b8e78',
                          'archive_count': 19,
                          'archive_manifest_sha256': '29810ec9f321f2adb71d361df653b15a5bcad4c38a7d4a13f9392a34c55a79e1',
                          'archive_member_ledger_sha256': '95a68142daee7500a97b941623eb133528e8704d8006c9cef3e00f74821bd5a0',
                          'archive_sha256': '26f131d273528139f598f3575512f55aa143453efc7ed6e8c35d7aa5dbe66c3e',
                          'binary_sha256': 'f8b4acc7aad379887c960a41a685505d11329d1ad4059a32c3f892da4b70a6b5',
                          'direct_build_kind': 'asserted-rtl-static-libraries-plus-fresh-strict-driver-link',
                          'exact_same_slot_overrides_sha256': '3e12abec8b7d681271818ac195fe4fb1711a795c5a771c2eacdc6e8581252213',
                          'header_sha256': '7b2dcdff749c1a42ddc360073e3ffd030b2178db3315d6d7b99fb5986ab1c78c',
                          'max_logical_artifact_bytes': 247022420,
                          'min_available_bytes': 11086573568,
                          'model_origins': {'compiled_libraries': {'archive_count': 104,
                                                                   'manifest_sha256': 'bff691b8bc248cf3b274fe9d10cf4a91a1391db236d899dafe41adcaef5c77fb',
                                                                   'members_sha256': '86b169e92bb889dd86fcfbc5f5d9f810e4c48957e5e212fba79dc8f79b68b6cc',
                                                                   'sha256': '8a861b5b19142fb47f75b512be0e58dc5996380bcbe55861eeb9af1d30951420',
                                                                   'verified_member_ledger_sha256': '0698ff1d37b086bcdfddc6fc886899285b1a1b7d802f79e578c203a67e4d5b28'},
                                            'translated_rtl': {'archive_count': 90,
                                                               'manifest_sha256': '4a475678466c12ed20ddec37e4fb3adc5789ccbdf41883eeed944aaec3bec07a',
                                                               'members_sha256': 'be29f4902812b3d586ba90a1ab23c6b772df6697956ec81a440c81b6f25bbd37',
                                                               'sha256': 'be4c1f7b6ac6c644824f354f86f8b22cfaa642a5f0ebab425856fbfbbf62ade1',
                                                               'verified_member_ledger_sha256': '377d2f34b2d9786ba2e34ab7f6fdc267d73291f013ed1cc19cbff7edeb68e61d'}},
                          'modes': {'distinct_line': {'argv': [],
                                                      'counts': {'after_old_eject_block': 0,
                                                                 'bank_installs': 2,
                                                                 'buffer_promote': 1,
                                                                 'buffer_take': 1,
                                                                 'buffered_at': 54,
                                                                 'checks': 26286,
                                                                 'common_id': 173,
                                                                 'core_pay': 2,
                                                                 'core_take': 2,
                                                                 'cycles': 272,
                                                                 'declarations': 1,
                                                                 'dir_verified': 2,
                                                                 'dir_write': 2,
                                                                 'ejection': 2,
                                                                 'guarded_issue': 2,
                                                                 'guarded_offer': 2,
                                                                 'old_eject_at': 141,
                                                                 'old_order_retire_at': 128,
                                                                 'old_phy_held': 8,
                                                                 'old_phy_pay_at': 63,
                                                                 'old_public_held': 121,
                                                                 'old_public_pay_at': 263,
                                                                 'older_addr': 8192,
                                                                 'order_alloc': 2,
                                                                 'order_retire': 2,
                                                                 'other_addr': 8320,
                                                                 'other_bank': 1,
                                                                 'other_bank_row': 4,
                                                                 'other_dir_parity': 61,
                                                                 'other_dir_set': 1,
                                                                 'other_dir_way': 0,
                                                                 'other_dir_word': 33361,
                                                                 'other_guard_issue_at': 143,
                                                                 'other_guard_offer_at': 143,
                                                                 'other_intake_at': 54,
                                                                 'other_phy_pay_at': 179,
                                                                 'other_public_pay_at': 262,
                                                                 'pending_samples': 88,
                                                                 'phy_pay': 2,
                                                                 'phy_read': 2,
                                                                 'promoted_at': 142,
                                                                 'read_lane_mask': 5,
                                                                 'refresh_mask': 15},
                                                      'exit_code': 0,
                                                      'fields': ['checks',
                                                                 'cycles',
                                                                 'declarations',
                                                                 'core_take',
                                                                 'core_pay',
                                                                 'guarded_offer',
                                                                 'guarded_issue',
                                                                 'order_alloc',
                                                                 'order_retire',
                                                                 'ejection',
                                                                 'buffer_take',
                                                                 'buffer_promote',
                                                                 'pending_samples',
                                                                 'old_phy_held',
                                                                 'after_old_eject_block',
                                                                 'phy_read',
                                                                 'phy_pay',
                                                                 'read_lane_mask',
                                                                 'refresh_mask',
                                                                 'bank_installs',
                                                                 'dir_write',
                                                                 'dir_verified',
                                                                 'older_addr',
                                                                 'other_addr',
                                                                 'common_id',
                                                                 'other_bank',
                                                                 'other_bank_row',
                                                                 'other_dir_set',
                                                                 'other_dir_way',
                                                                 'other_dir_word',
                                                                 'other_dir_parity',
                                                                 'old_phy_pay_at',
                                                                 'old_order_retire_at',
                                                                 'old_eject_at',
                                                                 'old_public_pay_at',
                                                                 'old_public_held',
                                                                 'other_intake_at',
                                                                 'other_guard_offer_at',
                                                                 'other_guard_issue_at',
                                                                 'other_phy_pay_at',
                                                                 'other_public_pay_at',
                                                                 'buffered_at',
                                                                 'promoted_at'],
                                                      'stdout_sha256': 'bd2a7a70cc94798c2e4d939e73f7f87a693cffbca266f8c1fd45245fb79db876'},
                                    'same_line': {'argv': ['--same-line'],
                                                  'counts': {'after_old_eject_block': 8,
                                                             'bank_installs': 2,
                                                             'buffer_promote': 0,
                                                             'buffer_take': 0,
                                                             'checks': 26599,
                                                             'common_id': 173,
                                                             'core_pay': 2,
                                                             'core_take': 2,
                                                             'cycles': 280,
                                                             'declarations': 1,
                                                             'dir_verified': 2,
                                                             'dir_write': 2,
                                                             'ejection': 2,
                                                             'guarded_issue': 2,
                                                             'guarded_offer': 2,
                                                             'old_eject_at': 140,
                                                             'old_order_retire_at': 127,
                                                             'old_phy_held': 8,
                                                             'old_phy_pay_at': 62,
                                                             'old_public_held': 9,
                                                             'old_public_pay_at': 150,
                                                             'older_addr': 8192,
                                                             'order_alloc': 2,
                                                             'order_retire': 2,
                                                             'other_addr': 8256,
                                                             'other_bank': 0,
                                                             'other_bank_row': 5,
                                                             'other_dir_parity': 228,
                                                             'other_dir_set': 0,
                                                             'other_dir_way': 0,
                                                             'other_dir_word': 32886,
                                                             'other_guard_issue_at': 152,
                                                             'other_guard_offer_at': 152,
                                                             'other_intake_at': 151,
                                                             'other_phy_pay_at': 188,
                                                             'other_public_pay_at': 271,
                                                             'pending_samples': 0,
                                                             'phy_pay': 2,
                                                             'phy_read': 2,
                                                             'read_lane_mask': 3,
                                                             'refresh_mask': 15,
                                                             'sibling_refused_samples': 97},
                                                  'exit_code': 0,
                                                  'fields': ['checks',
                                                             'cycles',
                                                             'declarations',
                                                             'core_take',
                                                             'core_pay',
                                                             'guarded_offer',
                                                             'guarded_issue',
                                                             'order_alloc',
                                                             'order_retire',
                                                             'ejection',
                                                             'buffer_take',
                                                             'buffer_promote',
                                                             'pending_samples',
                                                             'old_phy_held',
                                                             'after_old_eject_block',
                                                             'phy_read',
                                                             'phy_pay',
                                                             'read_lane_mask',
                                                             'refresh_mask',
                                                             'bank_installs',
                                                             'dir_write',
                                                             'dir_verified',
                                                             'older_addr',
                                                             'other_addr',
                                                             'common_id',
                                                             'other_bank',
                                                             'other_bank_row',
                                                             'other_dir_set',
                                                             'other_dir_way',
                                                             'other_dir_word',
                                                             'other_dir_parity',
                                                             'old_phy_pay_at',
                                                             'old_order_retire_at',
                                                             'old_eject_at',
                                                             'old_public_pay_at',
                                                             'old_public_held',
                                                             'other_intake_at',
                                                             'other_guard_offer_at',
                                                             'other_guard_issue_at',
                                                             'other_phy_pay_at',
                                                             'other_public_pay_at',
                                                             'sibling_refused_samples'],
                                                  'stdout_sha256': '7a452503810a6f3025e7fa2b1891e5e6767f476d5a5b36799c4e0e4a70e9cb11'}},
                          'opened_count': 89,
                          'parameters': [],
                          'raw_exit_ledger_sha256': 'ba39b3aacdf842b4cb4e6f12a6920ae17dcad0e49e9c7ce4c17067c9cc17e050',
                          'rtl_unity_graph_sha256': 'd40b9aa163b84e986dca99c20dfcfeffc7d8c5c641ece1a4a2c73266b500c6b9',
                          'start_available_bytes': 11333709824,
                          'strict_argv_sha256': 'd14ff3f46617bb27930686a860b40ce3963e94b6197d5795826e91b9e0794bf5',
                          'strict_inputs_sha256': '06886b40edc6795be69d6188bce7882ed72daf6ee577e3a132f0a8e4cee10d2f',
                          'strict_stdout_sha256': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
                          'verfiles_sha256': '34510e764c904cea45a85397af67174a616c147bf1ce841751cff1cd17723216'}},
 'scope': 'fresh-optional-clean-paired-same-home-ingress-one-transport-owner',
 'separate_evidence': {'four_state_policy': {'archive_count': 6,
                                             'checks': 1280,
                                             'credited_to_mounted': False,
                                             'executable_sha256': 'e209c9a2bd06cd21347e5724ee1d1fa674f1be22bff9f59b3a78267ee3f22d00',
                                             'fixture_sha256': '713882afff6421759ec875d91fa12896981564d240faf90aa0ae634b52dbd781',
                                             'input_manifest_sha256': 'aebf2bd9093d4a9e0bae6bb4ab9102ffc067d61cae056d082690720666877295',
                                             'manifest_sha256': '0a3d9fb53634d5012c664a6c7cb05874811687237a3443d0336357dc95304bdb',
                                             'members_sha256': '98ff7aab49c74798c26cd5cfe4bf7c7c36ab89981939e2be7027511aaed003f6',
                                             'sha256': 'fa6943e2e8016e1646bf02d58c726bb377b9c26bfb8c3a475731895f792d59d2',
                                             'stdout_sha256': '5580c8fe1b53ed7936041fd700cede3a4d3f59400abbb4bab03f5cce5d07e2d7',
                                             'verified_member_ledger_sha256': '031a308b69ebe4c5a543e491e0c3c9f98956c2b4b9be2cf91fa58d15fb4dfb6d'},
                       'guard_sequence': {'archive_count': 31,
                                          'checks': 25,
                                          'credited_to_mounted': False,
                                          'executable_sha256': 'e5ddaccd636244f1082e04e5b5a5e6182052ce69ca2572f3f729576591b2069e',
                                          'fixture_sha256': 'aa9613e798a3d547a27cc16d846208e95c424e5d83bb17396939066f75d50a8c',
                                          'input_manifest_sha256': '8c80b057441e55f4e2ad3f26a9e3a2436ee876c83abb8092d3ed17c505895c62',
                                          'manifest_sha256': 'e6f888d44b6e46e05f5aa473e2208d08db0674fcacdb3518eacbd4b6abcf4f63',
                                          'members_sha256': 'c413237c25cfef7e51943a67e327ae2ab6be7208d554f447d3321c47860072f1',
                                          'sha256': '3641877baf0e7aaf254182c13e16e3096edd6e49c15c2a517fe10ace3d0df473',
                                          'stdout_sha256': '1a9a99cead20320eaac11a3b19734aab6a263362cbb13c19d14c9fa2c1dc6dde',
                                          'verified_member_ledger_sha256': '4c371676bf25cb045041c9f3624e9c87c2335affc1accac6650b6ccfe9631a59'}},
 'tracked_keys_sha256': '48a929c059413f824149e65e4f6bece22c55b6a7a5d55e22d9599e650463d960',
 'tracked_manifest_sha256': 'c3ef298f08ca5a2eddfb92d327b6d5cd76b87e856858f13c29b824451340b7ce'}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(raw):
    return sha256(raw).hexdigest()


def read_p135():
    path = ROOT / P135
    raw = path.read_bytes()
    require(path.resolve(strict=True) == path and digest(raw) == P135_SHA,
            "changed published P135 paired release configured workflow")
    previous = ModuleType("_p136_pinned_p135")
    previous.__file__ = str(path)
    exec(compile(raw, str(path), "exec", dont_inherit=True), vars(previous))
    require(previous.ROOT == ROOT and previous.RUNNER == path and previous.NATIVE_ROLE == P135,
            "wrong exact rooted P135 workflow")
    return previous


def read_engine(previous):
    # Reuse the exact single-mount P133 kernel, changing only its single
    # simulator dispatch and the corresponding immutable argv receipt.
    path = ROOT / previous.P133
    original = path.read_bytes()
    require(path.resolve(strict=True) == path and digest(original) == previous.P133_SHA,
            "changed P133 single-mount kernel")
    head = b'    raw = gate.step("mounted-simulate-mounted", (binary,), timeout=45)'
    tail = b'    view.update(assertions_enabled=True, native_link_count=1,'
    require(original.count(head) == original.count(tail) == 1, "different P133 simulator dispatch bounds")
    start, stop = original.index(head), original.index(tail)
    require(start < stop, "reordered P133 simulator dispatch bounds")
    before = original[start:stop]
    after = b'    counts, mode_commands = run_native_modes(gate, binary, scope, elf, view, want, direct)\n'
    old_argv = b'        "simulate": {"mounted": [str(binary)]},'
    new_argv = b'        "simulate": mode_commands,'
    require(original.count(before) == original.count(old_argv) == 1
            and after not in original and new_argv not in original, "ambiguous P133 dispatch or argv anchors")
    adapted = original.replace(before, after, 1).replace(old_argv, new_argv, 1)
    require(adapted.count(after) == adapted.count(new_argv) == 1
            and adapted.replace(new_argv, old_argv, 1).replace(after, before, 1) == original,
            "noninvertible P133 mode and argv adapter")
    engine = ModuleType("_p137_pinned_single_mount")
    engine.__file__ = str(path)
    exec(compile(adapted, str(path), "exec", dont_inherit=True), vars(engine))
    require(engine.ROOT == ROOT and engine.RUNNER == path, "unexpected bound P133 single-mount root")
    engine.run_native_modes = run_native_modes
    return engine


def load_context():
    previous = read_p135()
    frozen = previous.load_context()
    baseline = previous.seal(frozen)
    ancestor = frozen[2]
    nominal = dict(baseline, generated_sha256={
        **ancestor["generated_sha256"], **baseline["added_generated_sha256"]
    }, projection_stdout_sha256={
        **ancestor["projection_stdout_sha256"], **baseline["added_projection_stdout_sha256"]
    })
    _, _, _, p129, native, origin, scope, span, p118, old, implicit, prefix, plan = frozen
    replace = {previous.GUARD: GUARD, previous.MESH: MESH, previous.SOC: SOC, previous.BOARD: BOARD}
    intact = (previous.DIR, previous.COORD, previous.SLICE, previous.VECTORS, frozen[0].LANE, frozen[0].STORAGE)
    require(len(old) == len(set(old)) == 71 and len(implicit) == 14 and len(prefix) == 36 and len(plan) == 45
            and set(replace) | set(intact) | {previous.POLICY} <= set(old)
            and not set(replace) & set(intact) and POLICY not in old
            and len(span.VERILATOR_OPENED) == 3 and len(nominal["generated_sha256"]) == 53
            and (span.FLOOR, span.CAP, span.ABORT, span.START) == (FLOOR, CAP, ABORT, START),
            "wrong P135 nominal mount/source or resource boundaries")
    roles = tuple(role for key in old for role in ((key, POLICY) if key == previous.POLICY
                                                   else (replace.get(key, key),)))
    require(len(roles) == len(set(roles)) == 72 and not set(roles) & set(implicit)
            and all(key in roles for key in intact), "wrong sole policy insert and four P137 matched slot changes")
    prefix = (*prefix, *DERIVES)
    plan = (*prefix, *STEPS, *plan[-4:])
    require(len(plan) == len(set(plan)) == 48, "wrong one-mount two-process P137 named plan")
    scope.PLAN = plan
    native.TOP, native.MODEL, native.DRIVER = TOP, MODEL, DRIVER
    origin.TOP, origin.MODEL, origin.DRIVER = DRIVER_STEM, MODEL, DRIVER
    origin.HDL, origin.IMPLICIT = roles, implicit
    native.validate_compile = validate_compile
    return previous, frozen, nominal, p129, native, origin, scope, span, p118, roles, implicit, prefix, plan


def tracked_keys(context):
    old, frozen = context[:2]
    return old.tracked_keys(frozen) | {P135, *ADDED}


def source_roles(context, direct, *, runner=True):
    previous, frozen, nominal, p129, _, _, scope, span, _, _, _, _, _ = context
    paths, pins = previous.source_roles(frozen, nominal)
    extra = {role: scope.regular(ROOT / role) for role in ADDED}
    require(not paths.keys() & extra.keys() and scope.stamp(extra) == direct["added_source_sha256"]
            and {k: scope.blob(path) for k, path in extra.items()} == direct["added_source_blobs"],
            "wrong P137 production/DV source bytes")
    paths.update(extra)
    pins.update(scope.stamp(extra))
    require(set(paths) == tracked_keys(context) and len(paths) == 143
            and p129.canonical_keys(paths) == direct["tracked_keys_sha256"]
            and span.manifest_sha(pins) == direct["tracked_manifest_sha256"]
            and all(SAFE.fullmatch(str(path)) for path in paths.values()), "unbound exact P137 source closure")
    if runner:
        require(RUNNER == ROOT / NATIVE_ROLE, "wrong actual P137 configured entry point")
        paths[NATIVE_ROLE] = scope.regular(RUNNER)
        pins[NATIVE_ROLE] = scope.sha(RUNNER)
    return paths, pins


def project(context, gate, out, python, paths):
    previous, frozen, nominal, _, _, _, scope, _, _, _, _, _, _ = context
    old, receipts = previous.project(frozen, gate, out, python, paths)
    require(scope.stamp(old) == nominal["generated_sha256"] and receipts == nominal["projection_stdout_sha256"],
            "changed actual regenerated P135 nominal products")
    (out / DERIVED).mkdir()
    args = {
        "mount": ("--guard", old[previous.GUARD], "--mesh", old[previous.MESH], "--top", old[previous.SOC],
                  "--board", old[previous.BOARD], "--policy", paths[POLICY], "--out-dir", (out / GUARD).parent),
        "driver": (old[previous.DRIVER], (out / DRIVER).parent),
    }
    saved = dict(receipts)
    for (key, role), step in zip(PROJECTORS.items(), DERIVES):
        raw = gate.step(step, (python, "-I", "-S", "-B", paths[role], *args[key]), timeout=35)
        saved[step] = digest(raw.encode("utf-8"))
    fresh = {role: scope.regular(out / role) for role in NEW_SOURCES}
    require({p.relative_to(out).as_posix() for p in (out / DERIVED).rglob("*") if p.is_file()} == set(fresh),
            "wrong five exact P137 generated roles")
    return {**old, **fresh}, saved


def terminal(mode):
    return PREFIX + mode.encode("ascii") + b" "


def shape(mode, raw, bound=None):
    require(mode in MODE_ARGS and isinstance(raw, bytes) and raw.startswith(terminal(mode))
            and raw.endswith(b"\n") and raw.count(b"\n") == 1, "wrong P137 sole mounted raw terminal")
    fields = COMMON_FIELDS + TAIL_FIELDS[mode]
    words = raw[len(terminal(mode)):-1].decode("ascii").split(" ")
    pairs = [re.fullmatch(r"([a-z][a-z0-9_]+)=(0|[1-9][0-9]*)", word) for word in words]
    require(all(pairs) and tuple(x[1] for x in pairs) == fields, "wrong mounted P137 field schema")
    c = {x[1]: int(x[2]) for x in pairs}
    require(c["checks"] > 0 and c["cycles"] > 0 and c["declarations"] == 1
            and c["core_take"] == c["core_pay"] == c["guarded_offer"] == c["guarded_issue"]
                == c["order_alloc"] == c["order_retire"] == c["ejection"]
                == c["phy_read"] == c["phy_pay"] == c["bank_installs"] == c["dir_write"] == c["dir_verified"] == 2
            and c["older_addr"] == 0x2000 and c["common_id"] == 0xAD
            and 0 <= c["other_dir_way"] < 4 and c["old_phy_held"] == 8
            and 0 <= c["refresh_mask"] <= 15 and c["old_public_held"] > 0
            and 0 < c["old_phy_pay_at"] < c["old_order_retire_at"] < c["old_eject_at"] < c["old_public_pay_at"]
            and 0 < c["other_intake_at"] < c["other_guard_offer_at"] <= c["other_guard_issue_at"]
            and c["other_guard_issue_at"] < c["other_phy_pay_at"] < c["other_public_pay_at"]
            and max(c["old_public_pay_at"], c["other_public_pay_at"]) <= c["cycles"],
            "bad actual physical, order, data or directory debt ledger")
    if mode == "distinct_line":
        require(c["buffer_take"] == c["buffer_promote"] == 1 and c["after_old_eject_block"] == 0
                and c["pending_samples"] >= c["old_phy_held"] and c["read_lane_mask"] == 5
                and (c["other_addr"], c["other_bank"], c["other_bank_row"], c["other_dir_set"],
                     c["other_dir_word"], c["other_dir_parity"]) == (0x2080, 1, 4, 1, 0x8251, 0x3D)
                and 0 < c["buffered_at"] == c["other_intake_at"] < c["old_phy_pay_at"]
                and c["old_eject_at"] < c["promoted_at"] < c["other_guard_offer_at"]
                and c["other_public_pay_at"] < c["old_public_pay_at"],
                "distinct-line captured debt escaped before real older ejection/late promotion or lost authority")
    else:
        require(c["buffer_take"] == c["buffer_promote"] == c["pending_samples"] == 0
                and c["read_lane_mask"] == 3 and c["after_old_eject_block"] == 8
                and (c["other_addr"], c["other_bank"], c["other_bank_row"], c["other_dir_set"],
                     c["other_dir_word"], c["other_dir_parity"]) == (0x2040, 0, 5, 0, 0x8076, 0xE4)
                and c["sibling_refused_samples"] > c["after_old_eject_block"]
                and c["old_public_pay_at"] < c["other_intake_at"],
                "same-line sibling silently queued/admitted before actual old public pay")
    if bound is not None:
        require(bound["fields"] == list(fields) and bound["counts"] == c
                and bound["stdout_sha256"] == digest(raw), "different exact measured P137 mode raw")
    return fields, c


def mode_raw(mode, row):
    data = " ".join(f"{key}={row['counts'][key]}" for key in row["fields"]).encode("ascii")
    return terminal(mode) + data + b"\n"


def run_native_modes(gate, binary, scope, elf, view, want, direct):
    commands = {}
    total = 0
    for mode, argv in MODE_ARGS.items():
        cmd = (binary, *argv)
        raw = gate.step(f"mounted-simulate-{mode.replace('_', '-')}", cmd, timeout=45).encode("utf-8")
        bind = want["modes"][mode]
        fields, counts = shape(mode, raw, bind)
        require(scope.sha(binary) == elf, "actual shared executable changed between mounted cases")
        alt = next(k for k in MODE_ARGS if k != mode)
        key = "promoted_at" if mode == "distinct_line" else "other_intake_at"
        invalid = counts["old_eject_at"] if mode == "distinct_line" else counts["old_public_pay_at"]
        negative = scope.rejected(lambda candidate: shape(mode, candidate, bind), {
            "duplicate_pass": raw + raw,
            "changed_checks": raw.replace(f" checks={counts['checks']} ".encode(),
                                          f" checks={counts['checks'] + 1} ".encode(), 1),
            "wrong_mode": raw.replace(terminal(mode), terminal(alt), 1),
            "younger_on_older_protected_edge": raw.replace(f" {key}={counts[key]}".encode(),
                                                           f" {key}={invalid}".encode(), 1),
        })
        view["modes"][mode] = {"argv": list(argv), "fields": list(fields), "counts": counts, "checks": counts["checks"],
                               "stdout_sha256": digest(raw), "binary_sha256": elf, "rejected_raw_controls": negative}
        commands[mode] = list(map(str, cmd))
        total += counts["checks"]
    require(total == direct["native_checks"] and len(commands) == 2,
            "distinct processes did not match the actual mounted-only total")
    view["native_process_count"] = len(commands)
    return {"checks": total}, commands


def validate_compile(origin, cxx, raw, graph):
    compiled = origin.compile_actions(raw, cxx, graph)
    required = {DRIVER_STEM + ".o", "p2_golden_ref.o", MODEL + "__ALL.o"}
    actual = set()
    for line in raw.splitlines():
        if not line.startswith(str(cxx) + " "):
            continue
        args = shlex.split(line)
        target = args[args.index("-o") + 1]
        if "-c" in args and target in required:
            require([x for x in args if re.fullmatch(r"-O(?:[0-3sfgz]|fast)", x)] == ["-O0"],
                    "actual P137 driver/RTL compile did not use measured -O0")
            actual.add(target)
    require(actual == required and len(compiled) == 5, "wrong actual named native object set")
    return compiled


def seal(context):
    d = DIRECT
    require(isinstance(d, dict), "actual P137 buffered source/model/two-mode native evidence is not sealed")
    _, _, baseline, p129, _, _, _, span, p118, roles, implicit, _, _ = context
    require(d.get("scope") == SCOPE and d.get("parent") == PARENT and d.get("explicit_count") == len(roles)
            and d.get("advisories") == list(p118.ADVISORIES)
            and all(OID.fullmatch(d.get(k, "")) for k in ("canonical_source", "canonical_tree"))
            and DIGEST.fullmatch(d.get("ordered_hdl_sha256", ""))
            and d["ordered_hdl_sha256"] != baseline["ordered_hdl_sha256"]
            and set(d.get("added_source_blobs", {})) == set(ADDED)
            and all(OID.fullmatch(x) for x in d["added_source_blobs"].values())
            and p129.canonical_keys(tracked_keys(context)) == d.get("tracked_keys_sha256")
            and DIGEST.fullmatch(d.get("tracked_manifest_sha256", ""))
            and set(d.get("added_source_sha256", {})) == set(ADDED)
            and d["added_source_sha256"][POLICY] == POLICY_SHA
            and set(d.get("added_generated_sha256", {})) == set(NEW_SOURCES)
            and set(d.get("added_projection_stdout_sha256", {})) == set(DERIVES)
            and all(DIGEST.fullmatch(value) for key in ("added_source_sha256", "added_generated_sha256",
                                                      "added_projection_stdout_sha256") for value in d[key].values())
            and set(d.get("profiles", {})) == {"mounted"}, "unsealed P137 physical source or profile provenance")
    p = d["profiles"]["mounted"]
    hashes = ("archive_sha256", "archive_member_ledger_sha256", "archive_manifest_sha256",
              "raw_exit_ledger_sha256", "strict_argv_sha256", "strict_inputs_sha256", "strict_stdout_sha256",
              "header_sha256", "verfiles_sha256", "binary_sha256", "actual_opened_sha256",
              "rtl_unity_graph_sha256", "exact_same_slot_overrides_sha256")
    stage = ("sha256", "manifest_sha256", "members_sha256", "verified_member_ledger_sha256")
    prior = baseline["profiles"]["mounted"]
    require(p["direct_build_kind"] == "asserted-rtl-static-libraries-plus-fresh-strict-driver-link"
            and p["parameters"] == [] and p["opened_count"] == len(roles) + len(implicit) + len(span.VERILATOR_OPENED)
            and set(p["modes"]) == set(MODE_ARGS) and all(DIGEST.fullmatch(p.get(k, "")) for k in hashes)
            and p["strict_stdout_sha256"] == digest(b"") and p["archive_count"] > 0
            and set(p["model_origins"]) == {"translated_rtl", "compiled_libraries"}
            and all(row["archive_count"] > 0 and all(DIGEST.fullmatch(row.get(k, "")) for k in stage)
                    for row in p["model_origins"].values())
            and p["model_origins"] != prior["model_origins"] and p["binary_sha256"] != prior["binary_sha256"]
            and p["header_sha256"] != prior["header_sha256"] and p["actual_opened_sha256"] != prior["actual_opened_sha256"]
            and p["start_available_bytes"] >= START and p["min_available_bytes"] >= ABORT
            and 0 < p["max_logical_artifact_bytes"] < CAP, "wrong actual P137 mounted provenance")
    focused = d["separate_evidence"]
    require(set(focused) == set(SEPARATE_DV)
            and all(row["checks"] == UNIT_COUNTS[key] and row["credited_to_mounted"] is False
                    and row["archive_count"] > 0
                    and row["fixture_sha256"] == d["added_source_sha256"][SEPARATE_DV[key]]
                    and all(DIGEST.fullmatch(row.get(k, "")) for k in
                            (*stage, "executable_sha256", "stdout_sha256", "input_manifest_sha256"))
                    for key, row in focused.items()), "missing separate actual policy or guard sequence evidence")
    total = 0
    for mode, argv in MODE_ARGS.items():
        row = p["modes"][mode]
        require(row["argv"] == list(argv) and row["exit_code"] == 0, "nonactual P137 mode")
        _, c = shape(mode, mode_raw(mode, row), row)
        total += c["checks"]
    require(total == d["native_checks"], "separate units or wrong modes mixed into mounted coverage")
    return d


def verify(args, out, report, context, direct, paths, pins):
    engine = read_engine(context[0])
    engine.TOP, engine.MODEL, engine.DRIVER, engine.STEPS = TOP, MODEL, DRIVER, STEPS
    engine.project = lambda _view, gate, folder, python, paths: project(context, gate, folder, python, paths)
    p131 = context[1][1][0]
    base = context[2]
    expanded = dict(direct, generated_sha256={
        **base["generated_sha256"], **direct["added_generated_sha256"]
    }, projection_stdout_sha256={
        **base["projection_stdout_sha256"], **direct["added_projection_stdout_sha256"]
    })
    engine.verify(args, out, report, (p131, *context[1:]), expanded, paths, pins)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--verify-seal-only", action="store_true")
    p.add_argument("--out-dir", type=Path)
    p.add_argument("--verilator", default="verilator")
    p.add_argument("--make", default="make")
    a = p.parse_args()
    if a.verify_seal_only == (a.out_dir is not None):
        p.error("choose --verify-seal-only or --out-dir")
    out = None
    report = {"schema_version": 1, "outcome": "fail", "scope": ASSUMPTIONS, "steps": {},
              "storage": {}, "profiles": {}, "bound_inherited_workflow_sha256": P135_SHA}
    try:
        require(isinstance(DIRECT, dict), "actual P137 paired-home-buffer source/model/native evidence is not sealed")
        context = load_context()
        bound = seal(context)
        paths, pins = source_roles(context, bound)
        if a.verify_seal_only:
            print("P137 exact single-transport paired ingress archive and source seals match")
            return 0
        target = a.out_dir.resolve()
        require(a.out_dir.absolute() == target and SAFE.fullmatch(str(target))
                and not target.is_relative_to(ROOT), "choose a canonical absolute out-of-tree output")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "fresh empty output required")
        out = target
        report["bound_direct"] = bound
        report["storage"].update(required_initial_free_bytes=START, sampled_abort_bytes=ABORT,
                                 persistent_free_floor_bytes=FLOOR, artifact_cap_bytes=CAP)
        verify(a, out, report, context, bound, paths, pins)
        report["outcome"] = "pass"
        body = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode("utf-8")
        scope = context[6]
        ledger = {f.relative_to(out).as_posix(): scope.sha(scope.regular(f))
                  for f in out.rglob("*") if f.is_file()}
        ledger["summary.json"] = digest(body)
        scope.write(out / "verification.sha256",
                    "".join(f"{h}  {key}\n" for key, h in sorted(ledger.items())).encode("ascii"))
        scope.write(out / "summary.json", body)
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError,
            subprocess.SubprocessError, tarfile.TarError) as exc:
        report.update(outcome="fail", error=str(exc))
        if out is not None:
            try:
                with (out / "summary.failed.json").open("x", encoding="utf-8") as stream:
                    json.dump(report, stream, sort_keys=True, indent=2)
                    stream.write("\n")
            except OSError as failure:
                print(f"P137 failure receipt: {failure}", file=sys.stderr)
        print(f"P137 paired-home-buffer gate: {exc}", file=sys.stderr)
        return 1
    print("P137 paired-home-buffer gate PASS: fresh one asserted mount and two isolated process modes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
