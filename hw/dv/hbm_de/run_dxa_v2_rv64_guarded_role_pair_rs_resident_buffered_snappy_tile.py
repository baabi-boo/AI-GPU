#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run exact native checks for mounted source snapshots and their independent buffer leaf."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[3]
DV = Path("hw/dv/hbm_de")
TARGET = "dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile"
TOP = "tb_" + TARGET + "_top"
SV_NAME = TOP + ".sv"
CPP_NAME = "tb_" + TARGET + ".cpp"
RUNNER = DV / ("run_" + TARGET + ".py")
P105_POLICY = DV / "run_dxa_v2_rv64_guarded_role_pair_rs_resident_snappy_tile.py"
P105_POLICY_SHA256 = "e2d3d220ee5642d937b9472b780a7bebe77f0ada4f686df1b48e159cae1855c6"
ANCESTOR_LEDGER_SHA256 = "d9cc407244db599955172ecf75587f9a0a2fdcbd9bb3750f16e3d73397c64a49"
SOURCE_LEDGER_SHA256 = "9ec6cf360ee4b2b6d2d177db40290a8561deecfd0af66ed85abeb963ce98a04f"
BUFFER_TOP = "VX_dxa_v2_guarded_source_read_buffer"
BUFFER_RTL = Path("hw/rtl/dxa/v2") / (BUFFER_TOP + ".sv")
BUFFER_CPP = DV / "tb_dxa_v2_guarded_source_read_buffer.cpp"
PRODUCT_GENERATOR = Path("hw/scripts") / ("derive_" + TARGET + ".py")
BOARD_GENERATOR = DV / "derive_p106_rs_resident_buffered_snappy_tile_sv.py"
CPP_GENERATOR = DV / "derive_p106_rs_resident_buffered_snappy_tile_cpp.py"
PRODUCT = "VX_" + TARGET + ".sv"
PRODUCT_MANIFEST = "p106-product-manifest.json"
PRODUCT_SHA256 = "feae90fd449093226375d5e52d947d63f550313fa54f8a95c00174eb1fd5246d"
PRODUCT_MANIFEST_SHA256 = "6d0ab46258b40a5036aa5bf55ceb7f010c06f91d17ff3d2013b2e609fd64bdc7"
NEW_PINS = {
    "hw/rtl/dxa/v2/VX_dxa_v2_guarded_source_read_buffer.sv": "001b68ed4cf746e6c07d33c4906acc805fd486cd428928f5bd5b2c53f17f3ce2",
    "hw/dv/hbm_de/tb_dxa_v2_guarded_source_read_buffer.cpp": "d3b3bea3e3e4301a27026e265619e1f4fc926c40f34981afc302c03923435962",
    "hw/scripts/derive_dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile.py": "d357f5f3d0db5874c98550acb016896f3022229742dfe2b60472937be9df887e",
    "hw/dv/hbm_de/derive_p106_rs_resident_buffered_snappy_tile_sv.py": "f065324b53009c9ba7285dae6854d8d2921ca4f713a164e89b11217bb9988efc",
    "hw/dv/hbm_de/derive_p106_rs_resident_buffered_snappy_tile_cpp.py": "d21da9d6e485130f6b18e739e646d1d78ddffa12624cd4eceb74401c355badc4"
}
FIXTURE_PINS = {
    "sv": [
        "tb_dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile_top.sv",
        "c26b3f5421f0a5df386f2aef916becd0a1c40ee03ee07539a7174fffa026ee8d",
        "9d166dff40e8a44aecbda97e6760f2f9f03aad763019cf83242db0adf2ff3c03"
    ],
    "cpp": [
        "tb_dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile.cpp",
        "45059e1bd29c52ecd247b9eaf4dca30828b7ae79a324447fc792285cb6ca4d75",
        "06a41c1460a1bb56b9ef753284a8b8ce1ab2ff5fc60284a18ba05d4dd24446ec"
    ]
}

