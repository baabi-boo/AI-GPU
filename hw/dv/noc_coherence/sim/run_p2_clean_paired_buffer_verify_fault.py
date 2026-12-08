#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh P138 mounted late verify-CE with a genuinely retained younger buffer."""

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
NATIVE_ROLE = f"{DV}/run_p2_clean_paired_buffer_verify_fault.py"
P137 = f"{DV}/run_p2_clean_paired_buffer_guarded_rs_soc.py"
P137_SHA = "60e3fb7eb38f922300130058398fe0cb529bf92cca2c751991dba9a5a8746397"
PARENT = "8c0daec54f7b9ffa0f0e4723a1e1e5f28eb9569b"
PROJECTORS = {
    "decoder": f"{DV}/derive_p136_paired_release_verify_ce.py",
    "anchor": f"{DV}/derive_p136_paired_release_verify_fault_cpp.py",
    "driver": f"{DV}/derive_p138_buffered_verify_fault_cpp.py",
}
REUSED_SHA = {
    PROJECTORS["decoder"]: "8e6d8152c0fe7a5cdaf5c8703b7f945a0ae20de63af290cdecee59d815e92709",
    PROJECTORS["anchor"]: "cc5371d138b4cc042485971b7f8d8cfb57b4fbe6996827c353d6ab69ff831c32",
}
REUSED_GIT = {
    PROJECTORS["decoder"]: "ef4fcd7c5e937adcb9239da7075102639fbb2992",
    PROJECTORS["anchor"]: "90e17877f8535d0b448d6c60e718ee9acdc9c50b",
}
ADDED = (PROJECTORS["driver"],)
TOP = "tb_p2_clean_paired_buffer_guarded_rs_soc_top"
MODEL = "V" + TOP
DERIVED = "derived/paired-buffer-verify-fault"
DIR = f"{DERIVED}/directory/VX_l2_clean_paired_release_dir.sv"
DIR_SHA = "8c897f7a76d65722ce461644f083a35491f9a5b28ea5bb20519a9a8c77fbd18c"
BASE_DIR_SHA = "436ad330aed6875dbcc517a1f403191b79f20b79125b19ff60ca622a095687d5"
ANCHOR = f"{DERIVED}/anchor/tb_p2_clean_paired_release_verify_fault.cpp"
ANCHOR_SHA = "ce12b9433d608757ee076c55651bfe932c9b1e9fb5e0a5d0ce1e25c9e36dc537"
DRIVER = f"{DERIVED}/dv/tb_p2_clean_paired_buffer_verify_fault.cpp"
DRIVER_STEM = Path(DRIVER).stem
NEW_SOURCES = (DIR, ANCHOR, DRIVER)
MODE_ARGS = {"mounted": ()}
TERMINAL = b"PASS p2_clean_paired_buffer_guarded_rs_soc_buffered_verify_fault "
MODE_FIELDS = tuple("""
checks cycles declarations core_take core_pay routed order_alloc order_retire ejection
shared paired_ack partial_nack partial_status storage_take storage_pay
p2_read backing_read foreground_read typed_read phy_read phy_pay phy_read_lanes autonomous_refresh_lanes
bank_installs warm_bank_reads dir_take dir_pay dir_lookup dir_lookup_way_reads dir_write dir_verify_reads
dir_verified paired_dir_writes paired_dir_verified dir_fault_status dir_fault_way dir_fault_flags
dir_fault_syndrome dir_fault_pay fault_decoder_inputs fault_decoder_returns public_failure_pay public_failure_flags
initial_core1_pair_row pre_paired_row pre_paired_parity verify_ram_word verify_ram_parity verify_operand_word
verify_operand_parity verify_corrected_word retained_row retained_parity old_guard_issue_at b_accept_at
write_at verify_read_at decoder_sample_at decode_return_at dir_failure_pay_at h0_order_retire_at
h0_eject_at h0_failure_public_pay_at h0_public_hold parked_home_mask buffer_take buffer_promote_at_stop
buffered_mask_at_stop busy_core_mask_at_stop retained_b_addr pending_samples pending_prewrite_samples
pending_parked_samples pending_on_eject pending_on_public_pay post_public_park_hold last_pending_at
""".split())
STEPS = ("mounted-lint", "mounted-translate", "mounted-strict-driver", "mounted-compile",
         "mounted-simulate-mounted")
