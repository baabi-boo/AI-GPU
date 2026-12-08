#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fresh separate media-error and lookup-CE P134 real-mount gates."""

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
NATIVE_ROLE = f"{DV}/run_p2_clean_paired_permission_mount_faults.py"
P133 = f"{DV}/run_p2_clean_paired_permission_guarded_rs_soc.py"
P133_SHA = "75b78c85dfb10e7c2378e4747d8d63478af2273bba16b29ee0da029eaee5db29"
PARENT = "04cd03b7a052a7b21d247df4aa403372dd3eea37"
DIR = "hw/rtl/coherence/dir/VX_l2_clean_paired_permission_dir.sv"
DIR_SHA = "ed8925e28096293c2c1d9c1e0b746594c2f57d76a61e1c01b5e4445fefc01152"
CE_SHA = "a71ad88f1178db118fce3f7af0c7456208eb43b0d046509897abe3f4d7968ffc"
TOP = "tb_p2_clean_paired_permission_guarded_rs_soc_top"
MODEL = "V" + TOP
GOLD = f"{DV}/p2_golden_ref.cpp"
DERIVED = "derived/paired-permission-faults"
CONTROL = f"{DERIVED}/directory-ce/{Path(DIR).name}"
DRIVER = f"{DERIVED}/dv/tb_p2_clean_paired_permission_mount_faults.cpp"
DRIVER_STEM = Path(DRIVER).stem
PROJECTORS = {
    "decoder": f"{DV}/derive_p134_mounted_dir_ce.py",
    "driver": f"{DV}/derive_p134_paired_permission_fault_cpp.py",
}
OVERLAYS = tuple(PROJECTORS.values())
NEW_SOURCES = (CONTROL, DRIVER)
DERIVES = ("derive-mount-fault-decoder", "derive-mount-fault-driver")
MODE_ARGS = {"media_error": ("--media-error",), "directory_ce": ("--directory-ce",)}
PROFILES = {variant: (variant,) for variant in MODE_ARGS}
PARAMETERS = {variant: () for variant in PROFILES}
STEPS = ("lint", "translate", "strict-driver", "compile")
COMMON_FIELDS = tuple("""
checks cycles declarations core_take core_pay order_alloc order_retire ejection
storage_take storage_pay shared directory_nack media_nack p2_read backing_read
foreground_read typed_read phy_read phy_pay phy_read_error phy_read_lanes autonomous_refresh_lanes
bank_installs warm_bank_reads dir_take dir_pay dir_lookup dir_lookup_way_reads
dir_write dir_verify_reads dir_verified peer_public_paid_lower_owed peer_public_pay_at lower_phy_pay_at
""".split())
MEDIA_FIELDS = tuple("""
media_storage_status media_phy_token media_storage_pay_at media_order_retire_at media_public_pay_at media_public_held
""".split())
CE_FIELDS = tuple("""
ce_input ce_decode ce_pay ce_status ce_syndrome same_dir_way lower_bank_row upper_bank_row denied_row denied_parity
retried_row retried_parity ce_storage_pay_at ce_dir_take_at ce_dir_pay_at ce_public_pay_at ce_public_held
retry_verified_at retry_public_pay_at
""".split())
SCOPE = "fresh-separate-modeled-paired-permission-media-and-correctable-directory-error"
ASSUMPTIONS = ("Two fresh independent P133 mounted models: unmodified media errors and a P134 DV-only "
               "one-input decoder perturbation in the same real four-way paired directory. True held "
               "typed denials and distinct verified warm retry, not default changes, recovery, "
               "physical-fault injection, dirty or snoop/physical-support qualification.")
FLOOR, CAP = 10 << 30, 384 << 20
ABORT, START = FLOOR + (128 << 20), FLOOR + (512 << 20)
SAFE = re.compile(r"/[A-Za-z0-9_./+\-]+")
DIGEST = re.compile(r"[0-9a-f]{64}")
OID = re.compile(r"[0-9a-f]{40}")

