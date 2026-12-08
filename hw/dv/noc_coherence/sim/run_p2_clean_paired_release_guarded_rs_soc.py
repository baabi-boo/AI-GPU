#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh optional P135 whole-line clean paired release through the actual P2 mount."""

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
NATIVE_ROLE = f"{DV}/run_p2_clean_paired_release_guarded_rs_soc.py"
P133 = f"{DV}/run_p2_clean_paired_permission_guarded_rs_soc.py"
P133_SHA = "75b78c85dfb10e7c2378e4747d8d63478af2273bba16b29ee0da029eaee5db29"
PARENT = "6b20fc11555ac8abc75465315986ba3aabdd4707"
POLICY = "hw/rtl/coherence/dir/VX_l2_clean_paired_release_policy_pkg.sv"
POLICY_SHA = "b65bd28f82bed7e3cc1330d4faaced9aed2611c1636f8908d7c106e01334a89d"
PROJECTORS = {
    "mount": f"{SCRIPT}/derive_p135_clean_paired_release_mount.py",
    "board": f"{DV}/derive_p135_paired_release_board.py",
    "driver": f"{DV}/derive_p135_paired_permission_release_cpp.py",
}
OVERLAYS = (POLICY, *PROJECTORS.values())
SEPARATE_DV = (f"{DV}/tb_l2_clean_paired_release_policy.sv",)
POLICY_UNIT_SHA = "0e251e5133c2eae6a3ecae9b5b42652ac646329d36c5e1899ba60f8f3006f0ec"
ADDED = (*OVERLAYS, *SEPARATE_DV)
TOP = "tb_p2_clean_paired_release_guarded_rs_soc_top"
MODEL = "V" + TOP
DRIVER_STEM = TOP
GOLD = f"{DV}/p2_golden_ref.cpp"
DERIVED = "derived/clean-paired-release"
GUARD = f"{DERIVED}/mount/VX_p2_clean_paired_release_core_guard.sv"
MESH = f"{DERIVED}/mount/VX_p2_clean_paired_release_mesh_channel.sv"
DIR = f"{DERIVED}/mount/VX_l2_clean_paired_release_dir.sv"
COORD = f"{DERIVED}/mount/VX_l2_clean_paired_release_coordinator.sv"
SLICE = f"{DERIVED}/mount/VX_l2_clean_paired_release_slice.sv"
VECTORS = f"{DERIVED}/mount/VX_p2_clean_paired_release_rs_slices_top.sv"
SOC = f"{DERIVED}/mount/VX_p2_clean_paired_release_guarded_rs_soc_top.sv"
BOARD = f"{DERIVED}/board/{TOP}.sv"
DRIVER = f"{DERIVED}/dv/{TOP}.cpp"
NEW_SOURCES = (GUARD, MESH, DIR, COORD, SLICE, VECTORS, SOC, BOARD, DRIVER)
MODE_ARGS = {"mounted": ()}
PROFILES = {"mounted": ("mounted",)}
PARAMETERS = {"mounted": ()}
TERMINAL = b"PASS p2_clean_paired_release_guarded_rs_soc_mounted "
MODE_FIELDS = tuple("""
checks cycles declarations core_take core_pay routed order_alloc order_retire ejection
shared paired_ack partial_nack partial_status local_errors storage_take storage_pay
p2_read backing_read foreground_read typed_read phy_read phy_pay phy_read_lanes autonomous_refresh_lanes
bank_installs warm_bank_reads dir_take dir_pay dir_lookup dir_lookup_way_reads dir_write dir_verify_reads
dir_verified paired_dir_writes paired_dir_verified dir_already dir_way data_lower_row data_upper_row
core1_pair_row partial_before_row partial_after_row both_owner_row survivor_row final_row
partial_dir_pay_at partial_public_pay_at first_write_at first_verified_at first_dir_pay_at first_eject_at
first_public_pay_at first_public_hold survivor_accepted_at after_eject_block
last_write_at last_verified_at last_public_pay_at peer_public_pay_at lower_phy_pay_at
""".split())
STEPS = ("mounted-lint", "mounted-translate", "mounted-strict-driver", "mounted-compile",
         "mounted-simulate-mounted")
DERIVES = tuple("derive-paired-release-" + key for key in PROJECTORS)
SCOPE = "fresh-optional-paired-clean-atomic-release-real-p2-rs"
ASSUMPTIONS = ("Opt-in real die-zero P2 mounted SRAM/coordinator and modeled RS. One aligned "
               "mask11 clean PUTS affects both old requester bits through one checked row edit "
               "and true same-way verify; no storage request, dirty/snoop/default/physical "
               "capability, or separate policy-test credit.")