# The named target does not need the historical archives. These immutable
# fingerprints bind the direct evidence against which its fresh model is checked.
DIRECT = {
    "source": "8abe65f86d074c2c78b75a68822767f72da5a67d",
    "tree": "c10d5ab2490ccba8857fc89a5e220eef60ce052f",
    "parent": "e5fee0d7482c51153c45c0f023599352bd462866",
    "archive": "7a7d46e4a2510cf47d9a6f74033ceec548cf5768532eef83d42a05e82209844d",
    "artifact_count": 108,
    "binary": "b07e1fa4b539e3ec3b9aaf36fdb8377d3e938257863f135ec368f2c6a7a18168",
    "verfiles": "edcc22cf511cc216f3a373e60aa53c2a4353b7e6db8c79f00f66633985b96e45",
    "opened_count": 193,
    "opened_ledger": "e14383594f7220a31808a86908826e6143a45ea873771532694713d747d4bc1f",
    "role_counts": {
        "tool": 3,
        "generated": 9,
        "git": 181
    },
    "frontend": {
        "lint": "9a47950978ad85b15df1b3cd95811b99d144abac34f060e1478096468216e09a",
        "translate": "c6d5eda29fb0527939da34d51188f0784dc53d51c3433f0d6bfe9258a3c6d1ec"
    },
    "build": {
        "serial_compile": "aafe1665765d47d2dfd6cd9ee4d4748067820c664b70cdfaeb74d04dcdb0f20e",
        "classes": "f33b075240b1a51edd809e1f1d9abc8b99ed9c62c9767bc929e2fc1a74eb163d"
    },
    "direct_deps": {
        "driver": "f4aa48e3bf5a362794a07bbb081323c59708c1d08d4657c92af8e12d0a167664",
        "unity": "98368c322f63ae6090df911ff579c63b5be77bc3c86c98982ee15be79dab9dee"
    },
    "normalized_deps": {
        "driver": "7d1f2b93e4fdfddd4daabd1fd4f0ecea77270db2ff60739ca9e71eddfcbbd5dc",
        "unity": "97bab18647cb7ac74ae54b3d4fa2e0bbbafec068dad57b5ce5939ffc3625730b"
    },
    "dep_count": {
        "driver": 7,
        "unity": 99
    }
}
BUFFER_DIRECT = {
    "archive": "2bb3e34fa31017f6663e19ad5a3b96b20b855d949fba1f3262d56d63a76802d1",
    "artifact_count": 25,
    "binary": "30fb38b9f1348a7061c3e201e9d73155d359da8ba39c3209eb118d33970fc655",
    "verfiles": "e16f7f343110adb49703c431cdbebc45b7160fdd1ab26379aa277e2cf10809d4",
    "opened_count": 4,
    "opened_ledger": "14063e803f1b8e73304e884a16958a296d9b0d264fa1850fb90ea614cc0c7e30",
    "role_counts": {
        "tool": 3,
        "git": 1
    },
    "frontend": {
        "lint": "16f79d2dca67464179253f339da5d09bc74ad994c4c7dabbbe67aeaff47df61f",
        "translate": "6cd01325742be058131ca4f6a2529646992bcbb5a40d5482c99534ab254105db"
    },
    "build": {
        "serial_compile": "e4f58dd6a8e7154e28a28fbc5739b349c7025a7994375dc5610a2a4f5f99ce43",
        "classes": "022d296ee4988dcd43fe8a2d68796577882945ad140c4171a8cffc867ebef4f5"
    },
    "direct_deps": {
        "driver": "aed8759f5e23d4228875b535bc816bce1aa9e48a4f9c30cf19dbb3d49d0bfb0b",
        "unity": "2c6f3821931e37df75c9d5b69617b40523e1d71e8c08a6ceb4dd79126dc48bb3"
    },
    "normalized_deps": {
        "driver": "ea573b068ac4af4ccc352af0569e267b3a00d078d792234e6df12a9b210ab069",
        "unity": "ca0b8d03ce8ab2e3e5fc089887682f089405e70f333d8c4c9eebd9ff52cc1036"
    },
    "dep_count": {
        "driver": 7,
        "unity": 16
    },
    "raw": "f696adef681b36a5af2a80cf5e1348d2e03b388b2bfebc721a907114bd96bb10"
}
BUFFER_RESULT = {"checks": 327, "cycles": 197, "cases": 9}
MODE_ORDER = ("mounted", "upper_b_read_media_error", "corrected_first_b_read", "wrong_first")
MODE_ARGS = {m: () if m == "mounted" else ("--" + m.replace("_", "-"),) for m in MODE_ORDER}
MODE_LOG = {m: "simulate-" + m.replace("_", "-") for m in MODE_ORDER}
MODE_PREFIX = {m: "PASS " + TARGET + "_" + m for m in MODE_ORDER}
NATIVE_STDOUT_SHA256 = {
    "mounted": "a96cb3a0001fcef855c5f5d04cc84ee85457fffffeae605c224dfe84eb33ce01",
    "upper_b_read_media_error": "5a7ecbe808284c870d190e2ec9fbcf2e21c153ea3eb34052510d4c0bbbb30234",
    "corrected_first_b_read": "aec522c9719eac1ada53bd2f5eab0f1bba5136955e56c6fbef5dff970682ae19",
    "wrong_first": "256592fe077613eae7dbd5e1feee36aea1bc3b433f3990791862ea05e7bd69cb"
}
RESULTS = {
    "mounted": {
        "checks": 126848,
        "cycles": 2814,
        "mounts": 1,
        "aw_a": 1,
        "aw_b": 1,
        "actual_b_a": 1,
        "actual_b_b": 1,
        "same_id_aw_hold": 11,
        "c0_final_a": 2,
        "c0_final_b": 2,
        "loan_b": 1,
        "loan_a": 1,
        "reserve_b": 1,
        "reserve_a": 1,
        "clear_b": 1,
        "clear_a": 1,
        "bind_b": 1,
        "bind_a": 1,
        "prebind_hold": 11,
        "old_dcr": 1,
        "source_a_samples": 1217,
        "payload_b": 10,
        "payload_a": 10,
        "decoded_b": 72,
        "decoded_a": 72,
        "paid_b0": 72,
        "paid_b2": 72,
        "paid_a0": 72,
        "paid_a2": 72,
        "bank_commits": 36,
        "stock_waits": 4,
        "stock_txbar": 4,
        "stock_wakes": 4,
        "stock_loads": 4,
        "owner_drains": 4,
        "group_retires": 2,
        "release_b": 1,
        "release_a": 1,
        "phy_reads": 8,
        "phy_writes": 8,
        "phy_errors": 0,
        "native_returns": 16,
        "guard_admits": 16,
        "cold_early_w": 0,
        "hits_b": 8,
        "hits_a": 8,
        "misses_b": 2,
        "misses_a": 2,
        "fill_b": 2,
        "fill_a": 2,
        "c6_phy_b": 2,
        "c6_phy_a": 2,
        "c6_pay_b": 2,
        "c6_pay_a": 2,
        "phy_corrected": 0,
        "original_guard_corrected": 0,
        "source_corrected": 0,
        "corrected_retry_hold": 0,
        "ref0": 0,
        "ref1": 0,
        "ref2": 0,
        "ref3": 0
    },
    "upper_b_read_media_error": {
        "checks": 53619,
        "cycles": 1225,
        "mounts": 1,
        "aw_a": 1,
        "aw_b": 1,
        "actual_b_a": 1,
        "actual_b_b": 1,
        "same_id_aw_hold": 11,
        "c0_final_a": 2,
        "c0_final_b": 2,
        "loan_b": 1,
        "loan_a": 0,
        "reserve_b": 1,
        "reserve_a": 0,
        "clear_b": 0,
        "clear_a": 0,
        "bind_b": 1,
        "bind_a": 0,
        "prebind_hold": 0,
        "old_dcr": 0,
        "source_a_samples": 878,
        "payload_b": 6,
        "payload_a": 0,
        "decoded_b": 37,
        "decoded_a": 0,
        "paid_b0": 32,
        "paid_b2": 32,
        "paid_a0": 0,
        "paid_a2": 0,
        "bank_commits": 8,
        "stock_waits": 0,
        "stock_txbar": 0,
        "stock_wakes": 0,
        "stock_loads": 0,
        "owner_drains": 2,
        "group_retires": 0,
        "release_b": 0,
        "release_a": 0,
        "phy_reads": 4,
        "phy_writes": 6,
        "phy_errors": 1,
        "native_returns": 10,
        "guard_admits": 10,
        "cold_early_w": 0,
        "hits_b": 4,
        "hits_a": 0,
        "misses_b": 2,
        "misses_a": 0,
        "fill_b": 1,
        "fill_a": 0,
        "c6_phy_b": 2,
        "c6_phy_a": 0,
        "c6_pay_b": 2,
        "c6_pay_a": 0,
        "phy_corrected": 0,
        "original_guard_corrected": 0,
        "source_corrected": 0,
        "corrected_retry_hold": 0,
        "ref0": 0,
        "ref1": 0,
        "ref2": 0,
        "ref3": 0
    },
    "corrected_first_b_read": {
        "checks": 136660,
        "cycles": 3024,
        "mounts": 1,
        "aw_a": 1,
        "aw_b": 1,
        "actual_b_a": 1,
        "actual_b_b": 1,
        "same_id_aw_hold": 11,
        "c0_final_a": 2,
        "c0_final_b": 2,
        "loan_b": 1,
        "loan_a": 1,
        "reserve_b": 1,
        "reserve_a": 1,
        "clear_b": 1,
        "clear_a": 1,
        "bind_b": 1,
        "bind_a": 1,
        "prebind_hold": 11,
        "old_dcr": 1,
        "source_a_samples": 1322,
        "payload_b": 10,
        "payload_a": 10,
        "decoded_b": 72,
        "decoded_a": 72,
        "paid_b0": 72,
        "paid_b2": 72,
        "paid_a0": 72,
        "paid_a2": 72,
        "bank_commits": 36,
        "stock_waits": 4,
        "stock_txbar": 4,
        "stock_wakes": 4,
        "stock_loads": 4,
        "owner_drains": 4,
        "group_retires": 2,
        "release_b": 1,
        "release_a": 1,
        "phy_reads": 9,
        "phy_writes": 8,
        "phy_errors": 0,
        "native_returns": 17,
        "guard_admits": 17,
        "cold_early_w": 0,
        "hits_b": 7,
        "hits_a": 8,
        "misses_b": 3,
        "misses_a": 2,
        "fill_b": 2,
        "fill_a": 2,
        "c6_phy_b": 3,
        "c6_phy_a": 2,
        "c6_pay_b": 3,
        "c6_pay_a": 2,
        "phy_corrected": 1,
        "original_guard_corrected": 1,
        "source_corrected": 1,
        "corrected_retry_hold": 8,
        "ref0": 0,
        "ref1": 0,
        "ref2": 0,
        "ref3": 0
    },
    "wrong_first": {
        "checks": 2521,
        "cycles": 64,
        "mounts": 1,
        "aw_a": 0,
        "aw_b": 0,
        "actual_b_a": 0,
        "actual_b_b": 0,
        "same_id_aw_hold": 0,
        "c0_final_a": 0,
        "c0_final_b": 0,
        "loan_b": 0,
        "loan_a": 0,
        "reserve_b": 0,
        "reserve_a": 0,
        "clear_b": 0,
        "clear_a": 0,
        "bind_b": 0,
        "bind_a": 0,
        "prebind_hold": 0,
        "old_dcr": 0,
        "source_a_samples": 0,
        "payload_b": 0,
        "payload_a": 0,
        "decoded_b": 0,
        "decoded_a": 0,
        "paid_b0": 0,
        "paid_b2": 0,
        "paid_a0": 0,
        "paid_a2": 0,
        "bank_commits": 0,
        "stock_waits": 0,
        "stock_txbar": 0,
        "stock_wakes": 0,
        "stock_loads": 0,
        "owner_drains": 0,
        "group_retires": 0,
        "release_b": 0,
        "release_a": 0,
        "phy_reads": 0,
        "phy_writes": 0,
        "phy_errors": 0,
        "native_returns": 0,
        "guard_admits": 0,
        "cold_early_w": 57,
        "hits_b": 0,
        "hits_a": 0,
        "misses_b": 0,
        "misses_a": 0,
        "fill_b": 0,
        "fill_a": 0,
        "c6_phy_b": 0,
        "c6_phy_a": 0,
        "c6_pay_b": 0,
        "c6_pay_a": 0,
        "phy_corrected": 0,
        "original_guard_corrected": 0,
        "source_corrected": 0,
        "corrected_retry_hold": 0,
        "ref0": 1,
        "ref1": 1,
        "ref2": 1,
        "ref3": 1
    }
}