# Only byte-readback of the actual two measured direct chains can enable
# named builds. This placeholder must not create an output or run anything.
DIRECT = {'added_generated_sha256': {'derived/paired-permission-faults/directory-ce/VX_l2_clean_paired_permission_dir.sv': 'a71ad88f1178db118fce3f7af0c7456208eb43b0d046509897abe3f4d7968ffc',
                            'derived/paired-permission-faults/dv/tb_p2_clean_paired_permission_mount_faults.cpp': 'cbca7739f27853720d8fd0cd4ce4ac764f989f1d1fec4d5c55f43aed8b1b107b'},
 'added_projection_stdout_sha256': {'derive-mount-fault-decoder': 'd5d7b05a09019d6794178c72ed8a3178aca9731d69ab39f53123944501f57564',
                                    'derive-mount-fault-driver': '675a63d0f742ca680f13829691cfbb9a8fe91b181ad13969630a57413822cd7b'},
 'added_source_sha256': {'hw/dv/noc_coherence/sim/derive_p134_mounted_dir_ce.py': 'f49d1da501cd685f471e7091322fd9f3b602879aac7dbcaf120c3007abb7ba26',
                         'hw/dv/noc_coherence/sim/derive_p134_paired_permission_fault_cpp.py': 'c38f6f91b8f5f4d02911874652ac804670d1735978af8dd22c77e05a89fd0100'},
 'advisories': ['11fbe6e5b6a2ebcd1fe0dc3be7a1f3f097acb8c672d1247596d626e52dcc01c5',
                'c619e5a99cc6390b1c7628e79dcf8bb7e7221a75671338036440ed058b9ccb78',
                '2026bb11944d5ee2dfaf7ac0c2ead4c270f62aaaaafd7895cb07fe9b3bce89c4'],
 'canonical_source': 'a8e8c3f9cc1ce6796d2816625c064aebb40ca4f5',
 'canonical_tree': 'e4d7c5749809b0a9688c1de5afb49c9f097ab86b',
 'explicit_count': 70,
 'native_checks': 70056,
 'overlay_blobs': {'hw/dv/noc_coherence/sim/derive_p134_mounted_dir_ce.py': '5b5f14a2a754c42e66eadee021b947700ebc8d20',
                   'hw/dv/noc_coherence/sim/derive_p134_paired_permission_fault_cpp.py': '12b98b95b95b8da4a6b01fe1503c253f9691ad5e'},
 'parent': '04cd03b7a052a7b21d247df4aa403372dd3eea37',
 'profiles': {'directory_ce': {'actual_opened_sha256': 'ad5de5f994433f3cf13994acd6f23e3136a9d26ee5ee7cb74e344430a118b426',
                               'archive_count': 17,
                               'archive_manifest_sha256': '08dd075263cde6b3fcf422e34eb04e0731bf219ce8df152fa6d7935493ebf83e',
                               'archive_member_ledger_sha256': '38ab8c3e3cc394e7b8c899929429602ff23f2efaa0de5817e640b3afdd1f8555',
                               'archive_sha256': '06e6b0259d8f8b36fe2c11f89cfe99443eae17c45d240970078273ce70dd2b82',
                               'binary_sha256': '2f9d1671d0ae7f30e6866c9a6a2f19710280e9e01632e6301e35bd5977a76c44',
                               'direct_build_kind': 'distinct-asserted-rtl-static-libraries-plus-fresh-strict-p134-driver-link',
                               'header_sha256': '141b27d40760cd089e5043fa5583d5beaacccf881bc72f724aea7d9243fca7c0',
                               'max_logical_artifact_bytes': 260838478,
                               'min_available_bytes': 11033980928,
                               'model_origins': {'compiled_libraries': {'archive_count': 118,
                                                                        'manifest_sha256': 'a7fc2653596bfc426d89eba5179a5f76d613bf1157e0ea33cef101b6f49f7a3b',
                                                                        'members_sha256': '172c62f050639de6798f2d5a3efdfea863773fed5c68010c37166a3114c4884e',
                                                                        'sha256': '67fc5d5823f448f0b0f66b58cbc40c214ba317f81e29f19d1f65f4c36719070c',
                                                                        'verified_member_ledger_sha256': '77a2a8178db2756691bba90fa740319575c0abffcde22e1c426539fbd86d2569'},
                                                 'translated_rtl': {'archive_count': 102,
                                                                    'manifest_sha256': '194b4e0cdb614bc8601f0ffa75aff29b324d99dcb9e190a69297bbf90ac3417b',
                                                                    'members_sha256': 'ef6e3d3e796b1c680d98ec2207a97b93af28005926ced94ee026275304e8d045',
                                                                    'sha256': 'd9749d164e9ae3909fe696f1ca0fa4c3323fb966c29165a18a8d626e6a2914d0',
                                                                    'verified_member_ledger_sha256': 'c7d9f176b563ecdfb95e048dec52f5c310c040df076d74bfd520ab54bed41ca1'}},
                               'modes': {'directory_ce': {'argv': ['--directory-ce'],
                                                          'counts': {'autonomous_refresh_lanes': 15,
                                                                     'backing_read': 3,
                                                                     'bank_installs': 3,
                                                                     'ce_decode': 1,
                                                                     'ce_dir_pay_at': 441,
                                                                     'ce_dir_take_at': 437,
                                                                     'ce_input': 1,
                                                                     'ce_pay': 1,
                                                                     'ce_public_held': 9,
                                                                     'ce_public_pay_at': 464,
                                                                     'ce_status': 7,
                                                                     'ce_storage_pay_at': 435,
                                                                     'ce_syndrome': 7,
                                                                     'checks': 49018,
                                                                     'core_pay': 5,
                                                                     'core_take': 5,
                                                                     'cycles': 535,
                                                                     'declarations': 1,
                                                                     'denied_parity': 228,
                                                                     'denied_row': 32886,
                                                                     'dir_lookup': 5,
                                                                     'dir_lookup_way_reads': 20,
                                                                     'dir_pay': 5,
                                                                     'dir_take': 5,
                                                                     'dir_verified': 4,
                                                                     'dir_verify_reads': 4,
                                                                     'dir_write': 4,
                                                                     'directory_nack': 1,
                                                                     'ejection': 5,
                                                                     'foreground_read': 3,
                                                                     'lower_bank_row': 4,
                                                                     'lower_phy_pay_at': 201,
                                                                     'media_nack': 0,
                                                                     'order_alloc': 5,
                                                                     'order_retire': 5,
                                                                     'p2_read': 3,
                                                                     'peer_public_paid_lower_owed': 1,
                                                                     'peer_public_pay_at': 192,
                                                                     'phy_pay': 3,
                                                                     'phy_read': 3,
                                                                     'phy_read_error': 0,
                                                                     'phy_read_lanes': 11,
                                                                     'retried_parity': 199,
                                                                     'retried_row': 32894,
                                                                     'retry_public_pay_at': 526,
                                                                     'retry_verified_at': 500,
                                                                     'same_dir_way': 0,
                                                                     'shared': 4,
                                                                     'storage_pay': 5,
                                                                     'storage_take': 5,
                                                                     'typed_read': 3,
                                                                     'upper_bank_row': 5,
                                                                     'warm_bank_reads': 2},
                                                          'exit_code': 0,
                                                          'fields': ['checks',
                                                                     'cycles',
                                                                     'declarations',
                                                                     'core_take',
                                                                     'core_pay',
                                                                     'order_alloc',
                                                                     'order_retire',
                                                                     'ejection',
                                                                     'storage_take',
                                                                     'storage_pay',
                                                                     'shared',
                                                                     'directory_nack',
                                                                     'media_nack',
                                                                     'p2_read',
                                                                     'backing_read',
                                                                     'foreground_read',
                                                                     'typed_read',
                                                                     'phy_read',
                                                                     'phy_pay',
                                                                     'phy_read_error',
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
                                                                     'peer_public_paid_lower_owed',
                                                                     'peer_public_pay_at',
                                                                     'lower_phy_pay_at',
                                                                     'ce_input',
                                                                     'ce_decode',
                                                                     'ce_pay',
                                                                     'ce_status',
                                                                     'ce_syndrome',
                                                                     'same_dir_way',
                                                                     'lower_bank_row',
                                                                     'upper_bank_row',
                                                                     'denied_row',
                                                                     'denied_parity',
                                                                     'retried_row',
                                                                     'retried_parity',
                                                                     'ce_storage_pay_at',
                                                                     'ce_dir_take_at',
                                                                     'ce_dir_pay_at',
                                                                     'ce_public_pay_at',
                                                                     'ce_public_held',
                                                                     'retry_verified_at',
                                                                     'retry_public_pay_at'],
                                                          'stdout_sha256': 'c0762240017b8214a3765ef6510cbb5dceed37e71d99e06ba3125972613cf4b7'}},
                               'opened_count': 87,
                               'ordered_hdl_sha256': '59894b499099726738ec71be9b6f06f3ba7b7aeeb72b7aa024806aafcc3919b4',
                               'parameters': [],
                               'raw_exit_ledger_sha256': '3066579745246bfabefe11e60a49cb6b643b5d137ad82d4931c014325e84b904',
                               'rtl_unity_graph_sha256': '64ff810cfe075d199029fc2783e6a0dbc6351231412e6a0c993f8e98f9f4722b',
                               'start_available_bytes': 11297239040,
                               'strict_argv_sha256': '7b01490d22faaee6af5c7e200d9a510004bd27017e525480e6cdcf8be79d4f0f',
                               'strict_inputs_sha256': '4f24c51d6e0e6e87ccf0c72309f1681a126d1d89bf416f0e9aa18ba1fd718baa',
                               'strict_stdout_sha256': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
                               'verfiles_sha256': '853df8fbd1d0fd115e818f8b1fa0ab3c3ff5a33b4060da8ac32a6f9a780a816f'},
              'media_error': {'actual_opened_sha256': '1610221bd0ac09b194bdd9859fcf675506317e48ce3a069ec637e5fa68c7f9ec',
                              'archive_count': 17,
                              'archive_manifest_sha256': '9ed7ce05e64792845424353a6d8005ed35f64c56273ce064e6ace907ca5761d4',
                              'archive_member_ledger_sha256': '4248aed9f132e2d0204486b1ccd0d0272ae9ac7dbc51b195fbe02d1d099a3f4a',
                              'archive_sha256': '7cd6cec1012ab849f5a7894d0f29196482a30163f17988b730d42d2e1c16dc9e',
                              'binary_sha256': 'a2afe47315823996b565472a0fdf438ffbb735ad4a69f3240efeab1ef27cde7a',
                              'direct_build_kind': 'exact-p133-rtl-static-libraries-plus-fresh-strict-p134-driver-link',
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
                              'modes': {'media_error': {'argv': ['--media-error'],
                                                        'counts': {'autonomous_refresh_lanes': 15,
                                                                   'backing_read': 2,
                                                                   'bank_installs': 1,
                                                                   'checks': 21038,
                                                                   'core_pay': 2,
                                                                   'core_take': 2,
                                                                   'cycles': 233,
                                                                   'declarations': 1,
                                                                   'dir_lookup': 1,
                                                                   'dir_lookup_way_reads': 4,
                                                                   'dir_pay': 1,
                                                                   'dir_take': 1,
                                                                   'dir_verified': 1,
                                                                   'dir_verify_reads': 1,
                                                                   'dir_write': 1,
                                                                   'directory_nack': 0,
                                                                   'ejection': 2,
                                                                   'foreground_read': 2,
                                                                   'lower_phy_pay_at': 193,
                                                                   'media_nack': 1,
                                                                   'media_order_retire_at': 202,
                                                                   'media_phy_token': 1,
                                                                   'media_public_held': 9,
                                                                   'media_public_pay_at': 224,
                                                                   'media_storage_pay_at': 201,
                                                                   'media_storage_status': 8,
                                                                   'order_alloc': 2,
                                                                   'order_retire': 2,
                                                                   'p2_read': 2,
                                                                   'peer_public_paid_lower_owed': 1,
                                                                   'peer_public_pay_at': 192,
                                                                   'phy_pay': 2,
                                                                   'phy_read': 2,
                                                                   'phy_read_error': 1,
                                                                   'phy_read_lanes': 9,
                                                                   'shared': 1,
                                                                   'storage_pay': 2,
                                                                   'storage_take': 2,
                                                                   'typed_read': 2,
                                                                   'warm_bank_reads': 0},
                                                        'exit_code': 0,
                                                        'fields': ['checks',
                                                                   'cycles',
                                                                   'declarations',
                                                                   'core_take',
                                                                   'core_pay',
                                                                   'order_alloc',
                                                                   'order_retire',
                                                                   'ejection',
                                                                   'storage_take',
                                                                   'storage_pay',
                                                                   'shared',
                                                                   'directory_nack',
                                                                   'media_nack',
                                                                   'p2_read',
                                                                   'backing_read',
                                                                   'foreground_read',
                                                                   'typed_read',
                                                                   'phy_read',
                                                                   'phy_pay',
                                                                   'phy_read_error',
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
                                                                   'peer_public_paid_lower_owed',
                                                                   'peer_public_pay_at',
                                                                   'lower_phy_pay_at',
                                                                   'media_storage_status',
                                                                   'media_phy_token',
                                                                   'media_storage_pay_at',
                                                                   'media_order_retire_at',
                                                                   'media_public_pay_at',
                                                                   'media_public_held'],
                                                        'stdout_sha256': 'fc157367cc7b2a9692d3259d13dd6caa0c11990636b43dbd9ab7205754b81fe2'}},
                              'opened_count': 87,
                              'ordered_hdl_sha256': 'c756c4ed395132ae15e8617deb9985c13687845af02ce31f60440afbd2e644b1',
                              'parameters': [],
                              'raw_exit_ledger_sha256': '9f08a64e684a7c6e77880eb9e43061728eb30f13fb2a62411da263792063269a',
                              'restored_input_ledger_sha256': '07d278eac46db871d7ca05f1209acb3b6d02c5e51d74530d7dbd294069fc9c26',
                              'restored_origin_ledger_sha256': '012454b0ff7419bad694c5ad752157b77161b5c0fc47b69b5453b0b68af8da9f',
                              'rtl_unity_graph_sha256': '64ff810cfe075d199029fc2783e6a0dbc6351231412e6a0c993f8e98f9f4722b',
                              'start_available_bytes': 11324153856,
                              'strict_argv_sha256': '2c0b20b77a05530d3c3496fa555238439d1270a2373655bb8faefd21668098ee',
                              'strict_inputs_sha256': '118815a485a6570858f5abe3d7683a9d6c3f5964a3c9e3d097be912e6f1b5cdb',
                              'strict_stdout_sha256': 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855',
                              'verfiles_sha256': 'e9119e0264f3bd07df934a0f8597dfeb585deb071b55ee23b8b0cf0416adbef8'}},
 'scope': 'fresh-separate-modeled-paired-permission-media-and-correctable-directory-error',
 'tracked_keys_sha256': 'a5a0fa638460f187cd2a506ed42740079c182e2e193e86c59ecb7e916d3484e3',
 'tracked_manifest_sha256': 'e1c73446e95a556c6461c26e273d415a31b4d1a2c403d52b272cb994d768819c'}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(raw):
    return sha256(raw).hexdigest()