FLOOR, CAP = 10 << 30, 384 << 20
ABORT, START = FLOOR + (128 << 20), FLOOR + (512 << 20)
SAFE = re.compile(r"/[A-Za-z0-9_./+\-]+")
DIGEST = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")

# Installed only after independently reading the exact direct source, HDL
# translation, compile and mounted link archive. No files/processes before it.
DIRECT = {'added_generated_sha256': {'derived/clean-paired-release/board/tb_p2_clean_paired_release_guarded_rs_soc_top.sv': 'a15fc20f5bbc28ccf58a3027dad0c9218d4e99765077c5420697596aea7ef568',
                            'derived/clean-paired-release/dv/tb_p2_clean_paired_release_guarded_rs_soc_top.cpp': '4411da1513407bc5238ed3de40d347f1f17d4171bc7b617c21004464476001f9',
                            'derived/clean-paired-release/mount/VX_l2_clean_paired_release_coordinator.sv': 'a7ed0dbece11dcc789d6c8349a70dd745cd09be6782f5b5609d963be3cce3b4a',
                            'derived/clean-paired-release/mount/VX_l2_clean_paired_release_dir.sv': '436ad330aed6875dbcc517a1f403191b79f20b79125b19ff60ca622a095687d5',
                            'derived/clean-paired-release/mount/VX_l2_clean_paired_release_slice.sv': 'bb69d7d580dde0709dc76d89f301f619be334278e67f4ae6ad84849dc14a7ff1',
                            'derived/clean-paired-release/mount/VX_p2_clean_paired_release_core_guard.sv': 'ee3db96d7c01f61a0518e8f544e30e97ddd9238dbba9ab2327f71c449cf54313',
                            'derived/clean-paired-release/mount/VX_p2_clean_paired_release_guarded_rs_soc_top.sv': '15a3291172fab1143734125b33ca968804d395dee2fe2e9956fb52ca0bbe26ed',
                            'derived/clean-paired-release/mount/VX_p2_clean_paired_release_mesh_channel.sv': '4613c5dd66a02da817eae25e22c1b16554b196384efc40dd34f063678bf3bbbf',
                            'derived/clean-paired-release/mount/VX_p2_clean_paired_release_rs_slices_top.sv': '1ab34b273f3a045481da53b78d49330156e88dfaf5dd820b19d8755bea8090b5'},
 'added_projection_stdout_sha256': {'derive-paired-release-board': '6ef82d9585dca1c76d5ae7c85cf80742c922516a04ab9b405a789eb3756018d2',
                                    'derive-paired-release-driver': '49251339cb50a580f1ba8c97f41fa6954a96d60d574ed6c2fc89f11ae7634c5c',
                                    'derive-paired-release-mount': '8f2e5d3f77f2d4c35061cbe8c41349631693744ebf47e1100c2bd5df5ea60dab'},
 'added_source_sha256': {'hw/dv/noc_coherence/sim/derive_p135_paired_permission_release_cpp.py': '811567a84ce9cd57033a47ae81c061d6bd6e60ba40fd90405e67bc6ebd5f1a03',
                         'hw/dv/noc_coherence/sim/derive_p135_paired_release_board.py': '6095fb4d503f0904a13c2da5beda4c3d28bd41cde4b6aecd43c72eca5c28ba48',
                         'hw/dv/noc_coherence/sim/tb_l2_clean_paired_release_policy.sv': '0e251e5133c2eae6a3ecae9b5b42652ac646329d36c5e1899ba60f8f3006f0ec',
                         'hw/rtl/coherence/dir/VX_l2_clean_paired_release_policy_pkg.sv': 'b65bd28f82bed7e3cc1330d4faaced9aed2611c1636f8908d7c106e01334a89d',
                         'hw/scripts/derive_p135_clean_paired_release_mount.py': '6e4cf0d245362bbee0d967c24f06aebd5c98a7402f16144cc2ff3712a4a80610'},
 'advisories': ['11fbe6e5b6a2ebcd1fe0dc3be7a1f3f097acb8c672d1247596d626e52dcc01c5',
                'c619e5a99cc6390b1c7628e79dcf8bb7e7221a75671338036440ed058b9ccb78',
                '2026bb11944d5ee2dfaf7ac0c2ead4c270f62aaaaafd7895cb07fe9b3bce89c4'],
 'canonical_source': 'cc1774f4144fd8422b3a848785da2df7b7ad7b00',
 'canonical_tree': 'e879c5ae1c188e82223a6a25523876e40b73345d',
 'explicit_count': 71,
 'native_checks': 66874,
 'ordered_hdl_sha256': 'e34d6c04122e91958b10f21306c1265ced035c171c18e0526b48fa61fb79e86f',
 'overlay_blobs': {'hw/dv/noc_coherence/sim/derive_p135_paired_permission_release_cpp.py': 'b547fc97ff9a385c5d914964bbe4860ff37dd215',
                   'hw/dv/noc_coherence/sim/derive_p135_paired_release_board.py': '9741fd72b5a1951243c8edda7849bd85922eb5d3',
                   'hw/rtl/coherence/dir/VX_l2_clean_paired_release_policy_pkg.sv': '826ed92dcadf0cb4a761175ea594a0095440561a',
                   'hw/scripts/derive_p135_clean_paired_release_mount.py': '254ad7428e181b483a92d3abd88144b19e744ddd'},
 'parent': '6b20fc11555ac8abc75465315986ba3aabdd4707',
 'profiles': {'mounted': {'actual_opened_sha256': '901d81c44b29212b3d7ad8016533041ab6219d14cc496a842ac087055c27f24a',
                          'archive_count': 17,
                          'archive_manifest_sha256': '9faa7663d8c7c96210b358026378ff7ed11e62defed807896768769a32d2f879',
                          'archive_member_ledger_sha256': '376aac24666c2e49d8c251c054ffce4baf9cc30228ac43b71a517775b978b317',
                          'archive_sha256': '859a2fd5112bdb4db81a925599df0ff72a19e6ae7070081e63837481730fd325',
                          'binary_sha256': '4809411cacc7b39c79e85e76aa866358faca1616c460b83d1db1b92bcd33b4d1',
                          'direct_build_kind': 'asserted-rtl-static-libraries-plus-fresh-strict-driver-link',
                          'exact_same_slot_overrides_sha256': '7e4ce68ef19416e6f4265ab5ad59eaaaab19d1cb4612aea671003de228d05869',
                          'header_sha256': 'ae3ce012ceb55cd35f5c5b7a1b49c26cc50f747d9be76197c31b23472e9fd003',
                          'max_logical_artifact_bytes': 245655506,
                          'min_available_bytes': 11060408320,
                          'model_origins': {'compiled_libraries': {'archive_count': 114,
                                                                   'manifest_sha256': '893e3dc6a4d02dd39cafbe715027d375c601d91fee2e85bd747da627086ed9e6',
                                                                   'members_sha256': 'f240cffd189302033a881bf80c1d29431324df18cd4422e1c6ac62ee5494a54d',
                                                                   'sha256': '31965d066fb8ab2ea924a3e1956911ac69c8d2bd13f449af15f466079f71cad0',
                                                                   'verified_member_ledger_sha256': '055a601c4ff00400f0cb3604299668ee6edea52900f9d14fe284f276af582c0b'},
                                            'translated_rtl': {'archive_count': 100,
                                                               'manifest_sha256': '0df287346a5888625a8d49d764d9e1a07e8831fc3d6bb1eaa8d6854f75ec4125',
                                                               'members_sha256': '12aa2b4ebd1a5612d70da67a97a6492229514440cf1dd8a812f22be7fb01353b',
                                                               'sha256': '04bf63a0a7877037c8894c4eb56a1a587524ba34f0f0eb45771f38f8bfb8d12d',
                                                               'verified_member_ledger_sha256': '0bd3580b09a7573348d0ee86e77dc142eab151dcaee4beb3a14d33f87c22cd5c'}},
                          'modes': {'mounted': {'argv': [],
                                                'counts': {'after_eject_block': 8,
                                                           'autonomous_refresh_lanes': 15,
                                                           'backing_read': 3,
                                                           'bank_installs': 3,
                                                           'both_owner_row': 32895,
                                                           'checks': 66874,
                                                           'core1_pair_row': 32890,
                                                           'core_pay': 11,
                                                           'core_take': 11,
                                                           'cycles': 728,
                                                           'data_lower_row': 4,
                                                           'data_upper_row': 5,
                                                           'declarations': 1,
                                                           'dir_already': 1,
                                                           'dir_lookup': 9,
                                                           'dir_lookup_way_reads': 36,
                                                           'dir_pay': 9,
                                                           'dir_take': 9,
                                                           'dir_verified': 7,
                                                           'dir_verify_reads': 7,
                                                           'dir_way': 0,
                                                           'dir_write': 7,
                                                           'ejection': 9,
                                                           'final_row': 0,
                                                           'first_dir_pay_at': 583,
                                                           'first_eject_at': 597,
                                                           'first_public_hold': 9,
                                                           'first_public_pay_at': 607,
                                                           'first_verified_at': 582,
                                                           'first_write_at': 579,
                                                           'foreground_read': 3,
                                                           'last_public_pay_at': 719,
                                                           'last_verified_at': 699,
                                                           'last_write_at': 696,
                                                           'local_errors': 2,
                                                           'lower_phy_pay_at': 193,
                                                           'order_alloc': 9,
                                                           'order_retire': 9,
                                                           'p2_read': 3,
                                                           'paired_ack': 2,
                                                           'paired_dir_verified': 2,
                                                           'paired_dir_writes': 2,
                                                           'partial_after_row': 32891,
                                                           'partial_before_row': 32891,
                                                           'partial_dir_pay_at': 483,
                                                           'partial_nack': 1,
                                                           'partial_public_pay_at': 501,
                                                           'partial_status': 6,
                                                           'peer_public_pay_at': 192,
                                                           'phy_pay': 3,
                                                           'phy_read': 3,
                                                           'phy_read_lanes': 11,
                                                           'routed': 9,
                                                           'shared': 6,
                                                           'storage_pay': 6,
                                                           'storage_take': 6,
                                                           'survivor_accepted_at': 608,
                                                           'survivor_row': 32885,
                                                           'typed_read': 3,
                                                           'warm_bank_reads': 3},
                                                'exit_code': 0,
                                                'fields': ['checks',
                                                           'cycles',
                                                           'declarations',
                                                           'core_take',
                                                           'core_pay',
                                                           'routed',
                                                           'order_alloc',
                                                           'order_retire',
                                                           'ejection',
                                                           'shared',
                                                           'paired_ack',
                                                           'partial_nack',
                                                           'partial_status',
                                                           'local_errors',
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
                                                           'paired_dir_writes',
                                                           'paired_dir_verified',
                                                           'dir_already',
                                                           'dir_way',
                                                           'data_lower_row',
                                                           'data_upper_row',
                                                           'core1_pair_row',
                                                           'partial_before_row',
                                                           'partial_after_row',
                                                           'both_owner_row',
                                                           'survivor_row',
                                                           'final_row',
                                                           'partial_dir_pay_at',
                                                           'partial_public_pay_at',
                                                           'first_write_at',
                                                           'first_verified_at',
                                                           'first_dir_pay_at',
                                                           'first_eject_at',
                                                           'first_public_pay_at',
                                                           'first_public_hold',
                                                           'survivor_accepted_at',
                                                           'after_eject_block',
                                                           'last_write_at',
                                                           'last_verified_at',
                                                           'last_public_pay_at',
                                                           'peer_public_pay_at',
                                                           'lower_phy_pay_at'],
                                                'stdout_sha256': '6d1fea2a582e726b7183b9ef362f698619a7792b12f697339f8e5e2b0091155a'}},
                          'opened_count': 88,
                          'parameters': [],
                          'raw_exit_ledger_sha256': '9b3868a06c89a24cd7e3d70aaede2518f3f6365ee2deedb498beb8402c1f09fc',
                          'rtl_unity_graph_sha256': '5e7d3763774c03f9c90303603d7469ed7b9607780fc809408300b2dbdf657ce7',
                          'start_available_bytes': 11330220032,
                          'strict_argv_sha256': '02fb5dcafd73765980389e40f018583eedabc9ca627411a812fb87cad3b7463e',
                          'strict_inputs_sha256': 'c36ab68baa4802612c2dc40df9b614c65e7cca86313577d074ff5f1dd9d84108',
                          'strict_stdout_sha256': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
                          'verfiles_sha256': '0733dd0509a78d5a0cc5c61d13bee30d71d3d29fd80d41a930544791683f961a'}},
 'scope': 'fresh-optional-paired-clean-atomic-release-real-p2-rs',
 'separate_dv_blobs': {'hw/dv/noc_coherence/sim/tb_l2_clean_paired_release_policy.sv': 'b592456a7aa1fab87e186f1bfbf1136b008b2c16'},
 'separate_policy_evidence': {'archive_count': 29,
                              'binary_sha256': 'c29f448b0a620563874f933271ac5bc84bba363a032db7c48db7f52f195bd37e',
                              'checks': 135,
                              'credited_to_mounted': False,
                              'fixture_sha256': '0e251e5133c2eae6a3ecae9b5b42652ac646329d36c5e1899ba60f8f3006f0ec',
                              'input_manifest_sha256': '66601ff5cf3541a2affd3a5abc49d074c9a7f8b5f29778f7a337eae7859574d0',
                              'manifest_sha256': '87b13693627c38d419391b50270a8d3d87ab74e5860acfbf1a9ecb768cea6a26',
                              'members_sha256': 'fefbb1415f4b5c56a84049d98f601ae7ebec70ed955343054b6d3deea905d0b6',
                              'sha256': 'e0d1a0be483fc954dd73aa987fdc0390a35c8a7ca9ce8d01e4bf746898620dcc',
                              'stdout_sha256': '114a7f98f2b4f14a57e19674ed002f1e479f16df4c35abdd3d63dae9d6c77c3d',
                              'verified_member_ledger_sha256': 'be6e8f11c7c0c18bd238856141e6fd882b3290ed10191aa4d8f3f24825de410b'},
 'tracked_keys_sha256': 'bbbf2957b438a8f22b6de92c74a518d2fb2216ab142556c8027b7157c7042c87',
 'tracked_manifest_sha256': 'cb69a979a29dee8260ff882784534b40691600e76bc0985e053c0d3ebe93e3e2'}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(raw):
    return sha256(raw).hexdigest()