DERIVES = ("derive-buffered-verify-ce", "derive-buffered-verify-cpp-anchor", "derive-buffered-verify-fault-driver")
SCOPE = "fresh-test-only-buffer-retained-across-actual-post-write-verify-ce-park"
ASSUMPTIONS = ("Test-only selected post-write directory decoder CE in the real P137 buffered P2 mount. "
               "The already accepted different-line core record stays pending without visible offer, "
               "new route, or public credit as the earlier clean typed failure pays. The earlier "
               "write remains present without verified authority. No rollback, recovery, H1 overlap "
               "during the buffered phase, default change, or physical qualification.")
FLOOR, CAP = 10 << 30, 384 << 20
ABORT, START = FLOOR + (128 << 20), FLOOR + (512 << 20)
SAFE = re.compile(r"/[A-Za-z0-9_./+\-]+")
DIGEST = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")

# No output or compiler process until the corrected published inheritance,
# current canonical source and actual independent mounted archive are bound.
DIRECT = {'added_generated_sha256': {'derived/paired-buffer-verify-fault/anchor/tb_p2_clean_paired_release_verify_fault.cpp': 'ce12b9433d608757ee076c55651bfe932c9b1e9fb5e0a5d0ce1e25c9e36dc537',
                            'derived/paired-buffer-verify-fault/directory/VX_l2_clean_paired_release_dir.sv': '8c897f7a76d65722ce461644f083a35491f9a5b28ea5bb20519a9a8c77fbd18c',
                            'derived/paired-buffer-verify-fault/dv/tb_p2_clean_paired_buffer_verify_fault.cpp': '0388fac461c2bddddf3643772dbc0606436448d8d8120ae2184b2d0ab18fc132'},
 'added_projection_stdout_sha256': {'derive-buffered-verify-ce': '1d742fcaed9cfc33c5c77e227392502b8a8f229955a9471b6b25dd66ea6984e1',
                                    'derive-buffered-verify-cpp-anchor': '778c487a0f3a884e0c572219b4b7759b824a5483dc1c63f69f6ca1e607fbb77f',
                                    'derive-buffered-verify-fault-driver': '63a6db6c03633d9920bc36af228c2c3cba56c9785c44579df014d4e3cae28e08'},
 'added_source_blobs': {'hw/dv/noc_coherence/sim/derive_p138_buffered_verify_fault_cpp.py': '8bd20db2a25571c7c0b79beb1186f1970a6f30ae'},
 'added_source_sha256': {'hw/dv/noc_coherence/sim/derive_p138_buffered_verify_fault_cpp.py': 'a0395a9fa0ee438dbde99bf6905c63b492d9cd8b40662e9786d4109e4f818586'},
 'advisories': ['11fbe6e5b6a2ebcd1fe0dc3be7a1f3f097acb8c672d1247596d626e52dcc01c5',
                'c619e5a99cc6390b1c7628e79dcf8bb7e7221a75671338036440ed058b9ccb78',
                '2026bb11944d5ee2dfaf7ac0c2ead4c270f62aaaaafd7895cb07fe9b3bce89c4'],
 'canonical_source': '6efcb60302a07bdc9f0e54ed70eb271cd497cab4',
 'canonical_tree': '41bb8d1a9ca73aa9d39b6f7553e4fd505a1d9042',
 'explicit_count': 72,
 'native_checks': 58393,
 'ordered_hdl_sha256': '12c4bb8cae5bd366c755152c663023cf5487c2f1cd328068cb48aa1f2205b7e6',
 'parent': '8c0daec54f7b9ffa0f0e4723a1e1e5f28eb9569b',
 'profiles': {'mounted': {'actual_opened_sha256': '8db79883844e400ce7c30d4a3bd48f1f1cd33b286237be116522bf9c0db0f6c2',
                          'archive_count': 17,
                          'archive_manifest_sha256': 'ef9539315018f2a9d5eea881533a98989c2c12a98efd6800e22e2f2481fc2bfd',
                          'archive_member_ledger_sha256': '7533ed0f901af93b134ce8314185b238e9c5625884be6f28392d5c199c215a73',
                          'archive_sha256': '1c5b17436912d6acdc60ddc412d35ecefad376b7b8b5df59a21fb130584f5476',
                          'binary_sha256': '959c50e907a62c5d6aa9042bddc1abd122f755a85f1516bb174067359da3017e',
                          'direct_build_kind': 'asserted-rtl-static-libraries-plus-fresh-strict-driver-link',
                          'exact_one_role_comparison_sha256': '2e19128e97b99c67e5e9fbb8b88d0413fbfd5f4549e0f326dfcb24ff9ac171ba',
                          'header_sha256': '7b2dcdff749c1a42ddc360073e3ffd030b2178db3315d6d7b99fb5986ab1c78c',
                          'max_logical_artifact_bytes': 230616130,
                          'min_available_bytes': 11118694400,
                          'model_origins': {'compiled_libraries': {'archive_count': 104,
                                                                   'manifest_sha256': '9049f8bb2847ca2e13818da5b108e02acd78cdf60538f9681463c3060283ba1e',
                                                                   'members_sha256': '86b169e92bb889dd86fcfbc5f5d9f810e4c48957e5e212fba79dc8f79b68b6cc',
                                                                   'sha256': '6711137577ca7308d263509c096234fb9a9889269b841fd1a6e4561f0883ae9d',
                                                                   'verified_member_ledger_sha256': 'd42e8c79410e5f4f8ad786e593790c2f9a93cf7174f4e0271238200c9ec62182'},
                                            'translated_rtl': {'archive_count': 88,
                                                               'manifest_sha256': '4319004d4695a0332fb495affdda3d14041564fafd42e3d2c782a2349af3ad38',
                                                               'members_sha256': '7a938ebf5019830dc0d9aaafa308dae6212a0ca33698e3c29a3c5ca12c37ed75',
                                                               'sha256': 'b1d24a099af9041b038f7cbfa42da1bd4cb6836dc9c4b74cee3797e6d6f28fc6',
                                                               'verified_member_ledger_sha256': '87caffddbea2eacf9d2ee5bcb0553f15a8dcaf47a46667e091f8201c431619b0'}},
                          'modes': {'mounted': {'argv': [],
                                                'counts': {'autonomous_refresh_lanes': 15,
                                                           'b_accept_at': 556,
                                                           'backing_read': 3,
                                                           'bank_installs': 3,
                                                           'buffer_promote_at_stop': 0,
                                                           'buffer_take': 1,
                                                           'buffered_mask_at_stop': 1,
                                                           'busy_core_mask_at_stop': 1,
                                                           'checks': 58393,
                                                           'core_pay': 7,
                                                           'core_take': 8,
                                                           'cycles': 615,
                                                           'declarations': 1,
                                                           'decode_return_at': 582,
                                                           'decoder_sample_at': 581,
                                                           'dir_failure_pay_at': 583,
                                                           'dir_fault_flags': 5,
                                                           'dir_fault_pay': 1,
                                                           'dir_fault_status': 10,
                                                           'dir_fault_syndrome': 7,
                                                           'dir_fault_way': 0,
                                                           'dir_lookup': 7,
                                                           'dir_lookup_way_reads': 28,
                                                           'dir_pay': 7,
                                                           'dir_take': 7,
                                                           'dir_verified': 5,
                                                           'dir_verify_reads': 6,
                                                           'dir_write': 6,
                                                           'ejection': 7,
                                                           'fault_decoder_inputs': 1,
                                                           'fault_decoder_returns': 1,
                                                           'foreground_read': 3,
                                                           'h0_eject_at': 596,
                                                           'h0_failure_public_pay_at': 606,
                                                           'h0_order_retire_at': 584,
                                                           'h0_public_hold': 9,
                                                           'initial_core1_pair_row': 32890,
                                                           'last_pending_at': 614,
                                                           'old_guard_issue_at': 555,
                                                           'order_alloc': 7,
                                                           'order_retire': 7,
                                                           'p2_read': 3,
                                                           'paired_ack': 0,
                                                           'paired_dir_verified': 0,
                                                           'paired_dir_writes': 1,
                                                           'parked_home_mask': 1,
                                                           'partial_nack': 1,
                                                           'partial_status': 6,
                                                           'pending_on_eject': 1,
                                                           'pending_on_public_pay': 1,
                                                           'pending_parked_samples': 32,
                                                           'pending_prewrite_samples': 22,
                                                           'pending_samples': 58,
                                                           'phy_pay': 3,
                                                           'phy_read': 3,
                                                           'phy_read_lanes': 11,
                                                           'post_public_park_hold': 8,
                                                           'pre_paired_parity': 192,
                                                           'pre_paired_row': 32895,
                                                           'public_failure_flags': 0,
                                                           'public_failure_pay': 1,
                                                           'retained_b_addr': 8320,
                                                           'retained_parity': 232,
                                                           'retained_row': 32885,
                                                           'routed': 7,
                                                           'shared': 5,
                                                           'storage_pay': 5,
                                                           'storage_take': 5,
                                                           'typed_read': 3,
                                                           'verify_corrected_word': 32885,
                                                           'verify_operand_parity': 232,
                                                           'verify_operand_word': 32884,
                                                           'verify_ram_parity': 232,
                                                           'verify_ram_word': 32885,
                                                           'verify_read_at': 580,
                                                           'warm_bank_reads': 2,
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
                                                           'old_guard_issue_at',
                                                           'b_accept_at',
                                                           'write_at',
                                                           'verify_read_at',
                                                           'decoder_sample_at',
                                                           'decode_return_at',
                                                           'dir_failure_pay_at',
                                                           'h0_order_retire_at',
                                                           'h0_eject_at',
                                                           'h0_failure_public_pay_at',
                                                           'h0_public_hold',
                                                           'parked_home_mask',
                                                           'buffer_take',
                                                           'buffer_promote_at_stop',
                                                           'buffered_mask_at_stop',
                                                           'busy_core_mask_at_stop',
                                                           'retained_b_addr',
                                                           'pending_samples',
                                                           'pending_prewrite_samples',
                                                           'pending_parked_samples',
                                                           'pending_on_eject',
                                                           'pending_on_public_pay',
                                                           'post_public_park_hold',
                                                           'last_pending_at'],
                                                'stdout_sha256': '3e3c8f09dee38b80c806a7bab32c390215f4321c6077a877ecb75c3ff3ec9b97'}},
                          'opened_count': 89,
                          'parameters': [],
                          'raw_exit_ledger_sha256': '8f852adda1972796a3399c1ce08fbd66957de1643a0e94f2b6ac1594d4ba94dc',
                          'rtl_unity_graph_sha256': 'd40b9aa163b84e986dca99c20dfcfeffc7d8c5c641ece1a4a2c73266b500c6b9',
                          'start_available_bytes': 11349749760,
                          'strict_argv_sha256': '937f5711758e634d84c96235885382240226215d6b7e852af011748cbc1394b4',
                          'strict_inputs_sha256': 'd34844a381aef45551e8c6f4c187ad8ba8f52d00daa19f34f5416a4c0d20494c',
                          'strict_stdout_sha256': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
                          'verfiles_sha256': '6723fd5187505fa394cbd227e9eece3891ae2ebf23755b5018cec2f6891fe7d3'}},
 'scope': 'fresh-test-only-buffer-retained-across-actual-post-write-verify-ce-park',
 'tracked_keys_sha256': 'ba80c0badf0d5a3433159bf15e6922bb567d761693034bc9a1af3f86acd61b0b',
 'tracked_manifest_sha256': '55eae19ddcbd6504b515c24b91fd193a45502956ba1c751ad957787165f98d8d'}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(raw):
    return sha256(raw).hexdigest()