def variant_step(variant, step):
    return variant.replace("_", "-") + "-" + step


def read_p133():
    path = ROOT / P133
    raw = path.read_bytes()
    require(path.resolve(strict=True) == path and digest(raw) == P133_SHA,
            "changed published P133 nominal workflow")
    ancestor = ModuleType("_p134_pinned_p133")
    ancestor.__file__ = str(path)
    exec(compile(raw, str(path), "exec", dont_inherit=True), vars(ancestor))
    require(ancestor.ROOT == ROOT and ancestor.RUNNER == path and ancestor.NATIVE_ROLE == P133,
            "unexpected P133 rooted input")
    return ancestor


def load_context():
    previous = read_p133()
    frozen = previous.load_context()
    nominal = previous.seal(frozen)
    p131, _, _, p129, native, origin, scope, span, p118, roles, implicit, prefix, base_plan = frozen
    require(len(roles) == 70 and roles.count(DIR) == 1 and len(implicit) == 14 and len(prefix) == 33
            and len(base_plan) == 42 and len(span.VERILATOR_OPENED) == 3
            and (span.FLOOR, span.CAP, span.ABORT, span.START) == (FLOOR, CAP, ABORT, START)
            and nominal["tracked_sha256"][DIR] == DIR_SHA and len(nominal["generated_sha256"]) == 44,
            "unexpected source or process invariants from published P133")
    prefix = (*prefix, *DERIVES)
    plan = (*prefix,
            *(variant_step(variant, step) for variant in PROFILES
              for step in (*STEPS, "simulate-" + variant.replace("_", "-"))),
            *base_plan[-4:])
    require(len(plan) == len(set(plan)) == 49, "wrong exact two-profile P134 process plan")
    scope.PLAN = plan
    # The inherited compiler-graph API calls its C++ main stem TOP. The
    # P134 main has its own genuine basename; MODEL and RTL TOP are unchanged.
    native.DRIVER = DRIVER
    origin.TOP, origin.MODEL, origin.DRIVER = DRIVER_STEM, MODEL, DRIVER
    return previous, frozen, nominal, p129, native, origin, scope, span, p118, roles, implicit, prefix, plan