def read_p133(*, execution_only=False):
    path = ROOT / P133
    raw = path.read_bytes()
    require(path.resolve(strict=True) == path and digest(raw) == P133_SHA,
            "changed published P133 nominal configured workflow")
    if execution_only:
        # Its named engine is reused unchanged except for the field targeted
        # by one negative raw-output control. The historical P133 module,
        # seals, projectors, source, and normal entry point stay untouched.
        before = b'''f" last_permission={counts['last_permission']}".encode(),
                                          b" last_permission=1"'''
        after = b'''f" final_row={counts['final_row']}".encode(),
                                          b" final_row=1"'''
        require(raw.count(before) == 1 and after not in raw, "unexpected P133 negative-control anchor")
        adapted = raw.replace(before, after, 1)
        require(adapted.replace(after, before, 1) == raw, "P133 verification-engine inverse failed")
        raw = adapted
    previous = ModuleType("_p135_pinned_p133")
    previous.__file__ = str(path)
    exec(compile(raw, str(path), "exec", dont_inherit=True), vars(previous))
    require(previous.ROOT == ROOT and previous.RUNNER == path and previous.NATIVE_ROLE == P133,
            "wrong exact P133 source root")
    return previous


def load_context():
    previous = read_p133()
    frozen = previous.load_context()
    nominal = previous.seal(frozen)
    p131, _, _, p129, native, origin, scope, span, p118, before, implicit, prefix, prior = frozen
    positions = {
        previous.GUARD: GUARD, previous.MESH: MESH, previous.DIR: DIR, previous.COORD: COORD,
        previous.SLICE: SLICE, previous.VECTORS: VECTORS, previous.SOC: SOC, previous.BOARD: BOARD,
    }
    require(len(before) == 70 and len(set(before)) == 70 and len(implicit) == 14
            and len(prefix) == 33 and len(prior) == 42 and set(positions) <= set(before)
            and before.index(previous.ROW) < before.index(p131.POLICY) and before.count(p131.POLICY) == 1
            and previous.LANE in before and previous.STORAGE in before
            and not ({previous.LANE, previous.STORAGE} & positions.keys())
            and len(span.VERILATOR_OPENED) == 3
            and (span.FLOOR, span.CAP, span.ABORT, span.START) == (FLOOR, CAP, ABORT, START),
            "wrong existing P133 mounted RTL and verified resource boundary")
    roles = tuple(role for old in before
                  for role in ((old, POLICY) if old == p131.POLICY else (positions.get(old, old),)))
    require(len(roles) == len(set(roles)) == 71 and not set(roles) & set(implicit),
            "wrong exact P135 compiled source roles")
    prefix = (*prefix, *DERIVES)
    plan = (*prefix, *STEPS, *prior[-4:])
    require(len(plan) == len(set(plan)) == 45, "wrong exact P135 named process plan")
    scope.PLAN = plan
    native.TOP, native.MODEL, native.DRIVER = TOP, MODEL, DRIVER
    origin.TOP, origin.MODEL, origin.DRIVER = TOP, MODEL, DRIVER
    origin.HDL, origin.IMPLICIT = roles, implicit
    return previous, frozen, nominal, p129, native, origin, scope, span, p118, roles, implicit, prefix, plan