def read_p137():
    path = ROOT / P137
    raw = path.read_bytes()
    require(path.resolve(strict=True) == path and digest(raw) == P137_SHA,
            "changed exact published P137 R2 configured workflow")
    previous = ModuleType("_p138_pinned_p137")
    previous.__file__ = str(path)
    exec(compile(raw, str(path), "exec", dont_inherit=True), vars(previous))
    require(previous.ROOT == ROOT and previous.RUNNER == path and previous.NATIVE_ROLE == P137,
            "wrong exact rooted P137 workflow")
    return previous


def read_engine(p135):
    # The P133 single-mount kernel is reused independently of the P137
    # two-mode adapter. Only its negative raw control names this receipt.
    path = ROOT / p135.P133
    body = path.read_bytes()
    require(path.resolve(strict=True) == path and digest(body) == p135.P133_SHA,
            "changed pinned single-mount verification engine")
    before = b"""f\" last_permission={counts['last_permission']}\".encode(),
                                          b\" last_permission=1\""""
    after = b"""f\" pending_on_public_pay={counts['pending_on_public_pay']}\".encode(),
                                          b\" pending_on_public_pay=0\""""
    require(body.count(before) == 1 and after not in body, "unexpected raw-tamper engine anchor")
    derived = body.replace(before, after, 1)
    require(derived.replace(after, before, 1) == body, "noninvertible P133 negative-control adapter")
    engine = ModuleType("_p138_pinned_engine")
    engine.__file__ = str(path)
    exec(compile(derived, str(path), "exec", dont_inherit=True), vars(engine))
    require(engine.ROOT == ROOT and engine.RUNNER == path, "wrong exact single-mount engine root")
    return engine