def profile_roles(context, variant):
    require(variant in PROFILES, "wrong compiled P134 profile")
    nominal = context[9]
    if variant == "media_error":
        return nominal
    return tuple(CONTROL if role == DIR else role for role in nominal)


def tracked_keys(context):
    previous, frozen = context[:2]
    return previous.tracked_keys(frozen) | {P133, *OVERLAYS}


def source_roles(context, direct, *, runner=True):
    previous, frozen, nominal, _, _, _, scope, _, _, _, _, _, _ = context
    paths, pins = previous.source_roles(frozen, nominal)
    added = {role: scope.regular(ROOT / role) for role in OVERLAYS}
    require(not paths.keys() & added.keys() and {role: scope.blob(path) for role, path in added.items()}
            == direct["overlay_blobs"] and scope.stamp(added) == direct["added_source_sha256"],
            "wrong two P134 DV source recipes")
    paths.update(added)
    pins.update(scope.stamp(added))
    require(set(paths) == tracked_keys(context)
            and context[3].canonical_keys(paths) == direct["tracked_keys_sha256"]
            and context[7].manifest_sha(pins) == direct["tracked_manifest_sha256"]
            and all(SAFE.fullmatch(str(p)) for p in paths.values()), "unbound tracked P134 closure")
    if runner:
        require(RUNNER == ROOT / NATIVE_ROLE, "need tracked P134 named gate")
        paths[NATIVE_ROLE] = scope.regular(RUNNER)
        pins[NATIVE_ROLE] = scope.sha(RUNNER)
    return paths, pins