BUFFER_STEPS = ("buffer-lint", "buffer-translate", "buffer-compile", "buffer-simulate")
PROJECT_STEPS = ("derive-p106-product-top", "derive-p106-product-manifest", "derive-p106-sv", "derive-p106-cpp")
BUFFER_TIMEOUT = (20, 30, 60, 30)
STOCK_TIMEOUT = (90, 100, 280, 75)
BUFFER_CAP = 32 << 20
TOOL_PATH = re.compile(r"/[A-Za-z0-9_./-]+")


class GateError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def require(condition, code, detail):
    if not condition:
        raise GateError(code, detail)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def load_p105():
    # Execute only the exact previously published policy bytes, never its
    # CLI or previous selector/stock executions.
    path = ROOT / P105_POLICY
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical_ancestor_policy", path.name)
    raw = path.read_bytes()
    require(sha(raw) == P105_POLICY_SHA256, "ancestor_policy_drift", path.name)
    scope = {"__file__": str(path), "__name__": "_frozen_p105_verification_policy"}
    exec(compile(raw, str(path), "exec", dont_inherit=True), scope)
    require(scope["ROOT"] == ROOT, "ancestor_checkout_drift", path.name)
    return scope


def inventory(p105):
    (p103, snappy, host, stock, rs), old_pins, old_paths, prior = p105["lineage_and_sources"]()
    role = P105_POLICY.as_posix()
    require(len(old_pins) == 240 and len(old_paths) == len(prior) == 241
            and prior[role] == P105_POLICY_SHA256 and set(prior) - set(old_pins) == {role}
            and p105["ledger"](prior) == ANCESTOR_LEDGER_SHA256,
            "ancestor_source_scope_drift", TOP)
    require(prior.keys().isdisjoint(NEW_PINS)
            and set(NEW_PINS) == {p.as_posix() for p in
                                 (BUFFER_RTL, BUFFER_CPP, PRODUCT_GENERATOR, BOARD_GENERATOR, CPP_GENERATOR)},
            "changed_buffer_source_scope", TOP)
    pins = prior | NEW_PINS
    require(len(pins) == 246 and RUNNER.as_posix() not in pins and p105["ledger"](pins) == SOURCE_LEDGER_SHA256,
            "source_ledger_drift", TOP)
    paths = {role: p105["canonical"](ROOT / role) for role in (*pins, RUNNER.as_posix())}
    sources = p105["stable_paths"](paths)
    require(len(sources) == 247 and {role: sources[role] for role in pins} == pins,
            "changed_pinned_source", TOP)
    return (p103, snappy, host, stock, rs), pins, paths, sources