def load_context():
    previous = read_p137()
    frozen = previous.load_context()
    baseline = previous.seal(frozen)
    p135, _, ancestry, p129, native, origin, scope, span, p118, old, implicit, prefix, plan = frozen
    kept = (previous.GUARD, previous.MESH, previous.SOC, previous.BOARD)
    require(previous.TOP == TOP and previous.MODEL == MODEL and len(old) == len(set(old)) == 72
            and old.count(p135.DIR) == 1 and len(implicit) == 14 and len(prefix) == 38 and len(plan) == 48
            and prefix[-2:] == previous.DERIVES and set(kept) <= set(old)
            and set(baseline["added_generated_sha256"]) == {*kept, previous.DRIVER}
            and len(span.VERILATOR_OPENED) == 3 and ancestry["generated_sha256"][p135.DIR] == BASE_DIR_SHA
            and len(ancestry["generated_sha256"]) == 53
            and (span.FLOOR, span.CAP, span.ABORT, span.START) == (FLOOR, CAP, ABORT, START),
            "wrong exact inherited nominal P137 mount")
    roles = tuple(DIR if role == p135.DIR else role for role in old)
    require(len(roles) == len(set(roles)) == 72 and not set(roles) & set(implicit)
            and p135.DIR not in roles and DIR in roles and previous.DRIVER not in roles,
            "only the original physical P135 directory ordinal may be replaced")
    # Keep the true P137 mounted RTL projection, not its nominal C++
    # driver generation or any P137/P136 simulation as a predecessor step.
    prefix = (*prefix[:-1], *DERIVES)
    plan = (*prefix, *STEPS, *plan[-4:])
    require(len(plan) == len(set(plan)) == 49, "wrong single fresh P138 named plan")
    scope.PLAN = plan
    native.TOP, native.MODEL, native.DRIVER = TOP, MODEL, DRIVER
    origin.TOP, origin.MODEL, origin.DRIVER = DRIVER_STEM, MODEL, DRIVER
    origin.HDL, origin.IMPLICIT = roles, implicit
    native.validate_compile = validate_compile
    return previous, frozen, baseline, p129, native, origin, scope, span, p118, roles, implicit, prefix, plan