def project(context, gate, out, python, paths):
    previous, frozen, nominal, _, _, _, scope, _, _, _, _, _, _ = context
    base, old_receipts = previous.project(frozen, gate, out, python, paths)
    require(scope.stamp(base) == nominal["generated_sha256"]
            and old_receipts == nominal["projection_stdout_sha256"], "changed regenerated P133 ancestry")
    (out / DERIVED).mkdir()
    argv = ((paths[DIR], (out / CONTROL).parent), (base[previous.DRIVER], (out / DRIVER).parent))
    receipts = {}
    for (role, step), args in zip(zip(OVERLAYS, DERIVES), argv):
        raw = gate.step(step, (python, "-I", "-S", "-B", paths[role], *args), timeout=35)
        receipts[step] = digest(raw.encode("utf-8"))
    added = {r: scope.regular(out / r) for r in NEW_SOURCES}
    require({p.relative_to(out).as_posix() for p in (out / DERIVED).rglob("*") if p.is_file()} == set(added),
            "unexpected P134 generated roles")
    return {**base, **added}, {**old_receipts, **receipts}


def terminal(mode):
    return f"PASS p2_clean_paired_permission_guarded_rs_soc_{mode} ".encode("ascii")


def shape(mode, raw, bound=None):
    want_fields = COMMON_FIELDS + (MEDIA_FIELDS if mode == "media_error" else CE_FIELDS)
    prefix = terminal(mode)
    require(mode in MODE_ARGS and isinstance(raw, bytes) and raw.startswith(prefix)
            and raw.endswith(b"\n") and raw.count(b"\n") == 1, "wrong P134 sole profile result")
    parts = raw[len(prefix):-1].decode("ascii").split(" ")
    rows = [re.fullmatch(r"([a-z][a-z_0-9]+)=(0|[1-9][0-9]*)", item) for item in parts]
    require(all(rows) and tuple(row[1] for row in rows) == want_fields, "wrong measured mode counter schema")
    c = {row[1]: int(row[2]) for row in rows}
    require(c["checks"] > 0 and c["cycles"] > 0 and c["declarations"] == 1
            and c["core_take"] == c["core_pay"] == c["order_alloc"] == c["order_retire"] == c["ejection"]
                == c["storage_take"] == c["storage_pay"]
            and c["core_take"] == c["shared"] + c["directory_nack"] + c["media_nack"]
            and c["p2_read"] == c["backing_read"] == c["foreground_read"] == c["typed_read"]
                == c["phy_read"] == c["phy_pay"] > 0
            and c["phy_read_lanes"] in (9, 11) and 0 < c["autonomous_refresh_lanes"] <= 15
            and c["bank_installs"] + c["phy_read_error"] == c["phy_read"]
            and c["dir_take"] == c["dir_pay"] == c["dir_lookup"] == c["storage_pay"] - c["media_nack"]
            and c["dir_lookup_way_reads"] == 4 * c["dir_lookup"]
            and c["dir_write"] == c["dir_verify_reads"] == c["dir_verified"] == c["dir_pay"] - c["directory_nack"]
            and c["peer_public_paid_lower_owed"] == 1 and 0 < c["peer_public_pay_at"] < c["lower_phy_pay_at"],
            "P134 actual storage/authority/PHY or independent-peer receipts did not reconcile")
    if mode == "media_error":
        require(c["media_nack"] == c["phy_read_error"] == 1 and c["directory_nack"] == 0
                and c["warm_bank_reads"] == 0 and c["phy_read_lanes"] == 9
                and c["media_storage_status"] == 8 and 0 <= c["media_phy_token"] < 256
                and c["lower_phy_pay_at"] < c["media_storage_pay_at"] < c["media_order_retire_at"]
                and c["media_order_retire_at"] < c["media_public_pay_at"] <= c["cycles"]
                and c["media_public_held"] > 0, "ordinary media error was not the exact no-directory held denial")
    else:
        require(c["directory_nack"] == c["ce_input"] == c["ce_decode"] == c["ce_pay"] == 1
                and c["media_nack"] == c["phy_read_error"] == 0 and c["phy_read_lanes"] == 11
                and c["storage_pay"] - c["p2_read"] == c["warm_bank_reads"] == 2
                and c["ce_status"] == c["ce_syndrome"] == 7 and c["same_dir_way"] == 0
                and (c["lower_bank_row"], c["upper_bank_row"]) == (4, 5)
                and c["denied_row"] == 0x8076 and c["retried_row"] == 0x807E
                and 0 <= c["denied_parity"] <= 255 and 0 <= c["retried_parity"] <= 255
                and c["lower_phy_pay_at"] < c["ce_storage_pay_at"] < c["ce_dir_take_at"] < c["ce_dir_pay_at"]
                and c["ce_dir_pay_at"] < c["ce_public_pay_at"] < c["retry_verified_at"]
                and c["retry_verified_at"] < c["retry_public_pay_at"] <= c["cycles"]
                and c["ce_public_held"] > 0, "genuine decoded nonfatal denial / fresh same-way verified retry changed")
    if bound is not None:
        require(bound["fields"] == list(want_fields) and bound["counts"] == c
                and bound["stdout_sha256"] == digest(raw), "P134 exact measured profile raw differs")
    return want_fields, c


