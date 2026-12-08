#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh real P136 selected post-write verification fault mount."""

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
NATIVE_ROLE = f"{DV}/run_p2_clean_paired_release_verify_fault.py"
P135 = f"{DV}/run_p2_clean_paired_release_guarded_rs_soc.py"
P135_SHA = "4b35369da45cc88dd0246dc4e03a57fde92a4845e0c6662ae0f444b7e5b830d6"
PARENT = "2bca777be27d106c5cbed933900795d5d35c2d87"
PROJECTORS = {
    "decoder": f"{DV}/derive_p136_paired_release_verify_ce.py",
    "driver": f"{DV}/derive_p136_paired_release_verify_fault_cpp.py",
}
OVERLAYS = tuple(PROJECTORS.values())
TOP = "tb_p2_clean_paired_release_guarded_rs_soc_top"
MODEL = "V" + TOP
GOLD = f"{DV}/p2_golden_ref.cpp"
DERIVED = "derived/paired-release-verify-fault"
DIR = f"{DERIVED}/ce/VX_l2_clean_paired_release_dir.sv"
DIR_SHA = "8c897f7a76d65722ce461644f083a35491f9a5b28ea5bb20519a9a8c77fbd18c"
BASE_DIR_SHA = "436ad330aed6875dbcc517a1f403191b79f20b79125b19ff60ca622a095687d5"
DRIVER = f"{DERIVED}/dv/tb_p2_clean_paired_release_verify_fault.cpp"
DRIVER_STEM = Path(DRIVER).stem
NEW_SOURCES = (DIR, DRIVER)
MODE_ARGS = {"mounted": ()}
PROFILES = {"mounted": ("mounted",)}
PARAMETERS = {"mounted": ()}
TERMINAL = b"PASS p2_clean_paired_release_guarded_rs_soc_verify_fault "
MODE_FIELDS = tuple("""
checks cycles declarations core_take core_pay routed order_alloc order_retire ejection
shared paired_ack partial_nack partial_status storage_take storage_pay
p2_read backing_read foreground_read typed_read phy_read phy_pay phy_read_lanes autonomous_refresh_lanes
bank_installs warm_bank_reads dir_take dir_pay dir_lookup dir_lookup_way_reads dir_write dir_verify_reads
dir_verified paired_dir_writes paired_dir_verified dir_already dir_fault_status dir_fault_way
dir_fault_flags dir_fault_syndrome dir_fault_pay fault_decoder_inputs fault_decoder_returns
public_failure_pay public_failure_flags initial_core1_pair_row pre_paired_row pre_paired_parity
verify_ram_word verify_ram_parity verify_operand_word verify_operand_parity verify_corrected_word
retained_row retained_parity write_at verify_read_at decoder_sample_at decode_return_at dir_failure_pay_at
h0_order_retire_at h0_eject_at h0_failure_public_pay_at h0_public_hold peer_accepted_at
peer_public_pay_at parked_home_mask post_public_park_hold blocked_offer_samples
""".split())
STEPS = ("mounted-lint", "mounted-translate", "mounted-strict-driver", "mounted-compile",
         "mounted-simulate-mounted")
DERIVES = ("derive-paired-release-verify-ce", "derive-paired-release-verify-fault-driver")
SCOPE = "fresh-test-only-paired-release-post-write-decoder-ce-no-authority"
ASSUMPTIONS = ("Opt-in P135 real mounted P2 and unchanged backing. One DV-only selected verify "
               "decoder-input bit after the real physical SRAM write. Actual typed UNVERIFIED "
               "and held clean NACK, with the written row still present, independent peer pay "
               "and fresh affected home blocked. No production change, rollback, repair, "
               "recovery, or physical qualification.")
FLOOR, CAP = 10 << 30, 384 << 20
ABORT, START = FLOOR + (128 << 20), FLOOR + (512 << 20)
SAFE = re.compile(r"/[A-Za-z0-9_./+\-]+")
DIGEST = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")