def tracked_keys(context):
    old, frozen = context[:2]
    return old.tracked_keys(frozen) | {P133, *ADDED}


def source_roles(context, direct, *, runner=True):
    previous, frozen, nominal, p129, _, _, scope, span, _, _, _, _, _ = context
    sources, pins = previous.source_roles(frozen, nominal)
    extra = {role: scope.regular(ROOT / role) for role in ADDED}
    require(not sources.keys() & extra.keys() and scope.stamp(extra) == direct["added_source_sha256"]
            and {role: scope.blob(extra[role]) for role in OVERLAYS} == direct["overlay_blobs"]
            and {role: scope.blob(extra[role]) for role in SEPARATE_DV} == direct["separate_dv_blobs"],
            "wrong actual independent P135 source definitions")
    sources.update(extra)
    pins.update(scope.stamp(extra))
    require(set(sources) == tracked_keys(context)
            and p129.canonical_keys(sources) == direct["tracked_keys_sha256"]
            and span.manifest_sha(pins) == direct["tracked_manifest_sha256"]
            and all(SAFE.fullmatch(str(path)) for path in sources.values()), "unbound P135 tracked closure")
    if runner:
        require(RUNNER == ROOT / NATIVE_ROLE, "wrong P135 named gate input")
        sources[NATIVE_ROLE] = scope.regular(RUNNER)
        pins[NATIVE_ROLE] = scope.sha(RUNNER)
    return sources, pins