def mode_raw(mode, row):
    body = " ".join(f"{key}={row['counts'][key]}" for key in row["fields"]).encode("ascii")
    return terminal(mode) + body + b"\n"


def seal(context):
    direct = DIRECT
    require(isinstance(direct, dict), "actual two P134 mounted archives are not yet both sealed")
    _, _, nominal, p129, _, _, _, span, p118, roles, implicit, _, _ = context
    require(direct.get("scope") == SCOPE and direct.get("parent") == PARENT
            and direct.get("explicit_count") == len(roles) and direct.get("advisories") == list(p118.ADVISORIES)
            and all(OID.fullmatch(direct.get(k, "")) for k in ("canonical_source", "canonical_tree"))
            and set(direct.get("overlay_blobs", {})) == set(OVERLAYS)
            and all(OID.fullmatch(x) for x in direct["overlay_blobs"].values())
            and p129.canonical_keys(tracked_keys(context)) == direct.get("tracked_keys_sha256")
            and DIGEST.fullmatch(direct.get("tracked_manifest_sha256", ""))
            and set(direct.get("added_source_sha256", {})) == set(OVERLAYS)
            and set(direct.get("added_generated_sha256", {})) == set(NEW_SOURCES)
            and direct["added_generated_sha256"][CONTROL] == CE_SHA
            and set(direct.get("added_projection_stdout_sha256", {})) == set(DERIVES)
            and all(DIGEST.fullmatch(v) for key in ("added_source_sha256", "added_generated_sha256",
                                                  "added_projection_stdout_sha256") for v in direct[key].values())
            and set(direct.get("profiles", {})) == set(PROFILES), "unsealed exact P134 two-profile source plan")
    hashes = ("archive_sha256", "archive_member_ledger_sha256", "archive_manifest_sha256",
              "raw_exit_ledger_sha256", "strict_argv_sha256", "strict_inputs_sha256", "strict_stdout_sha256",
              "header_sha256", "verfiles_sha256", "binary_sha256", "actual_opened_sha256",
              "rtl_unity_graph_sha256", "ordered_hdl_sha256")
    stage_hashes = ("sha256", "manifest_sha256", "members_sha256", "verified_member_ledger_sha256")
    total = 0
    for variant, modes in PROFILES.items():
        row = direct["profiles"][variant]
        expected = ("exact-p133-rtl-static-libraries-plus-fresh-strict-p134-driver-link"
                    if variant == "media_error" else "distinct-asserted-rtl-static-libraries-plus-fresh-strict-p134-driver-link")
        require(row["direct_build_kind"] == expected and row["parameters"] == []
                and set(row["modes"]) == set(modes)
                and row["opened_count"] == len(roles) + len(implicit) + len(span.VERILATOR_OPENED)
                and all(DIGEST.fullmatch(row.get(k, "")) for k in hashes)
                and row["strict_stdout_sha256"] == digest(b"") and row["archive_count"] > 0
                and set(row["model_origins"]) == {"translated_rtl", "compiled_libraries"}
                and all(entry["archive_count"] > 0 and all(DIGEST.fullmatch(entry.get(k, "")) for k in stage_hashes)
                        for entry in row["model_origins"].values())
                and row["start_available_bytes"] >= START and row["min_available_bytes"] >= ABORT
                and 0 < row["max_logical_artifact_bytes"] < CAP, f"unsealed exact P134 native chain: {variant}")
        result = row["modes"][variant]
        require(result["argv"] == list(MODE_ARGS[variant]) and result["exit_code"] == 0,
                f"no verified true process exit for {variant}")
        _, c = shape(variant, mode_raw(variant, result), result)
        total += c["checks"]
    a, b = (direct["profiles"][mode] for mode in PROFILES)
    prior = nominal["profiles"]["mounted"]
    require(total == direct["native_checks"] and a["binary_sha256"] != b["binary_sha256"]
            and a["model_origins"] == prior["model_origins"]
            and all(DIGEST.fullmatch(a.get(k, "")) and k not in b
                    for k in ("restored_origin_ledger_sha256", "restored_input_ledger_sha256"))
            and a["ordered_hdl_sha256"] == nominal["ordered_hdl_sha256"]
            and all(a[k] == prior[k] for k in ("actual_opened_sha256", "rtl_unity_graph_sha256",
                                              "header_sha256", "verfiles_sha256"))
            and b["header_sha256"] == a["header_sha256"]
            and b["ordered_hdl_sha256"] != a["ordered_hdl_sha256"]
            and b["actual_opened_sha256"] != a["actual_opened_sha256"]
            and b["model_origins"] != a["model_origins"], "distinct CE model or exact reused P133 evidence lost")
    return direct


def commands(context, variant, out, obj, active):
    previous, frozen = context[:2]
    # The shared command builder accepts the P133 context layout. Replace
    # only its ordered RTL role view, leaving the actual native TOP intact.
    c = list(frozen)
    c[9] = profile_roles(context, variant)
    return previous.commands(c, out, obj, active)


def validate_compile(origin, cxx, log, graph):
    compiled = origin.compile_actions(log, cxx, graph)
    checked = {DRIVER_STEM + ".o", "p2_golden_ref.o", MODEL + "__ALL.o"}
    found = set()
    for line in log.splitlines():
        if not line.startswith(str(cxx) + " "):
            continue
        tokens = shlex.split(line)
        target = tokens[tokens.index("-o") + 1]
        if "-c" in tokens and target in checked:
            require([x for x in tokens if re.fullmatch(r"-O(?:[0-3sfgz]|fast)", x)] == ["-O0"],
                    "wrong measured named RTL/standalone-driver optimization")
            found.add(target)
    require(found == checked and len(compiled) == 5, "actual independent C++/RTL build actions changed")
    return compiled