# Bind only independent actual archived front/model/direct native evidence.
# The unsealed entry performs no output writes, child processes or builds.
DIRECT = {'added_generated_sha256': {'derived/paired-release-verify-fault/ce/VX_l2_clean_paired_release_dir.sv': '8c897f7a76d65722ce461644f083a35491f9a5b28ea5bb20519a9a8c77fbd18c',
                            'derived/paired-release-verify-fault/dv/tb_p2_clean_paired_release_verify_fault.cpp': 'ce12b9433d608757ee076c55651bfe932c9b1e9fb5e0a5d0ce1e25c9e36dc537'},
 'added_projection_stdout_sha256': {'derive-paired-release-verify-ce': '1d742fcaed9cfc33c5c77e227392502b8a8f229955a9471b6b25dd66ea6984e1',
                                    'derive-paired-release-verify-fault-driver': '778c487a0f3a884e0c572219b4b7759b824a5483dc1c63f69f6ca1e607fbb77f'},
 'added_source_sha256': {'hw/dv/noc_coherence/sim/derive_p136_paired_release_verify_ce.py': '8e6d8152c0fe7a5cdaf5c8703b7f945a0ae20de63af290cdecee59d815e92709',
                         'hw/dv/noc_coherence/sim/derive_p136_paired_release_verify_fault_cpp.py': 'cc5371d138b4cc042485971b7f8d8cfb57b4fbe6996827c353d6ab69ff831c32'},
 'advisories': ['11fbe6e5b6a2ebcd1fe0dc3be7a1f3f097acb8c672d1247596d626e52dcc01c5',
                'c619e5a99cc6390b1c7628e79dcf8bb7e7221a75671338036440ed058b9ccb78',
                '2026bb11944d5ee2dfaf7ac0c2ead4c270f62aaaaafd7895cb07fe9b3bce89c4'],
 'canonical_source': '5151c5c1e1c75bc483a0098d749e7ecec1bf6270',
 'canonical_tree': '07fe605f41f4c3f080ac460becf98f32f55a0861',
 'explicit_count': 71,
 'native_checks': 61760,
 'ordered_hdl_sha256': '4888576cf57f4db3efffbc122c4a802686e14f1ff700d56b35da2a60b2e1a092',
 'overlay_blobs': {'hw/dv/noc_coherence/sim/derive_p136_paired_release_verify_ce.py': 'ef4fcd7c5e937adcb9239da7075102639fbb2992',
                   'hw/dv/noc_coherence/sim/derive_p136_paired_release_verify_fault_cpp.py': '90e17877f8535d0b448d6c60e718ee9acdc9c50b'},
 'parent': '2bca777be27d106c5cbed933900795d5d35c2d87',
 'profiles': {'mounted': {'actual_opened_sha256': 'add3781979b999ac95d9f63459051201036cfb0d89ecbf68433028ce6edfedd9',
                          'archive_count': 17,
                          'archive_manifest_sha256': '546e033e134f4b98883c7cd7b556d9ed3fdbe796c572bac187aa75b275e07186',
                          'archive_member_ledger_sha256': '63ec701804e1a26b4538a78362a8fb95cfe85f062d0305fcc1c3ef39ceb449ed',
                          'archive_sha256': '439f489e769e096c4ec0491d1f368ee89de5f68ff5bf8ea0ed0ccf25f37c6736',
                          'binary_sha256': '71c9b091ccbe4494ad2c7ea3662c793e9491cfc820d3640b0eb6dcbfcaeeedc3',
                          'direct_build_kind': 'asserted-rtl-static-libraries-plus-fresh-strict-driver-link',
                          'exact_one_role_comparison_sha256': 'e5592f871020078899dcc6c0f359d1a01727544cb91b440f2aac8e3e5807cbc1',
                          'header_sha256': 'ae3ce012ceb55cd35f5c5b7a1b49c26cc50f747d9be76197c31b23472e9fd003',
                          'max_logical_artifact_bytes': 231817776,
                          'min_available_bytes': 11099062272,
                          'model_origins': {'compiled_libraries': {'archive_count': 105,
                                                                   'manifest_sha256': '61f65b80da76f1e15fdc30d5f9500d0881b6cd7090181bc67ab42d85e40ab05a',
                                                                   'members_sha256': '3e643e61d1a3f2c2ad5b318852cf5afee554ceb8f49f0bce597a086028424fcc',
                                                                   'sha256': '10cb9dae7bc8ade070f5153deabec1a2ba815211a420ffb19e4017d4c798eb56',
                                                                   'verified_member_ledger_sha256': '999975329be9ac97d05e6559f2f39997c635036f7e2d55900e89c44e745dfae5'},
                                            'translated_rtl': {'archive_count': 89,
                                                               'manifest_sha256': '2b10c83fba5b65e561ffa0df90303ce62987cfb89f39e4b4894be91f56080fed',
                                                               'members_sha256': '8b95e7565ab89d08a90eed3c7cc9b835a9cc965ed13d070acba192c20943601c',
                                                               'sha256': '7058e9d9f61e46b5b6164fad401409a197ec488658eafc58e88834589e9aa759',
                                                               'verified_member_ledger_sha256': '0cd38741c9cf15edba13ffb71717d1f4e46ec497b698b9773d1529d049aedf0f'}},
                          'modes': {'mounted': {'argv': [],
                                                'counts': {'autonomous_refresh_lanes': 15,
                                                           'backing_read': 3,
                                                           'bank_installs': 3,
                                                           'blocked_offer_samples': 17,
                                                           'checks': 61760,
                                                           'core_pay': 8,
                                                           'core_take': 8,
                                                           'cycles': 671,
                                                           'declarations': 1,
                                                           'decode_return_at': 582,
                                                           'decoder_sample_at': 581,
                                                           'dir_already': 1,
                                                           'dir_failure_pay_at': 583,
                                                           'dir_fault_flags': 5,
                                                           'dir_fault_pay': 1,
                                                           'dir_fault_status': 10,
                                                           'dir_fault_syndrome': 7,
                                                           'dir_fault_way': 0,
                                                           'dir_lookup': 8,
                                                           'dir_lookup_way_reads': 32,
                                                           'dir_pay': 8,
                                                           'dir_take': 8,
                                                           'dir_verified': 5,
                                                           'dir_verify_reads': 6,
                                                           'dir_write': 6,
                                                           'ejection': 8,
                                                           'fault_decoder_inputs': 1,
                                                           'fault_decoder_returns': 1,
                                                           'foreground_read': 3,
                                                           'h0_eject_at': 596,
                                                           'h0_failure_public_pay_at': 662,
                                                           'h0_order_retire_at': 584,
                                                           'h0_public_hold': 65,
                                                           'initial_core1_pair_row': 32890,
                                                           'order_alloc': 8,
                                                           'order_retire': 8,
                                                           'p2_read': 3,
                                                           'paired_ack': 0,
                                                           'paired_dir_verified': 0,
                                                           'paired_dir_writes': 1,
                                                           'parked_home_mask': 1,
                                                           'partial_nack': 1,
                                                           'partial_status': 6,
                                                           'peer_accepted_at': 598,
                                                           'peer_public_pay_at': 653,
                                                           'phy_pay': 3,
                                                           'phy_read': 3,
                                                           'phy_read_lanes': 11,
                                                           'post_public_park_hold': 8,
                                                           'pre_paired_parity': 192,
                                                           'pre_paired_row': 32895,
                                                           'public_failure_flags': 0,
                                                           'public_failure_pay': 1,
                                                           'retained_parity': 232,
                                                           'retained_row': 32885,
                                                           'routed': 8,
                                                           'shared': 6,
                                                           'storage_pay': 6,
                                                           'storage_take': 6,
                                                           'typed_read': 3,
                                                           'verify_corrected_word': 32885,
                                                           'verify_operand_parity': 232,
                                                           'verify_operand_word': 32884,
                                                           'verify_ram_parity': 232,
                                                           'verify_ram_word': 32885,
                                                           'verify_read_at': 580,
                                                           'warm_bank_reads': 3,
                                                           'write_at': 579},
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
                                                           'dir_fault_status',
                                                           'dir_fault_way',
                                                           'dir_fault_flags',
                                                           'dir_fault_syndrome',
                                                           'dir_fault_pay',
                                                           'fault_decoder_inputs',
                                                           'fault_decoder_returns',
                                                           'public_failure_pay',
                                                           'public_failure_flags',
                                                           'initial_core1_pair_row',
                                                           'pre_paired_row',
                                                           'pre_paired_parity',
                                                           'verify_ram_word',
                                                           'verify_ram_parity',
                                                           'verify_operand_word',
                                                           'verify_operand_parity',
                                                           'verify_corrected_word',
                                                           'retained_row',
                                                           'retained_parity',
                                                           'write_at',
                                                           'verify_read_at',
                                                           'decoder_sample_at',
                                                           'decode_return_at',
                                                           'dir_failure_pay_at',
                                                           'h0_order_retire_at',
                                                           'h0_eject_at',
                                                           'h0_failure_public_pay_at',
                                                           'h0_public_hold',
                                                           'peer_accepted_at',
                                                           'peer_public_pay_at',
                                                           'parked_home_mask',
                                                           'post_public_park_hold',
                                                           'blocked_offer_samples'],
                                                'stdout_sha256': 'c5633be9e1c7b7cc829c44d21959eadedcd35c9c0f3098b364ab22bfbf566650'}},
                          'opened_count': 88,
                          'parameters': [],
                          'raw_exit_ledger_sha256': 'a06b4cf30cc19b8d840337afc5fda559c84dc07f8e3da3b420e8dc7870f25cdd',
                          'rtl_unity_graph_sha256': 'b8f065722e3413fc73e1dcd8823da0a1d88145275c6e23272fd278d67f247760',
                          'start_available_bytes': 11331235840,
                          'strict_argv_sha256': 'b2f17c5304a641b5577f98c64c846f3764cacb94c339e2907d6eda65f82bca57',
                          'strict_inputs_sha256': 'b03a532cebaae34e1a928b1c5ee1f645ae8007ed7246cf03679c795c5596b5ef',
                          'strict_stdout_sha256': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
                          'verfiles_sha256': '9e6f8a2f70d26997a184c8e12730b8dacf84fd7cfafc6507d99b20ded4e6846d'}},
 'scope': 'fresh-test-only-paired-release-post-write-decoder-ce-no-authority',
 'tracked_keys_sha256': 'd05d51c4586ae809b4b5f3e836d35a322812b36c5e8f92eedb4d4ab995a9c9f7',
 'tracked_manifest_sha256': 'e68f799dd5abfc2537eabb219b2addedf978653d77a83a1bad266d7a6d32fde5'}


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
    # The exact P133 single-mounted engine is already verified in P135.
    # Its only source adaptation is the changed-field negative raw control.
    path = ROOT / previous.P133
    body = path.read_bytes()
    require(path.resolve(strict=True) == path and digest(body) == previous.P133_SHA,
            "changed pinned single-mount verification engine")
    before = b'''f" last_permission={counts['last_permission']}".encode(),
                                          b" last_permission=1"'''
    after = b'''f" retained_row={counts['retained_row']}".encode(),
                                          b" retained_row=1"'''
    require(body.count(before) == 1 and after not in body, "unexpected raw-tamper engine anchor")
    derived = body.replace(before, after, 1)
    require(derived.replace(after, before, 1) == body, "inexact inverse to pinned named engine")
    engine = ModuleType("_p136_pinned_engine")
    engine.__file__ = str(path)
    exec(compile(derived, str(path), "exec", dont_inherit=True), vars(engine))
    require(engine.ROOT == ROOT and engine.RUNNER == path, "wrong exact single-mount engine root")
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
    require(previous.TOP == TOP and previous.MODEL == MODEL and old.count(previous.DIR) == 1
            and len(old) == 71 and len(implicit) == 14 and len(prefix) == 36 and len(plan) == 45
            and len(span.VERILATOR_OPENED) == 3 and nominal["generated_sha256"][previous.DIR] == BASE_DIR_SHA
            and len(nominal["generated_sha256"]) == 53
            and (span.FLOOR, span.CAP, span.ABORT, span.START) == (FLOOR, CAP, ABORT, START),
            "wrong exact P135 source or process bounds")
    roles = tuple(DIR if role == previous.DIR else role for role in old)
    require(len(roles) == len(set(roles)) == 71 and not set(roles) & set(implicit),
            "new P136 compiled role must replace only the original directory location")
    prefix = (*prefix, *DERIVES)
    plan = (*prefix, *STEPS, *plan[-4:])
    require(len(plan) == len(set(plan)) == 47, "wrong single real P136 mounted process plan")
    scope.PLAN = plan
    native.TOP, native.MODEL, native.DRIVER = TOP, MODEL, DRIVER
    # The inherited .d parser uses TOP as the C++ user main stem. Link that
    # actual distinct filename while leaving the physical Verilator TOP alone.
    origin.TOP, origin.MODEL, origin.DRIVER = DRIVER_STEM, MODEL, DRIVER
    origin.HDL, origin.IMPLICIT = roles, implicit
    native.validate_compile = validate_compile
    return previous, frozen, nominal, p129, native, origin, scope, span, p118, roles, implicit, prefix, plan