def project(context, gate, out, python, paths):
    previous, frozen_context, nominal, _, _, _, scope, _, _, _, _, _, _ = context
    base, older = previous.project(frozen_context, gate, out, python, paths)
    require(scope.stamp(base) == nominal["generated_sha256"]
            and older == nominal["projection_stdout_sha256"], "wrong exact regenerated P133 ancestry")
    (out / DERIVED).mkdir()
    argv = {
        "mount": ("--policy", paths[POLICY], "--guard", base[previous.GUARD], "--mesh", base[previous.MESH],
                  "--directory", paths[previous.DIR], "--coordinator", paths[previous.COORD],
                  "--slice", paths[previous.SLICE], "--slices", base[previous.VECTORS], "--top", base[previous.SOC],
                  "--out-dir", (out / GUARD).parent),
        "board": ("--source", base[previous.BOARD], "--out-dir", (out / BOARD).parent),
        "driver": (base[previous.DRIVER], (out / DRIVER).parent),
    }
    receipts = dict(older)
    for (key, role), step in zip(PROJECTORS.items(), DERIVES):
        raw = gate.step(step, (python, "-I", "-S", "-B", paths[role], *argv[key]), timeout=35)
        receipts[step] = digest(raw.encode("utf-8"))
    added = {role: scope.regular(out / role) for role in NEW_SOURCES}
    require({p.relative_to(out).as_posix() for p in (out / DERIVED).rglob("*") if p.is_file()} == set(added),
            "wrong exact fresh P135 derived source inventory")
    return {**base, **added}, receipts