def run_profile(context, gate, out, variant, direct, paths, pins, derived, active, active_pins,
                tools, tool_pins, executable, seen_elves):
    previous, frozen, _, p129, native, origin, scope, span, p118, _, implicit, prefix, _ = context
    p131 = frozen[0]
    verilator, make, cxx, _, _ = executable
    slug = variant.replace("_", "-")
    folder, want = out / slug, direct["profiles"][variant]
    folder.mkdir()
    obj = folder / "obj"
    view = gate.report["profiles"][variant] = {"modes": {}, "storage": {}, "parameters": []}
    gate.variant = variant
    gate.sample(reserve=True)
    require(all(not (out / mode.replace("_", "-") / "obj").exists() for mode in PROFILES),
            "another profile still owns a heavy model in this named root")
    roles = profile_roles(context, variant)
    role, alternate = (DIR, CONTROL) if variant == "media_error" else (CONTROL, DIR)
    require(roles.count(role) == 1 and alternate not in roles
            and active_pins[role] == (DIR_SHA if variant == "media_error" else CE_SHA)
            and p129.ordered_sha(roles, active_pins) == want["ordered_hdl_sha256"],
            "P134 actual explicit variant differs beyond the intended directory role")
    origin.HDL, origin.IMPLICIT = roles, implicit
    lint, translate = commands(context, variant, out, obj, active)
    frontend = p131.FrontendStep(gate, slug)
    advisories = {mode: p118.frontend_step(frontend, scope, span, mode, (verilator, *argv), 100)
                  for mode, argv in (("lint", lint), ("translate", translate))}
    header = scope.regular(obj / (MODEL + ".h"))
    verfiles = scope.regular(obj / (MODEL + "__verFiles.dat"))
    require(scope.sha(header) == want["header_sha256"], "wrong actual generated asserted P134 class header")
    check_open = lambda raw: origin.frontend_opens(scope, span, raw, translate, active, tools, active_pins,
                                                  want["actual_opened_sha256"])
    opened_text = verfiles.read_text()
    opens = check_open(opened_text)
    opened_pins = scope.stamp(opens)
    first = next(line for line in opened_text.splitlines(keepends=True) if line.startswith("S "))
    actual_dir = next(line for line in opened_text.splitlines(keepends=True)
                      if line.startswith("S ") and str(active[role]) in line)
    opens_controls = scope.rejected(check_open, {
        "removed_assertions": opened_text.replace(" --assert ", " ", 1),
        "missing_open": opened_text.replace(first, "", 1), "duplicate_open": opened_text + first,
        "wrong_actual_directory": opened_text.replace(actual_dir,
            actual_dir.replace(str(active[role]), str(active[alternate]), 1), 1),
    })
    require(len(opens) == want["opened_count"], "changed actual Verilator reads")
    inc = verilator.parent.parent / "share/verilator/include"
    strict = (cxx, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-pedantic", "-fsyntax-only",
              "-I" + str(obj), "-I" + str(ROOT / DV), "-I" + str(ROOT / origin.HBM_DV),
              "-isystem", inc, "-isystem", inc / "vltstd", active[DRIVER], paths[GOLD])
    initial = scope.stamp(origin.retained_objects(scope, obj))
    require(gate.step(variant_step(variant, "strict-driver"), strict, timeout=45) == "",
            "strict actual P134 driver/oracle was not silent")
    cmd = (make, "-j2", "-f", MODEL + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
           "CXX=" + str(cxx), "LINK=" + str(cxx), "OPT_FAST=-O0", "OPT_SLOW=-O0")
    build = gate.step(variant_step(variant, "compile"), cmd, cwd=obj, timeout=300)
    graph, graph_sha, used, files = native.model_role_graph(origin, scope, obj, active, tools)
    compile_objects = validate_compile(origin, cxx, build, graph)
    unity = digest(p129.canonical_json(graph[MODEL + "__ALL"]))
    require(scope.stamp({key: files[key] for key in initial}) == initial
            and unity == want["rtl_unity_graph_sha256"], "changed actual P134 RTL unity closure")
    binary = scope.regular(obj / MODEL)
    with binary.open("rb") as stream:
        require(stream.read(4) == b"\x7fELF" and binary.stat().st_mode & 0o111, "not a native P134 model executable")
    elf = scope.sha(binary)
    require(elf not in seen_elves, "the same native binary cannot qualify the two different mounts")
    file_pins = scope.stamp(files)
    watched = {**files, **used, **derived}
    watched_pins = scope.stamp(watched)
    sim_label = variant_step(variant, "simulate-" + slug)
    raw = gate.step(sim_label, (binary, *MODE_ARGS[variant]), timeout=45).encode("utf-8")
    fields, counts = shape(variant, raw, want["modes"][variant])
    require(scope.sha(binary) == elf, "the actual named binary changed during execution")
    rejects = scope.rejected(lambda x: shape(variant, x, want["modes"][variant]), {
        "duplicate_PASS": raw + raw,
        "changed_checks": raw.replace(f" checks={counts['checks']}".encode(),
                                      f" checks={counts['checks'] + 1}".encode(), 1),
        "wrong_variant": raw.replace(terminal(variant), terminal(next(k for k in PROFILES if k != variant)), 1),
    })
    view["modes"][variant] = {"argv": list(MODE_ARGS[variant]), "fields": list(fields), "counts": counts,
                              "checks": counts["checks"], "stdout_sha256": digest(raw),
                              "binary_sha256": elf, "rejected_raw_controls": rejects}
    view.update(assertions_enabled=True, native_link_count=1, verified_checks=counts["checks"], binary_sha256=elf,
                ordered_hdl=list(roles), header_sha256=scope.sha(header), verfiles_sha256=scope.sha(verfiles),
                actual_opened_sha256=opened_pins, rejected_open_controls=opens_controls, advisories=advisories,
                compiler_graph_sha256=graph_sha, compiler_prerequisites=graph, rtl_unity_graph_sha256=unity,
                compiler_object_count=len(compile_objects), model_inventory_sha256=p129.canonical_keys(files),
                model_count=len(files))
    argv_receipt, partial = folder / "commands.json", folder / "evidence-before-archive.json"
    scope.write(argv_receipt, p129.canonical_json({
        "lint": list(map(str, (verilator, *lint))), "translate": list(map(str, (verilator, *translate))),
        "strict": list(map(str, strict)), "compile_cwd": str(obj), "compile": list(map(str, cmd)),
        "simulate": {variant: list(map(str, (binary, *MODE_ARGS[variant])))},
    }))
    scope.write(partial, p129.canonical_json({
        "profile": variant, "tracked_sha256": pins, "tool_sha256": tool_pins,
        "generated_sha256": scope.stamp(derived), "model_sha256": file_pins, "result": view,
    }))
    steps = tuple(k for k in gate.steps if k in prefix or k.startswith(slug + "-"))
    logs = {gate.steps[k]["log"]: scope.regular(out / gate.steps[k]["log"]) for k in steps}
    archive, archived = origin.archive_outputs(scope, gate, folder, {
        **files, **derived, **logs, argv_receipt.name: argv_receipt, partial.name: partial,
    })
    require(len(archived) == len(files) + len(derived) + len(logs) + 2
            and scope.stamp(paths) == pins and span.fingerprints(tools) == tool_pins
            and scope.stamp(opens) == opened_pins and scope.stamp(watched) == watched_pins
            and all(scope.sha(out / gate.steps[k]["log"]) == gate.steps[k]["log_sha256"] for k in steps),
            "wrong actual archive, input or process proof before reclaim")
    archive_sha = scope.sha(archive)
    p131.reclaim(scope, out, obj, files, file_pins, archive, archived)
    require(scope.sha(archive) == archive_sha and not obj.exists(), "owned model reclaim did not verify")
    view.update(native_archive=archive.relative_to(out).as_posix(), native_archive_sha256=archive_sha,
                archive_members=archived, model_reclaimed_after_archive=True)
    gate.sample()
    gate.variant = None
    seen_elves.add(elf)