def tracked_keys(context):
    previous, frozen = context[:2]
    return previous.tracked_keys(frozen) | {P137, *PROJECTORS.values()}


def source_roles(context, direct, *, runner=True):
    previous, frozen, baseline, p129, _, _, scope, span, _, _, _, _, _ = context
    paths, pins = previous.source_roles(frozen, baseline)
    add = {role: scope.regular(ROOT / role) for role in PROJECTORS.values()}
    require(not paths.keys() & add.keys()
            and scope.stamp(add) == {**REUSED_SHA, **direct["added_source_sha256"]}
            and {k: scope.blob(path) for k, path in add.items()} == {**REUSED_GIT, **direct["added_source_blobs"]},
            "wrong exact two reused P136 recipes or new P138 oracle")
    paths.update(add)
    pins.update(scope.stamp(add))
    require(set(paths) == tracked_keys(context) and len(paths) == 147
            and p129.canonical_keys(paths) == direct["tracked_keys_sha256"]
            and span.manifest_sha(pins) == direct["tracked_manifest_sha256"]
            and all(SAFE.fullmatch(str(path)) for path in paths.values()), "unbound exact P138 tracked closure")
    if runner:
        require(RUNNER == ROOT / NATIVE_ROLE, "wrong actual P138 named gate location")
        paths[NATIVE_ROLE] = scope.regular(RUNNER)
        pins[NATIVE_ROLE] = scope.sha(RUNNER)
    return paths, pins