def step_order(p105, p103):
    ancestor = p105["step_plan"](p103)
    require(len(ancestor) == len(set(ancestor)) == 69 and
            ancestor[:5] == ("git-root-before", "git-head-before", "git-status-before", "git-tracked", "verilator-version")
            and ancestor[5:9] == ("selector-lint", "selector-translate", "selector-compile", "selector-simulate")
            and ancestor[-10] == "derive-p105-cpp" and ancestor[-9:-6] == ("lint", "translate", "compile")
            and ancestor[-3:] == ("git-root-after", "git-head-after", "git-status-after"),
            "ancestor_step_order_drift", TOP)
    complete = (*ancestor[:5], *BUFFER_STEPS, *ancestor[9:-9], *PROJECT_STEPS, *ancestor[-9:-6],
                *(MODE_LOG[m] for m in MODE_ORDER), *ancestor[-3:])
    require(len(complete) == len(set(complete)) == 74, "duplicate_or_missing_step", TOP)
    return ancestor, complete


def make_probe(p105, out, rs, receipt, phase, ancestor, complete):
    class Probe(p105["Probe"]):
        # Its pinned constructor sets up the sanitized environment, first
        # disk reserve, bounded polling and exclusive output paths.
        def __init__(self):
            super().__init__(out, rs, receipt, phase, ancestor)
            self.plan = complete

        def sample(self, reserve=False):
            require(not (self.out / "selector").exists(), "ancestor_selector_not_executed", TOP)
            super().sample(reserve)
            directory = self.out / "buffer"
            if directory.exists():
                _, size = self.rs["disk_sample"](directory)
                row = self.receipt["buffer"]
                row["maximum_sampled_artifact_bytes"] = max(row.get("maximum_sampled_artifact_bytes", 0), size)
                require(size <= BUFFER_CAP, "buffer_storage_envelope", f"{size} allocated bytes")
    return Probe()


def prepare(p105, project, pins, policies):
    earlier, includes, earlier_cpp, core, ancestor_opens = p105["prepare"](project, pins, policies)
    p103, _, _, _, _ = policies
    require(len(earlier) == len(set(earlier)) == 52 and len(ancestor_opens) == 9
            and earlier[-5:-3] == (ROOT / p105["PAIR_OWNER"], ROOT / p105["SELECTOR_RTL"])
            and earlier[-3].name == p105["BINDER_NAME"]
            and earlier[-2].name == p105["PRODUCT_NAME"]
            and earlier[-1].name == p105["SV_NAME"] and earlier_cpp.name == p105["CPP_NAME"]
            and ancestor_opens[-3:] == earlier[-3:]
            and p105["digest"](earlier[-2]) == p105["PRODUCT_SHA256"],
            "changed_exact_p105_compile_or_projection_roles", TOP)
    args = (project.python, "-B", ROOT / PRODUCT_GENERATOR, "--source", earlier[-2],
            "--buffer", ROOT / BUFFER_RTL, "--emit")
    raw = project.probe.step(PROJECT_STEPS[0], (*args, "top"), exact_stdout=PRODUCT_SHA256)
    manifest = project.probe.step(PROJECT_STEPS[1], (*args, "manifest"), exact_stdout=PRODUCT_MANIFEST_SHA256)
    require(json.loads(manifest) == {
        "artifact": PRODUCT, "buffer_sha256": pins[BUFFER_RTL.as_posix()], "edit_count": 6,
        "inverse_verified": True, "projected_sha256": PRODUCT_SHA256, "source_sha256": p105["PRODUCT_SHA256"],
    }, "buffered_product_inverse_drift", TOP)
    rtl = p105["write_product"](project, "p106-prod", {
        PRODUCT: (raw, PRODUCT_SHA256), PRODUCT_MANIFEST: (manifest, PRODUCT_MANIFEST_SHA256),
    })[PRODUCT]
    board = project.fixture(PROJECT_STEPS[2], BOARD_GENERATOR, (earlier[-1],), "p106-board", FIXTURE_PINS["sv"])
    cpp = project.fixture(PROJECT_STEPS[3], CPP_GENERATOR, (earlier_cpp,), "p106-cpp", FIXTURE_PINS["cpp"])
    explicit = (*earlier[:-3], ROOT / BUFFER_RTL, earlier[-3], rtl, board)
    included = (*ancestor_opens[:-2], rtl, board)
    require(len(explicit) == len(set(explicit)) == 53 and len(included) == len(set(included)) == 9
            and len(includes) == 11 and p103["FILTER_NAME"] in {p.name for p in explicit}
            and all(TOOL_PATH.fullmatch(str(p)) for p in (*explicit, *includes, cpp)),
            "unexpected_buffered_frontend_scope", TOP)
    return explicit, includes, cpp, core, included


def stock_warnings(p105, p103, stock, core):
    accept, reject = p105["stock_frontend"](p103, stock, core)
    current, predecessor = f"In instance '{TOP}.", f"In instance '{p105['TOP']}."

    def normalized(raw):
        return raw.replace(current, predecessor)

    def check(raw):
        require(predecessor not in raw and current in raw, "wrong_buffered_stock_warning_hierarchy", TOP)
        return accept(normalized(raw))

    def controls(raw):
        return [*reject(normalized(raw)),
                *p105["parse_controls"](check, {"predecessor_instance": normalized(raw)})]

    return check, controls


def commands(p105, rs, stock, hdl, includes, cpp, top, unit):
    if not unit:
        return p105["native_commands"](rs, stock, hdl, includes, cpp, top, False)
    require(hdl == (ROOT / BUFFER_RTL,) and not includes and cpp == ROOT / BUFFER_CPP and top == BUFFER_TOP,
            "wrong_separate_buffer_scope", BUFFER_TOP)
    common = ("--language", "1800-2012", "-DASSERTIONS", "--assert", "-Wall", "--top-module", top)
    return (("--lint-only", *common, "--Mdir", "lint.obj", *hdl),
            ("--cc", "--exe", "--output-split", "0", *common, "--Mdir", "obj",
             "-CFLAGS", "-std=c++17 -O0 -g0", *hdl, cpp))