def tracked_keys(context):
    old, frozen = context[:2]
    return old.tracked_keys(frozen) | {P135, *OVERLAYS}


def source_roles(context, direct, *, runner=True):
    previous, frozen, nominal, p129, _, _, scope, span, _, _, _, _, _ = context
    paths, pins = previous.source_roles(frozen, nominal)
    add = {role: scope.regular(ROOT / role) for role in OVERLAYS}
    require(not paths.keys() & add.keys() and scope.stamp(add) == direct["added_source_sha256"]
            and {k: scope.blob(path) for k, path in add.items()} == direct["overlay_blobs"],
            "wrong two sole P136 DV recipes")
    paths.update(add)
    pins.update(scope.stamp(add))
    require(set(paths) == tracked_keys(context) and p129.canonical_keys(paths) == direct["tracked_keys_sha256"]
            and span.manifest_sha(pins) == direct["tracked_manifest_sha256"]
            and all(SAFE.fullmatch(str(path)) for path in paths.values()), "unbound P136 tracked closure")
    if runner:
        require(RUNNER == ROOT / NATIVE_ROLE, "wrong actual P136 configured entry point")
        paths[NATIVE_ROLE] = scope.regular(RUNNER)
        pins[NATIVE_ROLE] = scope.sha(RUNNER)
    return paths, pins