def kept_mount(context):
    previous, frozen, baseline = context[:3]
    nominal = frozen[2]
    keys = (previous.GUARD, previous.MESH, previous.SOC, previous.BOARD)
    mount_step = previous.DERIVES[0]
    pins = {key: baseline["added_generated_sha256"][key] for key in keys}
    receipt = baseline["added_projection_stdout_sha256"][mount_step]
    return {**nominal["generated_sha256"], **pins}, {**nominal["projection_stdout_sha256"], mount_step: receipt}


def project(context, gate, out, python, paths):
    previous, frozen, baseline, _, _, _, scope, _, _, _, _, _, _ = context
    p135, old_context, ancestry = frozen[:3]
    base, receipts = p135.project(old_context, gate, out, python, paths)
    require(scope.stamp(base) == ancestry["generated_sha256"] and receipts == ancestry["projection_stdout_sha256"],
            "wrong exact regenerated P135 nominal ancestry")
    (out / previous.DERIVED).mkdir()
    mount_step = previous.DERIVES[0]
    mount_argv = ("--guard", base[p135.GUARD], "--mesh", base[p135.MESH], "--top", base[p135.SOC],
                  "--board", base[p135.BOARD], "--policy", paths[previous.POLICY],
                  "--out-dir", (out / previous.GUARD).parent)
    raw = gate.step(mount_step, (python, "-I", "-S", "-B", paths[previous.PROJECTORS["mount"]], *mount_argv), timeout=35)
    saved = {**receipts, mount_step: digest(raw.encode("utf-8"))}
    kept = tuple((previous.GUARD, previous.MESH, previous.SOC, previous.BOARD))
    inherited = {**base, **{k: scope.regular(out / k) for k in kept}}
    expected_pins, expected_receipts = kept_mount(context)
    require(scope.stamp(inherited) == expected_pins and saved == expected_receipts
            and {p.relative_to(out).as_posix() for p in (out / previous.DERIVED).rglob("*") if p.is_file()}
                == set(kept), "wrong exact P137 mount-only regeneration")
    (out / DERIVED).mkdir()
    args = ((base[p135.DIR], (out / DIR).parent), (base[p135.DRIVER], (out / ANCHOR).parent),
            (out / ANCHOR, (out / DRIVER).parent))
    for (role, step), argv in zip(zip(PROJECTORS.values(), DERIVES), args):
        raw = gate.step(step, (python, "-I", "-S", "-B", paths[role], *argv), timeout=35)
        saved[step] = digest(raw.encode("utf-8"))
    fresh = {role: scope.regular(out / role) for role in NEW_SOURCES}
    require({p.relative_to(out).as_posix() for p in (out / DERIVED).rglob("*") if p.is_file()} == set(fresh)
            and scope.sha(fresh[DIR]) == DIR_SHA and scope.sha(fresh[ANCHOR]) == ANCHOR_SHA,
            "wrong exact reused P136 fault source/output and C++ anchor")
    return {**inherited, **fresh}, saved