def opened_inputs(p105, raw, translate, pins, generated, tool_paths, rs, proof, unit):
    lines = raw.splitlines()
    command = " ".join(map(str, translate))
    require([line for line in lines if re.match(r"^C\b", line)] == [f'C "{command}"'],
            "unbound_translation", "actual compiler flags, model, fixture or ordered HDL differ")
    tool_roles = {tool_paths["verilator/" + name].resolve(strict=True): ("verilator/" + name, stamp)
                  for name, stamp in rs["VERILATOR_OPENED"].items()}
    require(len(generated) == (0 if unit else 9) and not generated.keys() & tool_roles.keys(),
            "generated_open_alias", TOP)
    roles, stamps, counts = {}, {}, {}
    for line in lines:
        if not re.match(r"^S\b", line):
            continue
        fields = shlex.split(line)
        require(len(fields) == 9 and fields[0] == "S" and all(re.fullmatch(r"[0-9]+", x) for x in fields[1:7]),
                "invalid_model_source_record", "malformed actual Verilator S record")
        path = Path(fields[-1])
        require(str(path) == fields[-1], "noncanonical_model_source", path.name)
        if path.is_relative_to(ROOT):
            rel = path.relative_to(ROOT).as_posix()
            require(rel in pins and path.suffix in (".sv", ".vh")
                    and (not unit or rel == BUFFER_RTL.as_posix()), "unexpected_repository_open", path.name)
            role, expected, kind = "repository/" + rel, pins[rel], "git"
        elif path in generated:
            role, expected = generated[path]
            kind = "generated"
        else:
            require(path in tool_roles, "unexpected_tool_open", path.name)
            role, expected = tool_roles[path]
            kind = "tool"
        require(role not in roles and p105["canonical"](path).stat().st_size == int(fields[1])
                and p105["digest"](path) == expected, "duplicate_or_changed_model_open", role)
        roles[role] = path
        stamps[role] = expected
        counts[kind] = counts.get(kind, 0) + 1
    require(len(roles) == proof["opened_count"] and counts == proof["role_counts"]
            and p105["ledger"](stamps) == proof["opened_ledger"], "opened_source_ledger_drift", TOP)
    return roles, stamps


def manifest_controls(p105, parse, raw, top, cpp, unit):
    c = next(line for line in raw.splitlines(keepends=True) if line.startswith("C "))
    first = next(line for line in raw.splitlines(keepends=True) if line.startswith("S "))
    size = shlex.split(first)[1]
    cmds = {
        "wrong_model": c.replace("--top-module " + top, "--top-module foreign_model", 1),
        "wrong_fixture": c.replace(cpp.name, "foreign_driver.cpp", 1),
        "wrong_cpp_standard": c.replace("-std=c++17", "-std=c++20", 1),
        "no_assertion": c.replace(" --assert", "", 1),
        "assertions_define_missing": c.replace(" -DASSERTIONS", "", 1),
        "different_include_scope": c.replace(" -Wall ", " -Wall -I/foreign ", 1),
        "wrong_buffer": c.replace(BUFFER_RTL.name, "foreign_buffer.sv", 1),
    }
    if unit:
        cmds.update(diagnostic_waiver=c.replace(" -Wall ", " -Wall -Wno-fatal ", 1),
                    wrong_unit_optimization=c.replace("-O0 -g0", "-O3 -g0", 1))
    else:
        cmds.update(wrong_board=c.replace(SV_NAME, "foreign_board.sv", 1),
                    wrong_product=c.replace(PRODUCT, "foreign_product.sv", 1),
                    wrong_diagnostic_behavior=c.replace("-Wno-fatal", "-Wno-WIDTH", 1),
                    wrong_enumeration=c.replace(BUFFER_RTL.name, "placeholder.sv", 1).replace(
                        p105["SELECTOR_RTL"].name, BUFFER_RTL.name, 1).replace(
                        "placeholder.sv", p105["SELECTOR_RTL"].name, 1))
    return p105["parse_controls"](parse, {
        **{key: raw.replace(c, command, 1) for key, command in cmds.items()},
        "extra_compiler_command": raw + c, "duplicate_s_record": raw + first,
        "missing_s_record": raw.replace(first, "", 1),
        "truncated_source": raw.replace(first, first.replace(size, str(int(size) - 1), 1), 1),
        "foreign_s_file": raw.replace(first, first[:first.rindex(' "') + 2] + '/foreign.sv"\n', 1),
    })


def compiled_checked(p105, probe, directory, top, cpp, cpp_role, report, label, seconds, tools, tool_paths,
                     rs, translate, pins, generated, proof, unit):
    probe.phase[0] = ("buffer" if unit else "stock") + "-frontend-inputs"
    canonical, digest, stable = p105["canonical"], p105["digest"], p105["stable_paths"]
    obj, prefix = directory / "obj", "V" + top
    model = {key: canonical(obj / name) for key, name in (
        ("classes", prefix + "_classes.mk"), ("makefile", prefix + ".mk"), ("manifest", prefix + "__verFiles.dat"),
    )}
    require(re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", model["classes"].read_bytes()) == [b"0"],
            "parallel_unity_generation", top)
    model_sha = stable(model)
    raw = model["manifest"].read_text(encoding="utf-8")
    bind = lambda text: opened_inputs(p105, text, translate, pins, generated, tool_paths, rs, proof, unit)
    opens, stamps = bind(raw)
    report.update(verilator_input_sha256=stamps, opened_input_ledger_sha256=proof["opened_ledger"],
                  verfiles_sha256=model_sha["manifest"], class_manifest_sha256=model_sha["classes"],
                  model_makefile_sha256=model_sha["makefile"],
                  rejected_manifest_controls=manifest_controls(p105, bind, raw, top, cpp, unit))
    probe.sample(reserve=True)
    _, make, cxx, _, _ = tools
    cxxarg = shlex.quote(str(cxx))
    probe.step(label, (make, "-j1", "-f", prefix + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                       "CXX=" + cxxarg, "LINK=" + cxxarg), cwd=obj, timeout=seconds)
    require(not any(path.suffix in (".pch", ".gch") for path in directory.rglob("*"))
            and stable(model) == model_sha, "compiler_changed_frontend_or_used_pch", top)
    probe.phase[0] = ("buffer" if unit else "stock") + "-compiler-inputs"
    dep = {key: canonical(obj / fname) for key, fname in (
        ("driver", cpp.stem + ".d"), ("unity", prefix + "__ALL.d"),
    )}
    roles, dep_tests, dependencies = {}, {}, {}
    for key, path in dep.items():
        lines = path.read_text(encoding="utf-8")
        match = lambda text: p105["compiler_roles"](text, key, cpp, cpp_role, top, obj, tool_paths, rs, proof)
        roles[key], dep_paths = match(lines)
        dependencies.update({key + "/" + role: file for role, file in dep_paths.items()})
        needle = prefix + (".h" if key == "driver" else "__Syms.h")
        dep_tests[key] = p105["parse_controls"](match, {
            "new_model_header": lines.replace(needle, "foreign_model_header.h", 1),
            "foreign_runtime": lines.replace("verilated.h", "foreign_verilated.h", 1),
            "extra_compiler_dependency": lines + "foreign_dependency.hpp\n",
        })
    binary = canonical(obj / prefix)
    with binary.open("rb") as executable:
        require(executable.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "non_native_executable", top)
    report.update(cpp_dependency_roles=roles, cpp_dependency_manifest_sha256=digest(dep["driver"]),
                  model_dependency_manifest_sha256=digest(dep["unity"]),
                  rejected_cpp_dependency_controls=dep_tests["driver"],
                  rejected_model_dependency_controls=dep_tests["unity"])
    watched = {**model, **dep, **opens, **dependencies, "binary": binary}
    return binary, watched, stable(watched)