def shape(mode, raw, bound=None):
    require(mode == "mounted" and isinstance(raw, bytes) and raw.startswith(TERMINAL)
            and raw.endswith(b"\n") and raw.count(b"\n") == 1, "wrong sole mounted P135 result")
    words = raw[len(TERMINAL):-1].decode("ascii").split(" ")
    pairs = [re.fullmatch(r"([a-z][a-z0-9_]+)=(0|[1-9][0-9]*)", item) for item in words]
    require(all(pairs) and tuple(r[1] for r in pairs) == MODE_FIELDS, "wrong P135 raw counter schema")
    c = {r[1]: int(r[2]) for r in pairs}
    require(c["checks"] > 0 and c["cycles"] > 0 and c["declarations"] == 1
            and c["core_take"] == c["core_pay"] == c["routed"] + c["local_errors"]
            and c["routed"] == c["order_alloc"] == c["order_retire"] == c["ejection"]
                == c["dir_take"] == c["dir_pay"] == c["dir_lookup"]
            and c["routed"] == c["shared"] + c["paired_ack"] + c["partial_nack"]
            and c["paired_ack"] == c["paired_dir_writes"] == c["paired_dir_verified"] == 2
            and c["partial_nack"] == 1 and c["partial_status"] == 6 and c["local_errors"] == 2
            and c["shared"] == c["storage_take"] == c["storage_pay"] == c["bank_installs"] + c["warm_bank_reads"]
            and c["bank_installs"] == c["p2_read"] == c["backing_read"] == c["foreground_read"]
                == c["typed_read"] == c["phy_read"] == c["phy_pay"] > 0
            and c["warm_bank_reads"] > 0 and c["phy_read_lanes"] == 11
            and 0 <= c["autonomous_refresh_lanes"] <= 15
            and 4 * c["dir_lookup"] == c["dir_lookup_way_reads"]
            and c["dir_write"] == c["dir_verify_reads"] == c["dir_verified"]
            and c["dir_verified"] + c["dir_already"] + c["partial_nack"] == c["dir_pay"],
            "actual paired, partial, local, storage or directory debt totals diverged")
    require(0 <= c["dir_way"] < 4 and (c["data_lower_row"], c["data_upper_row"]) == (4, 5)
            and (c["core1_pair_row"], c["partial_before_row"], c["partial_after_row"],
                 c["both_owner_row"], c["survivor_row"], c["final_row"])
                == (0x807A, 0x807B, 0x807B, 0x807F, 0x8075, 0)
            and 0 < c["peer_public_pay_at"] < c["lower_phy_pay_at"] < c["partial_dir_pay_at"]
            and c["partial_dir_pay_at"] < c["partial_public_pay_at"] < c["first_write_at"]
            and c["first_write_at"] < c["first_verified_at"] < c["first_dir_pay_at"] < c["first_eject_at"]
            and c["first_eject_at"] < c["first_public_pay_at"] < c["survivor_accepted_at"]
            and c["survivor_accepted_at"] < c["last_write_at"] < c["last_verified_at"]
            and c["last_verified_at"] < c["last_public_pay_at"] <= c["cycles"]
            and c["first_public_hold"] > 0 and c["after_eject_block"] > 0,
            "real one-write paired settlement, sibling retention or public-pay line fence diverged")
    if bound is not None:
        require(bound["fields"] == list(MODE_FIELDS) and c == bound["counts"]
                and digest(raw) == bound["stdout_sha256"], "different exact P135 measured raw")
    return MODE_FIELDS, c