def project(context, gate, out, python, paths):
    previous, frozen, nominal, _, _, _, scope, _, _, _, _, _, _ = context
    old, receipts = previous.project(frozen, gate, out, python, paths)
    require(scope.stamp(old) == nominal["generated_sha256"] and receipts == nominal["projection_stdout_sha256"],
            "changed actual regenerated P135 production/source ancestry")
    (out / DERIVED).mkdir()
    args = ((old[previous.DIR], (out / DIR).parent), (old[previous.DRIVER], (out / DRIVER).parent))
    seen = dict(receipts)
    for (role, step), argv in zip(zip(OVERLAYS, DERIVES), args):
        raw = gate.step(step, (python, "-I", "-S", "-B", paths[role], *argv), timeout=35)
        seen[step] = digest(raw.encode("utf-8"))
    fresh = {role: scope.regular(out / role) for role in NEW_SOURCES}
    require({p.relative_to(out).as_posix() for p in (out / DERIVED).rglob("*") if p.is_file()} == set(fresh),
            "unexpected P136 generated output role")
    return {**old, **fresh}, seen


def shape(mode, raw, bound=None):
    require(mode == "mounted" and isinstance(raw, bytes) and raw.startswith(TERMINAL)
            and raw.endswith(b"\n") and raw.count(b"\n") == 1, "wrong actual P136 verify-fault terminal")
    tokens = raw[len(TERMINAL):-1].decode("ascii").split(" ")
    rows = [re.fullmatch(r"([a-z][a-z0-9_]+)=(0|[1-9][0-9]*)", item) for item in tokens]
    require(all(rows) and tuple(row[1] for row in rows) == MODE_FIELDS, "wrong P136 raw schema")
    c = {row[1]: int(row[2]) for row in rows}
    require(c["checks"] > 0 and c["cycles"] > 0 and c["declarations"] == 1
            and c["core_take"] == c["core_pay"] == c["routed"] == c["order_alloc"] == c["order_retire"]
                == c["ejection"] == c["dir_take"] == c["dir_pay"] == c["dir_lookup"]
            and c["routed"] == c["shared"] + c["paired_ack"] + c["partial_nack"] + c["public_failure_pay"]
            and c["paired_ack"] == c["paired_dir_verified"] == 0 and c["paired_dir_writes"] == 1
            and c["partial_nack"] == 1 and c["partial_status"] == 6
            and c["shared"] == c["storage_take"] == c["storage_pay"] == c["bank_installs"] + c["warm_bank_reads"]
            and c["bank_installs"] == c["p2_read"] == c["backing_read"] == c["foreground_read"]
                == c["typed_read"] == c["phy_read"] == c["phy_pay"] > 0
            and c["warm_bank_reads"] > 0 and c["phy_read_lanes"] == 11
            and 0 < c["autonomous_refresh_lanes"] <= 15
            and c["dir_lookup_way_reads"] == 4 * c["dir_lookup"]
            and c["dir_write"] == c["dir_verify_reads"] == c["dir_verified"] + c["dir_fault_pay"]
            and c["dir_pay"] == c["dir_verified"] + c["dir_fault_pay"] + c["dir_already"] + c["partial_nack"],
            "actual parked-home/storage/verification and peer receipt ledgers diverged")
    require(c["dir_fault_status"] == 10 and c["dir_fault_way"] == 0 and c["dir_fault_flags"] == 5
            and c["dir_fault_syndrome"] == 7 and c["dir_fault_pay"] == c["fault_decoder_inputs"]
                == c["fault_decoder_returns"] == c["public_failure_pay"] == 1 and c["public_failure_flags"] == 0
            and c["initial_core1_pair_row"] == 0x807A
            and (c["pre_paired_row"], c["pre_paired_parity"]) == (0x807F, 0xC0)
            and c["verify_ram_word"] == c["verify_corrected_word"] == c["retained_row"] == 0x8075
            and c["verify_operand_word"] == c["verify_ram_word"] ^ 1
            and c["verify_ram_parity"] == c["verify_operand_parity"] == c["retained_parity"] == 0xE8
            and 0 < c["write_at"] < c["verify_read_at"] < c["decoder_sample_at"] < c["decode_return_at"]
            and c["decode_return_at"] < c["dir_failure_pay_at"] < c["h0_order_retire_at"] < c["h0_eject_at"]
            and c["h0_eject_at"] < c["peer_accepted_at"] < c["peer_public_pay_at"] < c["h0_failure_public_pay_at"]
            and c["h0_failure_public_pay_at"] <= c["cycles"] and c["parked_home_mask"] == 1
            and c["h0_public_hold"] > 0 and c["post_public_park_hold"] > 0
            and c["blocked_offer_samples"] > c["post_public_park_hold"],
            "wrong typed denial/physical still-written-row, actual selected decoder or healthy peer order")
    if bound is not None:
        require(bound["fields"] == list(MODE_FIELDS) and bound["counts"] == c
                and bound["stdout_sha256"] == digest(raw), "different exact P136 measured verify-fault raw")
    return MODE_FIELDS, c