def verify(args, out, report, context, direct, paths, pins):
    _, frozen, nominal, _, _, origin, scope, span, _, _, _, _, plan = context
    gate = frozen[0].build_gate(context, out, report)
    executable, tools, tool_pins = origin.tool_roles(gate, scope, span, args)
    verilator, _, _, git, python = executable
    gate.env.update(PATH="/usr/bin:/bin", XLEN="64")
    head = scope.checkout(gate, git, paths, "before")
    require(gate.step("verilator-version", (verilator, "--version"), timeout=10) == span.VERILATOR_VERSION + "\n",
            "wrong actual Verilator release")
    derived, receipts = project(context, gate, out, python, paths)
    active = {**paths, **derived}
    derived_pins = scope.stamp(derived)
    active_pins = {**pins, **derived_pins}
    require(derived_pins == {**nominal["generated_sha256"], **direct["added_generated_sha256"]}
            and receipts == {**nominal["projection_stdout_sha256"], **direct["added_projection_stdout_sha256"]},
            "changed actual inverse receipts or generated role bytes")
    actual_elves = set()
    for variant in PROFILES:
        run_profile(context, gate, out, variant, direct, paths, pins, derived, active, active_pins,
                    tools, tool_pins, executable, actual_elves)
    total = sum(row["verified_checks"] for row in report["profiles"].values())
    require(len(actual_elves) == 2 and total == direct["native_checks"]
            and scope.checkout(gate, git, paths, "after") == head and tuple(gate.steps) == plan
            and scope.stamp(paths) == pins and scope.stamp(derived) == derived_pins
            and span.fingerprints(tools) == tool_pins,
            "incomplete named mounted verification or changed committed source/tool inputs")
    report.update(checkout=head, native_checks=total, independent_model_count=2,
                  tracked_sha256=pins, tool_sha256=tool_pins, derivative_sha256=derived_pins)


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
              "storage": {}, "profiles": {}, "bound_inherited_workflow_sha256": P133_SHA}
    try:
        require(isinstance(DIRECT, dict), "actual two P134 mounted archives are not yet both sealed")
        context = load_context()
        direct = seal(context)
        paths, pins = source_roles(context, direct)
        if args.verify_seal_only:
            print("P134 distinct archived media and decoder model/source seals match")
            return 0
        target = args.out_dir.resolve()
        require(args.out_dir.absolute() == target and SAFE.fullmatch(str(target))
                and not target.is_relative_to(ROOT), "choose a canonical absolute out-of-tree output")
        target.mkdir(parents=True, exist_ok=True)
        require(not any(target.iterdir()), "fresh empty output required")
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
                print(f"P134 failure receipt: {failure}", file=sys.stderr)
        print(f"P134 mounted failure gate: {exc}", file=sys.stderr)
        return 1
    print("P134 mounted failure gate PASS: distinct media-error and directory-CE real models")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