def buffer_result(raw):
    body = re.fullmatch(r"P106_READ_BUFFER_UNIT PASS checks=([1-9][0-9]*) cycles=([1-9][0-9]*) cases=([1-9][0-9]*)\n", raw)
    require(body is not None, "invalid_buffer_result", BUFFER_TOP)
    value = dict(zip(("checks", "cycles", "cases"), map(int, body.groups())))
    require(value == BUFFER_RESULT and sha(raw.encode("ascii")) == BUFFER_DIRECT["raw"],
            "changed_buffer_unit_trajectory", BUFFER_TOP)
    return value


def run_buffer(p105, probe, row, pins, tools, tool_paths, stock, rs):
    directory = probe.out / "buffer"
    directory.mkdir()
    verilator = tools[0]
    cpp = p105["canonical"](ROOT / BUFFER_CPP)
    hdl = (p105["canonical"](ROOT / BUFFER_RTL),)
    lint, translate = commands(p105, rs, stock, hdl, (), cpp, BUFFER_TOP, True)
    cpp_role = "repository/" + BUFFER_CPP.as_posix()
    row.update(scope="Separate buffer leaf with modeled ready/valid envelopes. Includes held hit reply and "
                     "same-address close/reopen with a newer source/group identity and different data without reset. "
                     "No mounted stock, PHY, RS1 or throughput credit.",
               assertions_enabled=True, warning_count=0, artifact_cap_bytes=BUFFER_CAP, top=BUFFER_TOP,
               hdl_roles=[BUFFER_RTL.as_posix()], cpp_role=cpp_role, bound_direct=BUFFER_DIRECT)
    for label, argv, seconds in zip(BUFFER_STEPS, (lint, translate), BUFFER_TIMEOUT):
        probe.step(label, (verilator, *argv), cwd=directory, timeout=seconds)
    row["rejected_warning_controls"] = p105["parse_controls"](rs["no_diagnostics"], {
        "verilator_warning": "%Warning-WIDTH: unexpected\n", "verilator_error": "%Error: unexpected\n",
        "native_warning": "fixture.cpp:1:3: warning: unexpected\n",
    })
    binary, paths, hashes = compiled_checked(
        p105, probe, directory, BUFFER_TOP, cpp, cpp_role, row, BUFFER_STEPS[2], BUFFER_TIMEOUT[2],
        tools, tool_paths, rs, translate, pins, {}, BUFFER_DIRECT, True,
    )
    raw = probe.step(BUFFER_STEPS[3], (binary,), cwd=directory, timeout=BUFFER_TIMEOUT[3])
    row.update(counts=buffer_result(raw), binary_sha256=hashes["binary"],
               stdout_sha256=probe.steps[BUFFER_STEPS[3]]["log_sha256"],
               steps={label.removeprefix("buffer-"): probe.steps[label] for label in BUFFER_STEPS})
    row["rejected_result_controls"] = p105["parse_controls"](buffer_result, {
        "duplicate": raw + raw, "missing": "", "extra": raw + "failure\n", "crlf": raw.replace("\n", "\r\n"),
        "bad_checks": raw.replace("checks=327", "checks=328"),
        "bad_cycles": raw.replace("cycles=197", "cycles=198"),
        "bad_cases": raw.replace("cases=9", "cases=8"),
    })
    require(p105["stable_paths"](paths) == hashes, "buffer_model_changed_after_sim", BUFFER_TOP)
    return paths, hashes

def expected_stdout(mode):
    return MODE_PREFIX[mode] + "".join(f" {key}={value}" for key, value in RESULTS[mode].items()) + "\n"


def native_results(mode, raw):
    expect = RESULTS[mode]
    pattern = re.escape(MODE_PREFIX[mode]) + "".join(f" {key}=(0|[1-9][0-9]*)" for key in expect) + r"\n"
    found = re.fullmatch(pattern, raw)
    require(found is not None, "invalid_exact_native_record", mode)
    row = dict(zip(expect, map(int, found.groups())))
    require(row == expect and sha(raw.encode("ascii")) == NATIVE_STDOUT_SHA256[mode]
            and row["mounts"] == 1 and row["checks"] > 0 and 0 < row["cycles"] < 18000,
            "changed_exact_native_trajectory", mode)
    refs = [row[f"ref{i}"] for i in range(4)]
    if mode == "wrong_first":
        allowed = {"checks", "cycles", "mounts", "cold_early_w", *(f"ref{i}" for i in range(4))}
        require(refs == [1, 1, 1, 1] and row["cold_early_w"] == 57
                and all(value == 0 for key, value in row.items() if key not in allowed),
                "wrong_format_admitted_tested_demand_or_snapshot", mode)
        return row
    require(refs == [0, 0, 0, 0] and row["cold_early_w"] == 0 and row["same_id_aw_hold"] >= 11
            and row["aw_a"] == row["aw_b"] == row["actual_b_a"] == row["actual_b_b"] == 1
            and row["c0_final_a"] == row["c0_final_b"] == 2
            and row["reserve_b"] == row["bind_b"] == row["loan_b"] == 1 and row["source_a_samples"] >= 8,
            "changed_original_source_payment_or_selection", mode)
    for side in ("b", "a"):
        require(row[f"payload_{side}"] == row[f"hits_{side}"] + row[f"misses_{side}"]
                and row[f"misses_{side}"] == row[f"c6_phy_{side}"] == row[f"c6_pay_{side}"],
                "logical_and_physical_c6_accounting_mixed", mode)
    require(row["guard_admits"] == row["native_returns"] == row["phy_reads"] + row["phy_writes"],
            "actual_native_phy_terminal_debt_drift", mode)
    corrected = int(mode == "corrected_first_b_read")
    require(row["phy_corrected"] == row["original_guard_corrected"] == row["source_corrected"] == corrected
            and row["corrected_retry_hold"] == 8 * corrected,
            "missing_exact_correction_or_followup_read_hold", mode)
    if mode == "upper_b_read_media_error":
        require(row["payload_b"] == 6 and row["hits_b"] == 4 and row["misses_b"] == 2 and row["fill_b"] == 1
                and row["decoded_b"] == 37 and row["paid_b0"] == row["paid_b2"] == 32
                and row["bank_commits"] == 8 and row["owner_drains"] == 2
                and row["phy_reads"] == 4 and row["phy_writes"] == 6 and row["phy_errors"] == 1
                and all(not row[key] for key in (
                    "payload_a", "decoded_a", "paid_a0", "paid_a2", "fill_a", "bind_a", "reserve_a", "loan_a",
                    "clear_a", "clear_b", "release_a", "release_b", "group_retires", "stock_waits",
                    "stock_txbar", "stock_wakes", "stock_loads", "prebind_hold", "old_dcr",
                )), "failed_upper_credit_or_unselected_A_promoted", mode)
    else:
        require(row["payload_b"] == row["payload_a"] == 10 and row["fill_a"] == row["fill_b"] == 2
                and row["misses_a"] == 2 and row["misses_b"] == 2 + corrected
                and row["phy_reads"] == 8 + corrected and row["phy_writes"] == 8 and row["phy_errors"] == 0
                and row["decoded_a"] == row["decoded_b"] == row["paid_a0"] == row["paid_a2"]
                == row["paid_b0"] == row["paid_b2"] == 72 and row["bank_commits"] == 36
                and row["owner_drains"] == row["stock_waits"] == row["stock_txbar"] == row["stock_wakes"]
                == row["stock_loads"] == 4 and row["group_retires"] == 2
                and row["bind_a"] == row["loan_a"] == row["reserve_a"] == row["release_a"] == row["release_b"]
                == row["clear_a"] == row["clear_b"] == row["old_dcr"] == 1 and row["prebind_hold"] >= 11,
                "stock_result_or_selected_retirement_changed", mode)
    return row