def mode_raw(row):
    fields = " ".join(f"{word}={row['counts'][word]}" for word in row["fields"]).encode("ascii")
    return TERMINAL + fields + b"\n"


def seal(context):
    new = DIRECT
    require(isinstance(new, dict), "actual P135 mounted source/model/driver archive is not yet sealed")
    _, _, nominal, p129, _, _, _, span, p118, roles, implicit, _, _ = context
    require(new.get("scope") == SCOPE and new.get("parent") == PARENT and new.get("explicit_count") == len(roles)
            and new.get("advisories") == list(p118.ADVISORIES)
            and all(OID.fullmatch(new.get(k, "")) for k in ("canonical_source", "canonical_tree"))
            and DIGEST.fullmatch(new.get("ordered_hdl_sha256", ""))
            and new["ordered_hdl_sha256"] != nominal["ordered_hdl_sha256"]
            and set(new.get("overlay_blobs", {})) == set(OVERLAYS)
            and set(new.get("separate_dv_blobs", {})) == set(SEPARATE_DV)
            and all(OID.fullmatch(v) for key in ("overlay_blobs", "separate_dv_blobs") for v in new[key].values())
            and new.get("tracked_keys_sha256") == p129.canonical_keys(tracked_keys(context))
            and DIGEST.fullmatch(new.get("tracked_manifest_sha256", ""))
            and set(new.get("added_source_sha256", {})) == set(ADDED)
            and new["added_source_sha256"][POLICY] == POLICY_SHA
            and new["added_source_sha256"][SEPARATE_DV[0]] == POLICY_UNIT_SHA
            and set(new.get("added_generated_sha256", {})) == set(NEW_SOURCES)
            and set(new.get("added_projection_stdout_sha256", {})) == set(DERIVES)
            and all(DIGEST.fullmatch(v) for key in ("added_source_sha256", "added_generated_sha256",
                                                  "added_projection_stdout_sha256") for v in new[key].values())
            and set(new.get("profiles", {})) == {"mounted"}, "unsealed P135 source or frontend roles")
    row = new["profiles"]["mounted"]
    hashes = ("archive_sha256", "archive_member_ledger_sha256", "archive_manifest_sha256",
              "raw_exit_ledger_sha256", "strict_argv_sha256", "strict_inputs_sha256", "strict_stdout_sha256",
              "header_sha256", "verfiles_sha256", "binary_sha256", "actual_opened_sha256", "rtl_unity_graph_sha256",
              "exact_same_slot_overrides_sha256")
    stages = ("sha256", "manifest_sha256", "members_sha256", "verified_member_ledger_sha256")
    baseline = nominal["profiles"]["mounted"]
    require(row["direct_build_kind"] == "asserted-rtl-static-libraries-plus-fresh-strict-driver-link"
            and row["parameters"] == [] and row["opened_count"] == len(roles) + len(implicit) + len(span.VERILATOR_OPENED)
            and set(row["modes"]) == {"mounted"} and all(DIGEST.fullmatch(row.get(k, "")) for k in hashes)
            and row["strict_stdout_sha256"] == digest(b"") and row["archive_count"] > 0
            and set(row["model_origins"]) == {"translated_rtl", "compiled_libraries"}
            and all(x["archive_count"] > 0 and all(DIGEST.fullmatch(x.get(k, "")) for k in stages)
                    for x in row["model_origins"].values())
            and row["model_origins"] != baseline["model_origins"] and row["binary_sha256"] != baseline["binary_sha256"]
            and row["start_available_bytes"] >= START and row["min_available_bytes"] >= ABORT
            and 0 < row["max_logical_artifact_bytes"] < CAP, "wrong actual P135 mounted model chain")
    policy = new["separate_policy_evidence"]
    require(policy["checks"] == 135 and policy["credited_to_mounted"] is False
            and policy["fixture_sha256"] == POLICY_UNIT_SHA and policy["archive_count"] == 29
            and all(DIGEST.fullmatch(policy.get(key, "")) for key in (*stages, "binary_sha256",
                                                                     "stdout_sha256", "input_manifest_sha256")),
            "standalone actual policy evidence is missing or mixed into mounted coverage")
    mode = row["modes"]["mounted"]
    require(mode["argv"] == [] and mode["exit_code"] == 0, "no independently credited mounted P135 process")
    _, counts = shape("mounted", mode_raw(mode), mode)
    require(counts["checks"] == new["native_checks"], "separate verification leaked into P135 mounted total")
    return new