def shape(mode, raw, bound=None):
    require(mode == "mounted" and isinstance(raw, bytes) and raw.startswith(TERMINAL)
            and raw.endswith(b"\n") and raw.count(b"\n") == 1, "wrong actual sole P138 buffered fault terminal")
    tokens = raw[len(TERMINAL):-1].decode("ascii").split(" ")
    rows = [re.fullmatch(r"([a-z][a-z0-9_]+)=(0|[1-9][0-9]*)", item) for item in tokens]
    require(all(rows) and tuple(row[1] for row in rows) == MODE_FIELDS, "wrong actual P138 raw schema")
    c = {row[1]: int(row[2]) for row in rows}
    require(c["checks"] > 0 and c["cycles"] > 0 and c["declarations"] == 1 and c["core_take"] == 8
            and c["core_pay"] == c["routed"] == c["order_alloc"] == c["order_retire"]
                == c["ejection"] == c["dir_take"] == c["dir_pay"] == c["dir_lookup"] == 7
            and c["routed"] == c["shared"] + c["paired_ack"] + c["partial_nack"] + c["public_failure_pay"]
            and c["paired_ack"] == c["paired_dir_verified"] == 0 and c["paired_dir_writes"] == 1
            and c["partial_nack"] == 1 and c["partial_status"] == 6
            and c["shared"] == c["storage_take"] == c["storage_pay"] == c["bank_installs"] + c["warm_bank_reads"] == 5
            and c["bank_installs"] == c["p2_read"] == c["backing_read"] == c["foreground_read"]
                == c["typed_read"] == c["phy_read"] == c["phy_pay"] == 3
            and c["warm_bank_reads"] == 2 and c["phy_read_lanes"] == 11
            and 0 < c["autonomous_refresh_lanes"] <= 15
            and c["dir_lookup_way_reads"] == 4 * c["dir_lookup"]
            and c["dir_write"] == c["dir_verify_reads"] == c["dir_verified"] + c["dir_fault_pay"] == 6
            and c["dir_pay"] == c["dir_verified"] + c["dir_fault_pay"] + c["partial_nack"],
            "accepted B or actual old physical/typed receipts diverged")
    require(c["dir_fault_status"] == 10 and c["dir_fault_way"] == 0 and c["dir_fault_flags"] == 5
            and c["dir_fault_syndrome"] == 7 and c["dir_fault_pay"] == c["fault_decoder_inputs"]
                == c["fault_decoder_returns"] == c["public_failure_pay"] == 1 and c["public_failure_flags"] == 0
            and c["initial_core1_pair_row"] == 0x807A
            and (c["pre_paired_row"], c["pre_paired_parity"]) == (0x807F, 0xC0)
            and c["verify_ram_word"] == c["verify_corrected_word"] == c["retained_row"] == 0x8075
            and c["verify_operand_word"] == c["verify_ram_word"] ^ 1
            and c["verify_ram_parity"] == c["verify_operand_parity"] == c["retained_parity"] == 0xE8
            and 0 < c["old_guard_issue_at"] < c["b_accept_at"] < c["write_at"]
            and c["write_at"] < c["verify_read_at"] < c["decoder_sample_at"] < c["decode_return_at"]
            and c["decode_return_at"] < c["dir_failure_pay_at"] < c["h0_order_retire_at"] < c["h0_eject_at"]
            and c["h0_eject_at"] < c["h0_failure_public_pay_at"] < c["last_pending_at"] <= c["cycles"]
            and c["parked_home_mask"] == c["buffer_take"] == c["buffered_mask_at_stop"] == c["busy_core_mask_at_stop"]
                == c["pending_on_eject"] == c["pending_on_public_pay"] == 1
            and c["buffer_promote_at_stop"] == 0 and c["retained_b_addr"] == 0x2080
            and 0 < c["pending_prewrite_samples"] < c["pending_samples"]
            and c["pending_samples"] > c["pending_parked_samples"] > c["post_public_park_hold"] == 8
            and c["h0_public_hold"] >= c["post_public_park_hold"],
            "old exact failure or held younger captured identity/park was lost")
    if bound is not None:
        require(bound["fields"] == list(MODE_FIELDS) and bound["counts"] == c
                and bound["stdout_sha256"] == digest(raw), "different actual P138 raw")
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
                    "actual separated P138 driver/RTL compile did not use measured -O0")
            actual.add(target)
    require(actual == required and len(compiled) == 5, "wrong actual named native object set")
    return compiled