def result_controls(p105, mode, raw):
    fields = [f"{key}={value}" for key, value in RESULTS[mode].items()]
    return p105["parse_controls"](lambda text: native_results(mode, text), {
        "no_result": "", "duplicated_summary": raw + raw, "trailing_noise": raw + "unbound output\n",
        "missing_lf": raw.rstrip("\n"), "wrong_newline": raw.replace("\n", "\r\n"),
        "wrong_key": raw.replace(" checks=", " invalid_checks=", 1),
        "duplicated_key": raw.replace(" checks=", " cycles=", 1),
        "noncanonical_decimal": raw.replace(" checks=", " checks=0", 1),
        "signed_decimal": raw.replace(" checks=", " checks=+", 1),
        "wrong_order": MODE_PREFIX[mode] + " " + " ".join((fields[1], fields[0], *fields[2:])) + "\n",
        **{"other_mode_" + other: expected_stdout(other) for other in MODE_ORDER if mode != other},
        **{f"changed_{key}": raw.replace(f" {key}={value}", f" {key}={value+1}", 1)
           for key, value in RESULTS[mode].items()},
    })


def check_recorded_pins():
    words = (P105_POLICY_SHA256, SOURCE_LEDGER_SHA256, ANCESTOR_LEDGER_SHA256, PRODUCT_SHA256,
             PRODUCT_MANIFEST_SHA256, BUFFER_DIRECT["raw"], *NEW_PINS.values(), *NATIVE_STDOUT_SHA256.values(),
             *(stamp for entry in FIXTURE_PINS.values() for stamp in entry[1:]))
    for model in (DIRECT, BUFFER_DIRECT):
        require(set(model["frontend"]) == {"lint", "translate"} and set(model["build"]) == {"serial_compile", "classes"}
                and set(model["dep_count"]) == set(model["direct_deps"]) == set(model["normalized_deps"])
                == {"driver", "unity"} and model["opened_count"] == sum(model["role_counts"].values()),
                "unsealed_exact_model_manifest", TOP)
        words += (model["archive"], model["binary"], model["verfiles"], model["opened_ledger"],
                  *model["frontend"].values(), *model["build"].values(), *model["direct_deps"].values(),
                  *model["normalized_deps"].values())
    require(all(re.fullmatch(r"[0-9a-f]{64}", stamp) for stamp in words)
            and all(re.fullmatch(r"[0-9a-f]{40}", DIRECT[key]) for key in ("source", "tree", "parent"))
            and tuple(NATIVE_STDOUT_SHA256) == tuple(RESULTS) == MODE_ORDER
            and sum(entry["checks"] for entry in RESULTS.values()) == 319648
            and all(len(v) == 62 and tuple(v) == tuple(RESULTS["mounted"]) for v in RESULTS.values()),
            "unsealed_numeric_or_source_pin", TOP)