def verify(args, out, report, context, direct, paths, pins):
    # Use the already qualified P133 single-profile process and archive engine;
    # its state is an independent module object, configured only for P135.
    engine = read_p133(execution_only=True)
    engine.TOP, engine.MODEL, engine.DRIVER, engine.STEPS = TOP, MODEL, DRIVER, STEPS
    engine.shape = shape
    engine.project = lambda _engine_context, gate, folder, python, files: project(context, gate, folder, python, files)
    p131 = context[1][0]
    nominal = context[2]
    expanded = dict(direct, generated_sha256={
        **nominal["generated_sha256"], **direct["added_generated_sha256"]
    }, projection_stdout_sha256={
        **nominal["projection_stdout_sha256"], **direct["added_projection_stdout_sha256"]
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
              "storage": {}, "profiles": {}, "bound_inherited_workflow_sha256": P133_SHA}
    try:
        require(isinstance(DIRECT, dict), "actual P135 mounted source/model/driver archive is not yet sealed")
        context = load_context()
        direct = seal(context)
        sources, pins = source_roles(context, direct)
        if a.verify_seal_only:
            print("P135 actual atomic paired release source and archived mounted seal match")
            return 0
        target = a.out_dir.resolve()
        require(a.out_dir.absolute() == target and SAFE.fullmatch(str(target))
                and not target.is_relative_to(ROOT), "choose a canonical absolute out-of-tree output")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "fresh empty output directory required")
        out = target
        report["bound_direct"] = direct
        report["storage"].update(required_initial_free_bytes=START, sampled_abort_bytes=ABORT,
                                 persistent_free_floor_bytes=FLOOR, artifact_cap_bytes=CAP)
        verify(a, out, report, context, direct, sources, pins)
        report["outcome"] = "pass"
        body = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode("utf-8")
        scope = context[6]
        ledger = {f.relative_to(out).as_posix(): scope.sha(scope.regular(f))
                  for f in out.rglob("*") if f.is_file()}
        ledger["summary.json"] = digest(body)
        scope.write(out / "verification.sha256",
                    "".join(f"{h}  {key}\n" for key, h in sorted(ledger.items())).encode("ascii"))
        scope.write(out / "summary.json", body)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError,
            subprocess.SubprocessError, tarfile.TarError) as error:
        report.update(outcome="fail", error=str(error))
        if out is not None:
            try:
                with (out / "summary.failed.json").open("x", encoding="utf-8") as stream:
                    json.dump(report, stream, sort_keys=True, indent=2)
                    stream.write("\n")
            except OSError as failure:
                print(f"P135 failure receipt: {failure}", file=sys.stderr)
        print(f"P135 paired release gate: {error}", file=sys.stderr)
        return 1
    print("P135 real paired release gate PASS: fresh one mounted asserted native")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