def seal(context):
    d = DIRECT
    require(isinstance(d, dict), "actual P138 buffered verify-fault native evidence is not sealed")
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
            and set(d.get("added_generated_sha256", {})) == set(NEW_SOURCES)
            and d["added_generated_sha256"][DIR] == DIR_SHA and d["added_generated_sha256"][ANCHOR] == ANCHOR_SHA
            and set(d.get("added_projection_stdout_sha256", {})) == set(DERIVES)
            and all(DIGEST.fullmatch(value) for key in ("added_source_sha256", "added_generated_sha256",
                                                      "added_projection_stdout_sha256") for value in d[key].values())
            and set(d.get("profiles", {})) == {"mounted"}, "unsealed actual P138 driver/input and model provenance")
    p = d["profiles"]["mounted"]
    hashes = ("archive_sha256", "archive_member_ledger_sha256", "archive_manifest_sha256",
              "raw_exit_ledger_sha256", "strict_argv_sha256", "strict_inputs_sha256", "strict_stdout_sha256",
              "header_sha256", "verfiles_sha256", "binary_sha256", "actual_opened_sha256",
              "rtl_unity_graph_sha256", "exact_one_role_comparison_sha256")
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
            and 0 < p["max_logical_artifact_bytes"] < CAP, "wrong fresh P138 same-ABI, separate fault model chain")
    row = p["modes"]["mounted"]
    require(row["argv"] == [] and row["exit_code"] == 0, "unqualified P138 sole measured native process")
    _, c = shape("mounted", mode_raw(row), row)
    require(c["checks"] == d["native_checks"], "mixed nominal/inherited or extra scenarios into P138 runtime")
    return d


def verify(args, out, report, context, direct, paths, pins):
    engine = read_engine(context[1][0])
    engine.TOP, engine.MODEL, engine.DRIVER, engine.STEPS = TOP, MODEL, DRIVER, STEPS
    engine.shape = shape
    engine.project = lambda _view, gate, folder, python, files: project(context, gate, folder, python, files)
    p131 = context[1][1][1][0]
    inherited, receipts = kept_mount(context)
    expanded = dict(direct, generated_sha256={**inherited, **direct["added_generated_sha256"]},
                    projection_stdout_sha256={**receipts, **direct["added_projection_stdout_sha256"]})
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
              "storage": {}, "profiles": {}, "bound_inherited_workflow_sha256": P137_SHA}
    try:
        require(isinstance(DIRECT, dict), "actual P138 verify-fault source/model/native evidence is not sealed")
        context = load_context()
        bound = seal(context)
        paths, pins = source_roles(context, bound)
        if a.verify_seal_only:
            print("P138 exact buffered post-write fault archived and source seals match")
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
                print(f"P138 failure receipt: {failure}", file=sys.stderr)
        print(f"P138 verify-fault gate: {exc}", file=sys.stderr)
        return 1
    print("P138 verify-fault gate PASS: fresh asserted single mounted buffered fault run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