def verify(args, out, receipt, phase):
    phase[0] = "pins"
    check_recorded_pins()
    p105 = load_p105()
    policies, pins, source_paths, sources = inventory(p105)
    p103, snappy, host, stock, rs = policies
    tools, tool_paths, tool_sha = rs["configure_tools"](args)
    verilator, _, _, git, python = tools
    require(len(tool_sha) == 17 and tool_sha.keys() == tool_paths.keys(), "unexpected_pinned_tool_scope", TOP)
    receipt.update(
        tool_sha256=tool_sha, source_sha256=sources, source_ledger_sha256=SOURCE_LEDGER_SHA256,
        ancestor_ledger_sha256=ANCESTOR_LEDGER_SHA256,
        ancestor_policy_sha256=({P105_POLICY.as_posix(): P105_POLICY_SHA256}
                                | p103["POLICY_PIN"] | snappy["HOST_POLICY_PIN"] | host["ANCESTORS"]),
        frozen_stock_dependency_sha256=stock["FROZEN_SHA256"],
        frozen_stock_candidate_hdl_sha256=stock["RTL_SHA256"],
        frozen_rs_dependency_sha256=rs["SOURCE_LEDGER_SHA256"],
        inherited_warning_baseline={
            "count": len(stock["STOCK_RECORDS"]), "records": stock["STOCK_RECORDS"], "steps": ["lint", "translate"],
            "nonfatal_transport": True, "full_normalized_block_sha256": p103["WARNING_BLOCK_ORDER"],
        },
        assertion_flags=["-DASSERTIONS", "--assert"], stock_config_flags=list(stock["CONFIG_FLAGS"]),
        verilator_version=rs["VERILATOR_VERSION"],
        storage={"free_floor_bytes": rs["FLOOR"], "required_initial_free_bytes": rs["START"],
                 "sampled_abort_bytes": rs["ABORT"], "artifact_cap_bytes": rs["CAP"],
                 "sample_interval_seconds": rs["POLL_SECONDS"]},
    )
    ancestor, plan = step_order(p105, p103)
    probe = make_probe(p105, out, rs, receipt, phase, ancestor, plan)
    head = p103["clean_head"](probe, git, "before")
    receipt["checkout_head"] = head
    found = probe.step("git-tracked", (git, "--no-optional-locks", "-C", ROOT, "ls-files", "--error-unmatch",
                                       "--", *sorted(source_paths)), timeout=15).splitlines()
    require(len(found) == len(set(found)) == len(source_paths) and set(found) == set(source_paths),
            "untracked_bound_source", TOP)
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) == rs["VERILATOR_VERSION"] + "\n",
            "changed_tool_version", TOP)
    unit_paths, unit_hashes = run_buffer(p105, probe, receipt["buffer"], pins, tools, tool_paths, stock, rs)

    project = host["Project"](probe, python)
    hdl, includes, cpp, core, generated_open = prepare(p105, project, pins, policies)
    generated = project.generated_ledger()
    require(len(project.generated) == 38 and len(generated) == 57, "unexpected_projection_artifact_count", TOP)
    receipt["generated_source_sha256"] = generated
    receipt["generated_fixture_sha256"] = {role: generated[role] for role in
                                           ("p106-board/" + SV_NAME, "p106-cpp/" + CPP_NAME)}
    receipt["configured_header_sha256"] = stock["CONFIGURED_HEADER_SHA256"]
    lint, translate = commands(p105, rs, stock, hdl, includes, cpp, TOP, False)
    check, rejects = stock_warnings(p105, p103, stock, core)
    for label, argv, timeout in zip(("lint", "translate"), (lint, translate), STOCK_TIMEOUT[:2]):
        raw = probe.step(label, (verilator, *argv), timeout=timeout, stock_policy=check)
        receipt.setdefault("rejected_warning_controls", {})[label] = rejects(raw)

    compiled = {path: (path.relative_to(out).as_posix(), generated[path.relative_to(out).as_posix()])
                for path in generated_open}

    def source_role(path):
        return path.relative_to(ROOT if path.is_relative_to(ROOT) else out).as_posix()

    receipt["verilator_command_binding"] = {
        "hdl_top": TOP, "ordered_hdl": [source_role(path) for path in hdl],
        "ordered_includes": [source_role(path) for path in includes], "cpp": source_role(cpp),
        "cpp_sha256": p105["digest"](cpp), "cpp_standard": "c++17",
    }
    binary, stock_paths, stock_hashes = compiled_checked(
        p105, probe, out, TOP, cpp, source_role(cpp), receipt, "compile", STOCK_TIMEOUT[2],
        tools, tool_paths, rs, translate, pins, compiled, DIRECT, False,
    )
    digest, stable = p105["digest"], p105["stable_paths"]
    require(stock_hashes["binary"] != unit_hashes["binary"], "buffer_and_stock_model_aliased", TOP)
    for mode in MODE_ORDER:
        label, argv = MODE_LOG[mode], MODE_ARGS[mode]
        require(digest(binary) == stock_hashes["binary"], "shared_stock_model_changed_before_mode", mode)
        output = probe.step(label, (binary, *argv), timeout=STOCK_TIMEOUT[3])
        measures = native_results(mode, output)
        rejected = result_controls(p105, mode, output)
        require(digest(binary) == stock_hashes["binary"], "shared_stock_model_changed_after_mode", mode)
        info = probe.steps[label]
        receipt["modes"][mode] = {
            "argv": list(argv), "counts": measures, "steps": {"simulate": info},
            "stdout_sha256": info["log_sha256"], "binary_sha256": stock_hashes["binary"],
            "rejected_result_controls": rejected,
        }
    require(tuple(receipt["modes"]) == MODE_ORDER and p103["clean_head"](probe, git, "after") == head,
            "checkout_or_mode_list_changed", TOP)
    phase[0] = "postflight"
    project.postflight()
    probe.sample()
    require(tuple(probe.steps) == plan and probe.call_index == len(plan) and stable(source_paths) == sources
            and stable(tool_paths) == tool_sha and stable(stock_paths) == stock_hashes
            and stable(unit_paths) == unit_hashes
            and all(digest(out / item["log"]) == item["log_sha256"] for item in probe.steps.values()),
            "changed_evidence_inputs", "model, source, tool, generated files or step logs changed")
    receipt.update(assertions_enabled=True, binary_sha256=stock_hashes["binary"],
                   counts={m: receipt["modes"][m]["counts"] for m in MODE_ORDER},
                   rejected_result_controls={m: receipt["modes"][m]["rejected_result_controls"] for m in MODE_ORDER})


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        parser.error("--out-dir must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    receipt = {
        "schema_version": 1,
        "scope": "Four processes use one mounted-stock model; the buffer leaf runs on a different model. "
                 "Two genuine resident raw Snappy sources run serially on the existing stock pair. "
                 "In the normal run all 20 original c6 results pay; two clean demand beats per selected "
                 "source give four true c6 PHY READs and sixteen scoped hits. In the corrected run one real "
                 "corrected B-lower return passes to stock, does not allocate, and a genuine second lower "
                 "demand READ pays before allocation. A matched first-upper B READ error retains 32/0/32 "
                 "committed bytes; B parks and A remains unread and unreleased. Cold accepts the wrong-format "
                 "declaration, admits no tested demand, and emits modeled REF on all four lanes. "
                 "No default route, concurrent stock group, coherence, stale-media monitoring, hardware timing, "
                 "or throughput claim.",
        "mode_order": list(MODE_ORDER), "modes": {}, "steps": {}, "buffer": {},
        "bound_direct_source": DIRECT["source"], "bound_direct_tree": DIRECT["tree"], "bound_direct_parent": DIRECT["parent"],
        "bound_direct_model_sha256": DIRECT["binary"], "bound_direct_verfiles_sha256": DIRECT["verfiles"],
        "bound_direct_cpp_dependency_sha256": DIRECT["direct_deps"]["driver"],
        "bound_direct_model_dependency_sha256": DIRECT["direct_deps"]["unity"],
        "bound_direct_archive_sha256": DIRECT["archive"], "bound_direct_frontend_sha256": DIRECT["frontend"],
        "bound_direct_build_sha256": DIRECT["build"], "bound_direct_stdout_sha256": NATIVE_STDOUT_SHA256,
    }
    phase = ["preflight"]
    try:
        verify(args, out, receipt, phase)
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure={"phase": phase[0], "code": getattr(error, "code", "tool_or_io_error")})
        print(f"{phase[0]}: {error}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    with (out / "summary.json").open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(receipt, indent=2) + "\n")
    print(f"Modeled resident source snapshot {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