def mode_raw(row):
    data = " ".join(f"{key}={row['counts'][key]}" for key in row["fields"]).encode("ascii")
    return TERMINAL + data + b"\n"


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
                    "actual separated P136 driver/RTL compile did not use measured -O0")
            actual.add(target)
    require(actual == required and len(compiled) == 5, "wrong actual named native object set")
    return compiled


def seal(context):
    d = DIRECT
    require(isinstance(d, dict), "actual P136 verify-fault source/model/native evidence is not sealed")
    _, _, baseline, p129, _, _, _, span, p118, roles, implicit, _, _ = context
    require(d.get("scope") == SCOPE and d.get("parent") == PARENT and d.get("explicit_count") == len(roles)
            and d.get("advisories") == list(p118.ADVISORIES)
            and all(OID.fullmatch(d.get(k, "")) for k in ("canonical_source", "canonical_tree"))
            and DIGEST.fullmatch(d.get("ordered_hdl_sha256", ""))
            and d["ordered_hdl_sha256"] != baseline["ordered_hdl_sha256"]
            and set(d.get("overlay_blobs", {})) == set(OVERLAYS)
            and all(OID.fullmatch(x) for x in d["overlay_blobs"].values())
            and p129.canonical_keys(tracked_keys(context)) == d.get("tracked_keys_sha256")
            and DIGEST.fullmatch(d.get("tracked_manifest_sha256", ""))
            and set(d.get("added_source_sha256", {})) == set(OVERLAYS)
            and set(d.get("added_generated_sha256", {})) == set(NEW_SOURCES)
            and d["added_generated_sha256"][DIR] == DIR_SHA
            and set(d.get("added_projection_stdout_sha256", {})) == set(DERIVES)
            and all(DIGEST.fullmatch(value) for key in ("added_source_sha256", "added_generated_sha256",
                                                      "added_projection_stdout_sha256") for value in d[key].values())
            and set(d.get("profiles", {})) == {"mounted"}, "unsealed P136 one-site physical source provenance")
    p = d["profiles"]["mounted"]
    hashes = ("archive_sha256", "archive_member_ledger_sha256", "archive_manifest_sha256",
              "raw_exit_ledger_sha256", "strict_argv_sha256", "strict_inputs_sha256",
              "strict_stdout_sha256", "header_sha256", "verfiles_sha256", "binary_sha256",
              "actual_opened_sha256", "rtl_unity_graph_sha256", "exact_one_role_comparison_sha256")
    stage = ("sha256", "manifest_sha256", "members_sha256", "verified_member_ledger_sha256")
    prior = baseline["profiles"]["mounted"]
    require(p["direct_build_kind"] == "asserted-rtl-static-libraries-plus-fresh-strict-driver-link"
            and p["parameters"] == [] and p["opened_count"] == len(roles) + len(implicit) + len(span.VERILATOR_OPENED)
            and set(p["modes"]) == {"mounted"} and all(DIGEST.fullmatch(p.get(k, "")) for k in hashes)
            and p["strict_stdout_sha256"] == digest(b"") and p["archive_count"] > 0
            and set(p["model_origins"]) == {"translated_rtl", "compiled_libraries"}
            and all(row["archive_count"] > 0 and all(DIGEST.fullmatch(row.get(k, "")) for k in stage)
                    for row in p["model_origins"].values())
            and p["model_origins"] != prior["model_origins"] and p["binary_sha256"] != prior["binary_sha256"]
            and p["header_sha256"] == prior["header_sha256"] and p["actual_opened_sha256"] != prior["actual_opened_sha256"]
            and p["start_available_bytes"] >= START and p["min_available_bytes"] >= ABORT
            and 0 < p["max_logical_artifact_bytes"] < CAP,
            "wrong actual distinct P136 post-write fault native/source archive")
    row = p["modes"]["mounted"]
    require(row["argv"] == [] and row["exit_code"] == 0, "no actual sole P136 verification-fault process")
    _, c = shape("mounted", mode_raw(row), row)
    require(c["checks"] == d["native_checks"], "nominal or standalone evidence leaked into P136 mounted coverage")
    return d


def verify(args, out, report, context, direct, paths, pins):
    engine = read_engine(context[0])
    engine.TOP, engine.MODEL, engine.DRIVER, engine.STEPS = TOP, MODEL, DRIVER, STEPS
    engine.shape = shape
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
        require(isinstance(DIRECT, dict), "actual P136 verify-fault source/model/native evidence is not sealed")
        context = load_context()
        bound = seal(context)
        paths, pins = source_roles(context, bound)
        if a.verify_seal_only:
            print("P136 exact selected post-write fault archived and source seals match")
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
                print(f"P136 failure receipt: {failure}", file=sys.stderr)
        print(f"P136 verify-fault gate: {exc}", file=sys.stderr)
        return 1
    print("P136 verify-fault gate PASS: fresh asserted mounted selected decoder boundary")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
