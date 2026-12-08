#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rebuild the optional readback-qualified upload to the existing paired stock path."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
DV = Path("hw/dv/hbm_de")
TARGET = "dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile"
TOP = "tb_" + TARGET + "_top"
SV_NAME, CPP_NAME = TOP + ".sv", "tb_" + TARGET + ".cpp"
PRODUCT = "VX_" + TARGET + ".sv"
RUNNER = DV / ("run_" + TARGET + ".py")
P106_POLICY = DV / "run_dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile.py"
P106_POLICY_SHA256 = "1e105a61f8c23aac06982e4f609a69461939c70169fbb1f69041cdcad97a006a"
ANCESTOR_LEDGER_SHA256 = "843ccaa6190c9c175d8892790786a69951a7c5d2801c49e51b5cec5e78724e18"
SOURCE_LEDGER_SHA256 = "ae815e47ce5d973ec0320c3939a76d12d150105a9e4ed91556237fb92f49fe1b"
AUDITOR = Path("hw/rtl/dxa/v2/VX_dxa_v2_guarded_resident_upload_verify.sv")
PRODUCT_GENERATOR = Path("hw/scripts") / ("derive_" + TARGET + ".py")
BOARD_GENERATOR = DV / "derive_p112_audited_stock_board.py"
CPP_GENERATOR = DV / "derive_p112_audited_stock_cpp.py"
NEW_PINS = {
    AUDITOR.as_posix(): "a23b567e3d9933a0e4bc7f3a4dfc7488bf648a2c5ed951decbb1163d0e6c0c92",
    PRODUCT_GENERATOR.as_posix(): "b78533ad1b76021485a786a19f1ec6e257d717a392407c3e6abde4758068d7d9",
    BOARD_GENERATOR.as_posix(): "ad32d72b7ec5f9ca2ab5566fe4bb5bbabc3b7f920912fadfc8c00bf07c51fd3e",
    CPP_GENERATOR.as_posix(): "6a399361a1ef7ef4d9bec162a7adcff6d19b436f900a1e5f05f42f573fd64850",
}
PRODUCT_SHA256 = "49ec97dd8f2b8c8232ad70d81539e8e703494d032187715ca3f04755655f9775"
PRODUCT_MANIFEST = "p112-product-manifest.json"
PRODUCT_MANIFEST_SHA256 = "09141cd4e2d585dc384ef4595d956d5b0061e60c83523bb24a41a9eadb10c536"
FIXTURE = {
    "board": (SV_NAME, "7d0dbf0cddaf67601b4650749a7c534473d60b429dcfc2684be5380a4602645c",
              "bd482231f52d3febdd277e9801f8d5dbfb2dafe931c3dfc3686921db5372e514"),
    "driver": (CPP_NAME, "db20a01c9a46f281e5475fc9b6ed550c643c294d6a1e80cbe1f6002ed61734d5",
               "1687d07df3c9ace6d4f77af48d6ea48ab59e59a9fe1e1f84784ac35df64fc773"),
}
CPP_REPLACEMENTS = 76
EXPECTED_OPEN_COUNTS = {"tool": 3, "generated": 9, "git": 182}
EXPECTED_OPEN_LEDGER = "0d6272018d5243fec570878fbc68321aaf5db25bd9bf5a6a160b7ec873a59ea0"
# Actual detached evidence, never substituted at runtime for rebuilding RTL.
DIRECT = {
    "source": "66ac2e5a8ae8376038c05963ff857e6941966d4c",
    "tree": "ff6d011aba8da50cda0fe3dcd00f288b4102cf8e",
    "parent": "66c84c4d54f7b0842bab51fed606e8ba9fccaa8e",
    "archive": "577364b0cbe3aa807875a3bace9f49a6439ec1dd033afa5d033e4e77f56359b3",
    "artifact_count": 108,
    "binary": "de924d0d8888d21180fa97a3e894c557ac6278610bb7a73fa824b74344b96d80",
    "verfiles": "0462a279facda0cc56197f7f7365c5d94a3a067b98b9acfe709129b01223ecbc",
    "verified_summary": "825ef09fece97c334542f4176b3f9a7a0ea135d083d3cca00d4c848f36f01865",
    "opened_count": 194,
    "opened_ledger": "0d6272018d5243fec570878fbc68321aaf5db25bd9bf5a6a160b7ec873a59ea0",
    "role_counts": {"tool":3,"git":182,"generated":9},
    "frontend": {"lint":"e4c57619dec721541404520cc14beb6c56500c250258bea9c35869d4fc78dc0d","translate":"d0c25f9313d016fadf5e2c23e17fe0ccb3f30aa9f82c5cd089f850b75160f036"},
    "build": {"serial_compile":"f6e3d94715fadb083ec54d73e9feadac950f549e9c908553243dc1e4c9c82a70","classes":"8d6329cbba960a255442f0b822bcf19f97e3e28589dfa7f271d03f692ee34fb4"},
    "direct_deps": {"driver":"0990fa4da90fb4b3b38473439ef559aa13fc034d8457b30cddb3d9f2bf55bd6b","unity":"8d8c98574b75cccf0b05f8df4340ed358f83f02de574229f0a8b77d1ed60a0fd"},
    "normalized_deps": {"driver":"677f5880e4045f930c20c7e04dba7bc0e5c99baedcc5a175b4c689c734c37d43","unity":"c41223cb78e5c996b2c7260d2e6f3efec9ca61169fcc6434b68f41b38ac21691"},
    "dep_count": {"driver":7,"unity":99},
    "cases": {
        "mounted": {
            "sha256": "5108c78bc38ad63762809b237001f90411ba32207253c911a3821e511e4ee38f",
            "counts": {
                "checks": 162973, "cycles": 3119, "mounts": 1,
                "aw_a": 1, "aw_b": 1, "actual_b_a": 1,
                "actual_b_b": 1, "same_id_aw_hold": 11, "c0_final_a": 2,
                "c0_final_b": 2, "loan_b": 1, "loan_a": 1,
                "reserve_b": 1, "reserve_a": 1, "clear_b": 1,
                "clear_a": 1, "bind_b": 1, "bind_a": 1,
                "prebind_hold": 11, "old_dcr": 1, "source_a_samples": 1220,
                "payload_b": 10, "payload_a": 10, "decoded_b": 72,
                "decoded_a": 72, "paid_b0": 72, "paid_b2": 72,
                "paid_a0": 72, "paid_a2": 72, "bank_commits": 36,
                "stock_waits": 4, "stock_txbar": 4, "stock_wakes": 4,
                "stock_loads": 4, "owner_drains": 4, "group_retires": 2,
                "release_b": 1, "release_a": 1, "phy_reads": 12,
                "phy_writes": 8, "phy_errors": 0, "native_returns": 20,
                "guard_admits": 20, "cold_early_w": 0, "hits_b": 8,
                "hits_a": 8, "misses_b": 2, "misses_a": 2,
                "fill_b": 2, "fill_a": 2, "c6_phy_b": 2,
                "c6_phy_a": 2, "c6_pay_b": 2, "c6_pay_a": 2,
                "audit_capture_a": 2, "audit_capture_b": 2, "audit_commands_a": 1,
                "audit_commands_b": 1, "audit_reads_a": 2, "audit_reads_b": 2,
                "audit_receipts_a": 1, "audit_receipts_b": 1, "audit_prefix_a": 128,
                "audit_prefix_b": 128, "audit_status_a": 0, "audit_status_b": 0,
                "audit_pre_b_a": 11, "audit_pre_b_b": 9, "audit_report_hold_a": 8,
                "audit_report_hold_b": 8, "c7_phy_reads": 4, "qualified_final": 0,
                "parked_final": 0, "clean_wrong_backing": 0, "stock_pre_b_hold": 9,
                "stock_pre_audit_receipt": 138, "stock_held_audit_receipt": 8, "parked_b_submit_hold": 0,
                "parked_b_during_a": 0, "ref0": 0, "ref1": 0,
                "ref2": 0, "ref3": 0,
            },
        },
        "upper_b_audit_mismatch": {
            "sha256": "3d06087ad155a173a6adb31fdf2ded65146b1f6f2d3f0430780f9bf34081be8c",
            "counts": {
                "checks": 95269, "cycles": 1886, "mounts": 1,
                "aw_a": 1, "aw_b": 1, "actual_b_a": 1,
                "actual_b_b": 1, "same_id_aw_hold": 11, "c0_final_a": 2,
                "c0_final_b": 2, "loan_b": 0, "loan_a": 1,
                "reserve_b": 0, "reserve_a": 1, "clear_b": 0,
                "clear_a": 1, "bind_b": 0, "bind_a": 1,
                "prebind_hold": 0, "old_dcr": 0, "source_a_samples": 0,
                "payload_b": 0, "payload_a": 10, "decoded_b": 0,
                "decoded_a": 72, "paid_b0": 0, "paid_b2": 0,
                "paid_a0": 72, "paid_a2": 72, "bank_commits": 18,
                "stock_waits": 2, "stock_txbar": 2, "stock_wakes": 2,
                "stock_loads": 2, "owner_drains": 2, "group_retires": 1,
                "release_b": 0, "release_a": 1, "phy_reads": 8,
                "phy_writes": 6, "phy_errors": 0, "native_returns": 14,
                "guard_admits": 14, "cold_early_w": 0, "hits_b": 0,
                "hits_a": 8, "misses_b": 0, "misses_a": 2,
                "fill_b": 0, "fill_a": 2, "c6_phy_b": 0,
                "c6_phy_a": 2, "c6_pay_b": 0, "c6_pay_a": 2,
                "audit_capture_a": 2, "audit_capture_b": 2, "audit_commands_a": 1,
                "audit_commands_b": 1, "audit_reads_a": 2, "audit_reads_b": 2,
                "audit_receipts_a": 1, "audit_receipts_b": 1, "audit_prefix_a": 128,
                "audit_prefix_b": 64, "audit_status_a": 0, "audit_status_b": 3,
                "audit_pre_b_a": 11, "audit_pre_b_b": 9, "audit_report_hold_a": 8,
                "audit_report_hold_b": 8, "c7_phy_reads": 4, "qualified_final": 0,
                "parked_final": 2, "clean_wrong_backing": 1, "stock_pre_b_hold": 0,
                "stock_pre_audit_receipt": 0, "stock_held_audit_receipt": 0, "parked_b_submit_hold": 12,
                "parked_b_during_a": 1220, "ref0": 0, "ref1": 0,
                "ref2": 0, "ref3": 0,
            },
        },
        "upper_b_read_media_error": {
            "sha256": "334e2ba61edfde2482e0cd5667c6c242ecdae368d8ac5aca8d0fb35305c96b13",
            "counts": {
                "checks": 77072, "cycles": 1530, "mounts": 1,
                "aw_a": 1, "aw_b": 1, "actual_b_a": 1,
                "actual_b_b": 1, "same_id_aw_hold": 11, "c0_final_a": 2,
                "c0_final_b": 2, "loan_b": 1, "loan_a": 0,
                "reserve_b": 1, "reserve_a": 0, "clear_b": 0,
                "clear_a": 0, "bind_b": 1, "bind_a": 0,
                "prebind_hold": 0, "old_dcr": 0, "source_a_samples": 881,
                "payload_b": 6, "payload_a": 0, "decoded_b": 37,
                "decoded_a": 0, "paid_b0": 32, "paid_b2": 32,
                "paid_a0": 0, "paid_a2": 0, "bank_commits": 8,
                "stock_waits": 0, "stock_txbar": 0, "stock_wakes": 0,
                "stock_loads": 0, "owner_drains": 2, "group_retires": 0,
                "release_b": 0, "release_a": 0, "phy_reads": 8,
                "phy_writes": 6, "phy_errors": 1, "native_returns": 14,
                "guard_admits": 14, "cold_early_w": 0, "hits_b": 4,
                "hits_a": 0, "misses_b": 2, "misses_a": 0,
                "fill_b": 1, "fill_a": 0, "c6_phy_b": 2,
                "c6_phy_a": 0, "c6_pay_b": 2, "c6_pay_a": 0,
                "audit_capture_a": 2, "audit_capture_b": 2, "audit_commands_a": 1,
                "audit_commands_b": 1, "audit_reads_a": 2, "audit_reads_b": 2,
                "audit_receipts_a": 1, "audit_receipts_b": 1, "audit_prefix_a": 128,
                "audit_prefix_b": 128, "audit_status_a": 0, "audit_status_b": 0,
                "audit_pre_b_a": 11, "audit_pre_b_b": 9, "audit_report_hold_a": 8,
                "audit_report_hold_b": 8, "c7_phy_reads": 4, "qualified_final": 3,
                "parked_final": 2, "clean_wrong_backing": 0, "stock_pre_b_hold": 9,
                "stock_pre_audit_receipt": 138, "stock_held_audit_receipt": 8, "parked_b_submit_hold": 0,
                "parked_b_during_a": 0, "ref0": 0, "ref1": 0,
                "ref2": 0, "ref3": 0,
            },
        },
        "wrong_first": {
            "sha256": "d38f3521793525bc7d93f64b97d39138692a43d542de9c26acf04caf1907482c",
            "counts": {
                "checks": 3203, "cycles": 64, "mounts": 1,
                "aw_a": 0, "aw_b": 0, "actual_b_a": 0,
                "actual_b_b": 0, "same_id_aw_hold": 0, "c0_final_a": 0,
                "c0_final_b": 0, "loan_b": 0, "loan_a": 0,
                "reserve_b": 0, "reserve_a": 0, "clear_b": 0,
                "clear_a": 0, "bind_b": 0, "bind_a": 0,
                "prebind_hold": 0, "old_dcr": 0, "source_a_samples": 0,
                "payload_b": 0, "payload_a": 0, "decoded_b": 0,
                "decoded_a": 0, "paid_b0": 0, "paid_b2": 0,
                "paid_a0": 0, "paid_a2": 0, "bank_commits": 0,
                "stock_waits": 0, "stock_txbar": 0, "stock_wakes": 0,
                "stock_loads": 0, "owner_drains": 0, "group_retires": 0,
                "release_b": 0, "release_a": 0, "phy_reads": 0,
                "phy_writes": 0, "phy_errors": 0, "native_returns": 0,
                "guard_admits": 0, "cold_early_w": 57, "hits_b": 0,
                "hits_a": 0, "misses_b": 0, "misses_a": 0,
                "fill_b": 0, "fill_a": 0, "c6_phy_b": 0,
                "c6_phy_a": 0, "c6_pay_b": 0, "c6_pay_a": 0,
                "audit_capture_a": 0, "audit_capture_b": 0, "audit_commands_a": 0,
                "audit_commands_b": 0, "audit_reads_a": 0, "audit_reads_b": 0,
                "audit_receipts_a": 0, "audit_receipts_b": 0, "audit_prefix_a": 0,
                "audit_prefix_b": 0, "audit_status_a": 0, "audit_status_b": 0,
                "audit_pre_b_a": 0, "audit_pre_b_b": 0, "audit_report_hold_a": 0,
                "audit_report_hold_b": 0, "c7_phy_reads": 0, "qualified_final": 0,
                "parked_final": 0, "clean_wrong_backing": 0, "stock_pre_b_hold": 0,
                "stock_pre_audit_receipt": 0, "stock_held_audit_receipt": 0, "parked_b_submit_hold": 0,
                "parked_b_during_a": 0, "ref0": 1, "ref1": 1,
                "ref2": 1, "ref3": 1,
            },
        },
    },
}
MODE_ORDER = ("mounted", "upper_b_audit_mismatch", "upper_b_read_media_error", "wrong_first")
PROJECT_STEPS = ("derive-p112-product-top", "derive-p112-product-manifest", "derive-p112-board", "derive-p112-driver")
STOCK_TIMEOUT = (90, 100, 280, 75)
TOOL_PATH = re.compile(r"/[A-Za-z0-9_./-]+")
HEX = re.compile(r"[0-9a-f]{64}")
GIT_HEX = re.compile(r"[0-9a-f]{40}")
COUNTER = re.compile(r"([a-z][a-z0-9_]*)=(0|[1-9][0-9]*)")


class GateError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def require(condition, code, detail):
    if not condition:
        raise GateError(code, detail)


def sha(raw):
    return sha256(raw).hexdigest()


def load_p106():
    path = ROOT / P106_POLICY
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical_p106_policy", path.name)
    raw = path.read_bytes()
    require(sha(raw) == P106_POLICY_SHA256, "frozen_p106_policy_changed", path.name)
    scope = {"__file__": str(path), "__name__": "_p112_frozen_p106"}
    exec(compile(raw, str(path), "exec", dont_inherit=True), scope)
    require(scope["ROOT"] == ROOT and scope["RUNNER"] == P106_POLICY, "wrong_old_policy_checkout", path.name)
    return scope


def inventory(p106, p105):
    policies, old_pins, _, prior = p106["inventory"](p105)
    require(len(old_pins) == 246 and len(prior) == 247
            and prior[P106_POLICY.as_posix()] == P106_POLICY_SHA256 and p105["ledger"](prior) == ANCESTOR_LEDGER_SHA256
            and prior.keys().isdisjoint(NEW_PINS), "inherited_stock_source_scope", TARGET)
    pins = prior | NEW_PINS
    require(set(NEW_PINS) == {p.as_posix() for p in (AUDITOR, PRODUCT_GENERATOR, BOARD_GENERATOR, CPP_GENERATOR)}
            and len(pins) == 251 and RUNNER.as_posix() not in pins and p105["ledger"](pins) == SOURCE_LEDGER_SHA256,
            "checked_source_inventory_changed", TARGET)
    paths = {role: p105["canonical"](ROOT / role) for role in (*pins, RUNNER.as_posix())}
    seen = p105["stable_paths"](paths)
    require(len(seen) == 252 and {role: seen[role] for role in pins} == pins, "tracked_input_digest_changed", TARGET)
    return policies, pins, paths, seen


def mode_step(mode):
    return "simulate-" + mode.replace("_", "-")


def step_order(p106, p105, p103):
    old_anchor, old = p106["step_order"](p105, p103)
    require(len(old) == 74 and old[:5] == old_anchor[:5] and old[5:9] == p106["BUFFER_STEPS"]
            and old[-14:-10] == p106["PROJECT_STEPS"] and old[-10:-7] == ("lint", "translate", "compile")
            and old[-7:-3] == tuple(p106["MODE_LOG"][mode] for mode in p106["MODE_ORDER"])
            and old[-3:] == ("git-root-after", "git-head-after", "git-status-after"),
            "inherited_run_order_changed", TARGET)
    plan = (*old[:5], *old[9:-10], *PROJECT_STEPS, *old[-10:-7], *(mode_step(m) for m in MODE_ORDER), *old[-3:])
    require(len(plan) == len(set(plan)) == 70 + len(MODE_ORDER), "wrong_project_step_order", TARGET)
    return old_anchor, plan


def make_probe(p105, out, rs, receipt, phase, anchor, plan):
    class Probe(p105["Probe"]):
        def __init__(self):
            super().__init__(out, rs, receipt, phase, anchor)
            self.plan = plan

        def sample(self, reserve=False):
            require(not any((self.out / item).exists() for item in ("selector", "buffer", "upload-audit-unit")),
                    "ancestor_unit_outside_mounted_scope", TARGET)
            super().sample(reserve)

    return Probe()


def fixture(project, step, generator, sources, kind, expect):
    name, digest, receipt_digest = FIXTURE[kind]
    directory = project.out / ("p112-board" if kind == "board" else "p112-cpp")
    directory.mkdir()
    raw = project.probe.step(step, (project.python, "-B", ROOT / generator, *sources, directory / name),
                             exact_stdout=receipt_digest)
    require(json.loads(raw) == expect, "fixture_inverse_changed", name)
    return project.remember(directory, {name: digest})[name]


def prepare(p106, p105, project, pins, policies):
    before, includes, old_cpp, core, old_opens = p106["prepare"](p105, project, pins, policies)
    old_top, old_board = before[-2:]
    require(len(before) == len(set(before)) == 53 and len(includes) == 11 and len(old_opens) == 9
            and old_top.name == p106["PRODUCT"] and old_board.name == p106["SV_NAME"]
            and old_cpp.name == p106["CPP_NAME"] and old_opens[-2:] == before[-2:]
            and p105["digest"](old_top) == p106["PRODUCT_SHA256"],
            "frozen_buffered_product_or_trace_changed", TARGET)

    auditor = ROOT / AUDITOR
    argv = (project.python, "-B", ROOT / PRODUCT_GENERATOR, "--p106", old_top, "--auditor", auditor, "--emit")
    raw = project.probe.step(PROJECT_STEPS[0], (*argv, "top"), exact_stdout=PRODUCT_SHA256)
    info = project.probe.step(PROJECT_STEPS[1], (*argv, "manifest"), exact_stdout=PRODUCT_MANIFEST_SHA256)
    manifest = json.loads(info)
    require(manifest["artifact"] == PRODUCT and manifest["projected_sha256"] == PRODUCT_SHA256
            and manifest["audit_leaf_sha256"] == pins[AUDITOR.as_posix()] and manifest["inverse_verified"] is True
            and manifest["source_sha256"] == p106["PRODUCT_SHA256"]
            and manifest["prior_p66_and_c6_path_retained"] is True
            and manifest["foreground_clients"] == 8 and manifest["audit_client"] == 7
            and manifest["edit_count"] == len(manifest["edits"]) == 10
            and manifest["auditor_connections"] == 57 and len(set(manifest["external_audit_ports"])) == 22,
            "audited_product_inverse_changed", TARGET)
    rtl = p105["write_product"](project, "p112-prod", {
        PRODUCT: (raw, PRODUCT_SHA256), PRODUCT_MANIFEST: (info, PRODUCT_MANIFEST_SHA256),
    })[PRODUCT]
    board = fixture(project, PROJECT_STEPS[2], BOARD_GENERATOR, (old_board, auditor), "board", {
        "audit_client": 7, "audit_leaf_sha256": pins[AUDITOR.as_posix()], "edits": 21, "first_patrol_client": 8,
        "foreground_clients": 8, "inverse": True, "new_audit_pins": 22, "passive_taps": 10,
        "old_board_sha256": p106["FIXTURE_PINS"]["sv"][1], "projected_board": SV_NAME,
        "projected_board_sha256": FIXTURE["board"][1],
    })
    cpp = fixture(project, PROJECT_STEPS[3], CPP_GENERATOR, (old_cpp,), "driver", {
        "driver_sha256": FIXTURE["driver"][1], "old_driver_sha256": p106["FIXTURE_PINS"]["cpp"][1],
        "inverse": True, "replacement_sites": CPP_REPLACEMENTS,
    })
    # Inverse ancestors are generated but never opened as active P112 units.
    hdl = (*before[:-2], auditor, rtl, board)
    to_open = (*old_opens[:-2], rtl, board)
    require(len(hdl) == len(set(hdl)) == 54 and len(to_open) == len(set(to_open)) == 9
            and old_top not in hdl and old_board not in hdl and old_cpp not in hdl
            and all(TOOL_PATH.fullmatch(str(p)) for p in (*hdl, *includes, cpp)),
            "wrong_audited_stock_source_order", TARGET)
    return hdl, includes, cpp, core, to_open


def stock_warnings(p106, p105, p103, stock, core):
    exact, negative = p106["stock_warnings"](p105, p103, stock, core)
    current = f"In instance '{TOP}.u_dut."
    old = f"In instance '{p106['TOP']}.u_dut."

    def normalize(raw):
        return raw.replace(current, old)

    def check(raw):
        require(raw.count(current) == 5 and old not in raw, "wrong_audited_stock_instance", TOP)
        return exact(normalize(raw))

    def controls(raw):
        return [*negative(normalize(raw)), *p105["parse_controls"](check, {
            "other_audited_stock_instance": raw.replace(current, f"In instance '{TOP}.other.", 1),
            "old_audited_board_omitted": normalize(raw),
        })]

    return check, controls


def frontend_controls(p105, check, raw):
    cmd = next(line for line in raw.splitlines(keepends=True) if line.startswith("C "))
    opened = next(line for line in raw.splitlines(keepends=True) if line.startswith("S "))
    old_size = shlex.split(opened)[1]
    new_size = re.sub(r"^S( +)[0-9]+", lambda m: "S" + m[1] + str(int(old_size) + 1), opened, count=1)
    commands = {
        "wrong_top": cmd.replace("--top-module " + TOP, "--top-module foreign_top", 1),
        "wrong_cpp": cmd.replace(CPP_NAME, "foreign.cpp", 1),
        "wrong_cpp_standard": cmd.replace("-std=c++17", "-std=c++20", 1),
        "missing_assert": cmd.replace(" --assert", "", 1),
        "missing_assert_define": cmd.replace(" -DASSERTIONS", "", 1),
        "foreign_include": cmd.replace(" -Wall ", " -Wall -I/foreign ", 1),
        "broader_waiver": cmd.replace("-Wno-fatal", "-Wno-fatal -Wno-WIDTH", 1),
        "other_auditor": cmd.replace(AUDITOR.name, "foreign_upload_auditor.sv", 1),
        "other_product": cmd.replace(PRODUCT, "foreign_audited_product.sv", 1),
        "other_board": cmd.replace(SV_NAME, "foreign_passive_board.sv", 1),
        "wrong_input_order": cmd.replace(AUDITOR.name, "swap.sv", 1).replace(
            PRODUCT, AUDITOR.name, 1).replace("swap.sv", PRODUCT, 1),
    }
    require(all(new != cmd for new in commands.values()) and new_size != opened, "unexercised_frontend_control", TOP)
    return p105["parse_controls"](check, {
        **{label: raw.replace(cmd, new, 1) for label, new in commands.items()},
        "duplicate_command": raw + cmd,
        "duplicate_open": raw + opened,
        "missing_open": raw.replace(opened, "", 1),
        "wrong_file_size": raw.replace(opened, new_size, 1),
        "foreign_open": raw.replace(opened, opened[:opened.rindex(' "') + 2] + '/foreign.sv"\n', 1),
    })


def compile_native(p106, p105, probe, receipt, tools, tool_paths, rs, cpp, cpp_role, argv, pins, opened_generated):
    probe.phase[0] = "stock-frontend-inputs"
    canonical, digest, stable = p105["canonical"], p105["digest"], p105["stable_paths"]
    obj, prefix = probe.out / "obj", "V" + TOP
    model = {role: canonical(obj / (prefix + suffix)) for role, suffix in (
        ("classes", "_classes.mk"), ("makefile", ".mk"), ("verfiles", "__verFiles.dat"),
    )}
    require(re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", model["classes"].read_bytes()) == [b"0"],
            "parallel_unity_generation", TOP)
    before = stable(model)
    raw = model["verfiles"].read_bytes().decode("utf-8", "strict")
    check = lambda transcript: p106["opened_inputs"](p105, transcript, argv, pins, opened_generated,
                                                     tool_paths, rs, DIRECT, False)
    opened, opened_sha = check(raw)
    receipt.update(
        verilator_input_sha256=opened_sha, opened_input_ledger_sha256=DIRECT["opened_ledger"],
        opened_input_role_counts=DIRECT["role_counts"], verfiles_sha256=before["verfiles"],
        class_manifest_sha256=before["classes"], model_makefile_sha256=before["makefile"],
        rejected_manifest_controls=frontend_controls(p105, check, raw),
    )

    probe.sample(reserve=True)
    _, make, cxx, _, _ = tools
    cxx_arg = shlex.quote(str(cxx))
    probe.step("compile", (make, "-j1", "-f", prefix + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                           "CXX=" + cxx_arg, "LINK=" + cxx_arg), cwd=obj, timeout=STOCK_TIMEOUT[2])
    require(not any(p.suffix in (".pch", ".gch") for p in obj.rglob("*")) and stable(model) == before,
            "changed_translation_or_pch_object", TOP)

    probe.phase[0] = "stock-compiler-inputs"
    deps = {"driver": canonical(obj / (cpp.stem + ".d")), "unity": canonical(obj / (prefix + "__ALL.d"))}
    checked, controls, dep_paths = {}, {}, {}
    for kind, path in deps.items():
        transcript = path.read_bytes().decode("utf-8", "strict")
        parse = lambda data: p105["compiler_roles"](data, kind, cpp, cpp_role, TOP, obj, tool_paths, rs, DIRECT)
        checked[kind], inputs = parse(transcript)
        dep_paths.update({kind + "/" + role: item for role, item in inputs.items()})
        needle = prefix + (".h" if kind == "driver" else "__Syms.h")
        controls[kind] = p105["parse_controls"](parse, {
            "foreign_model_header": transcript.replace(needle, "foreign_model.h", 1),
            "foreign_runtime_header": transcript.replace("verilated.h", "foreign_verilated.h", 1),
            "extra_compiler_header": transcript + "foreign_dependency.hpp\n",
        })
    binary = canonical(obj / prefix)
    with binary.open("rb") as executable:
        require(executable.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "not_a_native_binary", TOP)
    receipt.update(
        cpp_dependency_roles=checked, cpp_dependency_manifest_sha256=digest(deps["driver"]),
        model_dependency_manifest_sha256=digest(deps["unity"]), rejected_cpp_dependency_controls=controls["driver"],
        rejected_model_dependency_controls=controls["unity"],
    )
    watched = {"model/" + role: item for role, item in model.items()} | {
        "open/" + role: item for role, item in opened.items()
    } | {"dep/" + role: item for role, item in deps.items()} | dep_paths | {"binary": binary}
    return binary, watched, stable(watched)


def prove_distinct_boundaries(mode, row):
    # These audit receipts describe checked source images, not c0 WRITE
    # credit, c6 snapshot acquisition, or stock/TXBAR completion.
    def counts(expected, scope):
        require(all(row.get(key) == number for key, number in expected.items()), scope, mode)

    if mode == "wrong_first":
        counts({key: 0 for key in ("actual_b_a", "actual_b_b", "c0_final_a", "c0_final_b", "audit_commands_a",
                                  "audit_commands_b", "audit_receipts_a", "audit_receipts_b", "c7_phy_reads",
                                  "c6_phy_a", "c6_phy_b", "loan_a", "loan_b", "bind_a", "bind_b", "stock_wakes",
                                  "group_retires", "release_a", "release_b")}, "cold_source_or_stock_admission")
        counts({name: 1 for name in ("ref0", "ref1", "ref2", "ref3")}, "cold_refresh_witness")
        require(row.get("cold_early_w", 0) > 0, "missing_held_cold_host_offer", mode)
        return

    counts({f"{key}_{slot}": n for slot in ("a", "b") for key, n in (
        ("actual_b", 1), ("c0_final", 2), ("audit_capture", 2), ("audit_commands", 1),
        ("audit_reads", 2), ("audit_receipts", 1),
    )} | {"c7_phy_reads": 4, "audit_status_a": 0, "audit_prefix_a": 128},
        "upload_b_or_c7_audit_credit_conflated")
    require(all(row.get(key, 0) > 0 for key in
                ("audit_pre_b_a", "audit_pre_b_b", "audit_report_hold_a", "audit_report_hold_b")),
            "missing_held_original_b_or_audit_receipt", mode)

    if mode == "mounted":
        counts({"audit_status_b": 0, "audit_prefix_b": 128, "c6_phy_a": 2, "c6_phy_b": 2,
                "bind_a": 1, "bind_b": 1, "stock_wakes": 4, "stock_loads": 4,
                "group_retires": 2, "release_a": 1, "release_b": 1, "parked_final": 0},
               "clean_audit_not_followed_by_distinct_stock_and_retirement")
    elif mode == "upper_b_audit_mismatch":
        counts({"audit_status_b": 3, "audit_prefix_b": 64, "clean_wrong_backing": 1, "phy_errors": 0,
                "reserve_b": 0, "bind_b": 0, "loan_b": 0, "c6_phy_b": 0, "release_b": 0,
                "bind_a": 1, "c6_phy_a": 2, "group_retires": 1, "release_a": 1, "stock_wakes": 2,
                "parked_final": 2}, "clean_wrong_image_started_stock_or_blocked_peer")
        require(row.get("parked_b_submit_hold", 0) > 0 and row.get("parked_b_during_a", 0) > 0,
                "missing_mismatch_hold_or_peer_observation", mode)
    else:
        counts({"audit_status_b": 0, "audit_prefix_b": 128, "bind_b": 1, "bind_a": 0,
                "c6_phy_b": 2, "c6_pay_b": 2, "c6_phy_a": 0, "phy_errors": 1,
                "decoded_b": 37, "paid_b0": 32, "paid_b2": 32, "owner_drains": 2,
                "stock_wakes": 0, "stock_loads": 0, "group_retires": 0, "release_b": 0, "release_a": 0,
                "parked_final": 2}, "post_audit_media_failure_misclassified_or_escaped")
    if mode != "upper_b_audit_mismatch":
        require(all(row.get(key, 0) > 0 for key in
                    ("stock_pre_b_hold", "stock_pre_audit_receipt", "stock_held_audit_receipt")),
                "missing_stock_before_c7_refusal_witness", mode)


def results(mode, raw):
    prefix = "PASS " + TARGET + "_" + mode + " "
    require(raw.startswith(prefix) and raw.endswith("\n") and len(raw.splitlines()) == 1,
            "wrong_native_stdout", mode)
    rows = {}
    for field in raw[len(prefix):-1].split(" "):
        word = COUNTER.fullmatch(field)
        require(word is not None and word[1] not in rows, "malformed_native_counter", mode)
        rows[word[1]] = int(word[2])
    prove_distinct_boundaries(mode, rows)
    sealed = DIRECT["cases"][mode]
    require(rows == sealed["counts"] and sha(raw.encode("utf-8")) == sealed["sha256"],
            "changed_native_trajectory", mode)
    return rows


def result_controls(p105, mode, raw, measures):
    first = f"checks={measures['checks']}"
    changed = f"checks={measures['checks']+1}"
    return p105["parse_controls"](lambda transcript: results(mode, transcript), {
        "repeated_summary": raw + raw,
        "duplicate_counter": raw[:-1] + " " + first + "\n",
        "wrong_counter": raw.replace(first, changed, 1),
        "missing_counter": raw[:raw.rindex(" ")] + "\n",
        "stale_fixture_prefix": raw.replace(TARGET, "foreign_fixture", 1),
    })


def validate_pins():
    require(isinstance(DIRECT, dict) and tuple(DIRECT["cases"]) == MODE_ORDER
            and all(isinstance(s, str) and HEX.fullmatch(s) for s in
                    (SOURCE_LEDGER_SHA256, FIXTURE["driver"][1], FIXTURE["driver"][2], *NEW_PINS.values()))
            and type(CPP_REPLACEMENTS) is int and CPP_REPLACEMENTS > 0,
            "unsealed_p112_direct_model", TARGET)
    require(DIRECT["parent"] == "66c84c4d54f7b0842bab51fed606e8ba9fccaa8e"
            and all(GIT_HEX.fullmatch(DIRECT[name]) for name in ("source", "parent", "tree"))
            and DIRECT["artifact_count"] > 0 and DIRECT["opened_count"] == 194
            and DIRECT["opened_ledger"] == EXPECTED_OPEN_LEDGER and DIRECT["role_counts"] == EXPECTED_OPEN_COUNTS
            and DIRECT["dep_count"].keys() == DIRECT["normalized_deps"].keys() == DIRECT["direct_deps"].keys()
            == {"driver", "unity"},
            "changed_p112_exact_direct_scope", TARGET)
    digests = (*(DIRECT[role] for role in ("archive", "binary", "verfiles", "verified_summary")),
               *DIRECT["frontend"].values(), *DIRECT["build"].values(),
               *DIRECT["direct_deps"].values(), *DIRECT["normalized_deps"].values())
    require(all(HEX.fullmatch(value) for value in digests) and DIRECT["frontend"].keys() == {"lint", "translate"}
            and DIRECT["build"].keys() == {"serial_compile", "classes"},
            "unsealed_p112_native_evidence", TARGET)
    for mode, entry in DIRECT["cases"].items():
        require(entry.keys() == {"sha256", "counts"} and HEX.fullmatch(entry["sha256"])
                and all(type(count) is int and count >= 0 for count in entry["counts"].values())
                and entry["counts"].get("checks", 0) > 0 and entry["counts"].get("cycles", 0) > 0,
                "unsealed_p112_case", mode)


def verify(args, out, receipt, phase):
    phase[0] = "pins"
    validate_pins()
    p106 = load_p106()
    p105 = p106["load_p105"]()
    policies, pins, source_paths, source_sha = inventory(p106, p105)
    p103, snappy, host, stock, rs = policies
    tools, tool_paths, tool_sha = rs["configure_tools"](args)
    verilator, _, _, git, python = tools
    require(len(tool_sha) == len(tool_paths) == 17 and tool_sha.keys() == tool_paths.keys()
            and rs["configure_tools"].__globals__["fingerprints"] is rs["fingerprints"]
            and rs["fingerprints"](tool_paths) == tool_sha, "frozen_tool_fingerprint_changed", TARGET)

    receipt.update(
        source_sha256=source_sha, source_ledger_sha256=SOURCE_LEDGER_SHA256,
        ancestor_ledger_sha256=ANCESTOR_LEDGER_SHA256, tool_sha256=tool_sha,
        ancestor_policy_sha256=({P106_POLICY.as_posix(): P106_POLICY_SHA256,
                                 p106["P105_POLICY"].as_posix(): p106["P105_POLICY_SHA256"]}
                                | p103["POLICY_PIN"] | snappy["HOST_POLICY_PIN"] | host["ANCESTORS"]),
        frozen_stock_dependency_sha256=stock["FROZEN_SHA256"],
        frozen_stock_candidate_hdl_sha256=stock["RTL_SHA256"],
        frozen_rs_dependency_sha256=rs["SOURCE_LEDGER_SHA256"],
        stock_config_flags=list(stock["CONFIG_FLAGS"]), assertion_flags=["-DASSERTIONS", "--assert"],
        verilator_version=rs["VERILATOR_VERSION"], configured_header_sha256=stock["CONFIGURED_HEADER_SHA256"],
        inherited_warning_baseline={"count": 11, "records": stock["STOCK_RECORDS"],
                                    "steps": ["lint", "translate"], "nonfatal_transport": True,
                                    "full_normalized_block_sha256": p103["WARNING_BLOCK_ORDER"]},
        storage={"free_floor_bytes": rs["FLOOR"], "required_initial_free_bytes": rs["START"],
                 "sampled_abort_bytes": rs["ABORT"], "artifact_cap_bytes": rs["CAP"],
                 "sample_interval_seconds": rs["POLL_SECONDS"]},
    )
    require(len(stock["STOCK_RECORDS"]) == 11, "changed_inherited_stock_warning_scope", TOP)
    anchor, plan = step_order(p106, p105, p103)
    probe = make_probe(p105, out, rs, receipt, phase, anchor, plan)
    head = p103["clean_head"](probe, git, "before")
    receipt["checkout_head"] = head
    found = probe.step("git-tracked", (git, "--no-optional-locks", "-C", ROOT, "ls-files", "--error-unmatch",
                                       "--", *sorted(source_paths)), timeout=15).splitlines()
    require(len(found) == len(set(found)) == len(source_paths) and set(found) == set(source_paths),
            "untracked_input_role", TOP)
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) == rs["VERILATOR_VERSION"] + "\n",
            "wrong_version", TOP)

    project = host["Project"](probe, python)
    hdl, includes, cpp, core, generated_open = prepare(p106, p105, project, pins, policies)
    emitted = project.generated_ledger()
    require(len(project.generated) == 41 and len(emitted) == 61, "wrong_generated_roles", TARGET)
    receipt["generated_source_sha256"] = emitted
    receipt["generated_fixture_sha256"] = {role: emitted[role] for role in
                                           ("p112-board/" + SV_NAME, "p112-cpp/" + CPP_NAME)}
    opened_generated = {p: (p.relative_to(out).as_posix(), emitted[p.relative_to(out).as_posix()])
                        for p in generated_open}

    def role(p):
        return p.relative_to(ROOT if p.is_relative_to(ROOT) else out).as_posix()

    lint, translate = p105["native_commands"](rs, stock, hdl, includes, cpp, TOP, False)
    receipt["verilator_command_binding"] = {
        "hdl_top": TOP, "ordered_hdl": [role(p) for p in hdl], "ordered_includes": [role(p) for p in includes],
        "cpp": role(cpp), "cpp_sha256": p105["digest"](cpp), "cpp_standard": "c++17",
    }
    check, rejected = stock_warnings(p106, p105, p103, stock, core)
    receipt["rejected_warning_controls"] = {}
    for label, argv, timeout in zip(("lint", "translate"), (lint, translate), STOCK_TIMEOUT[:2]):
        raw = probe.step(label, (verilator, *argv), timeout=timeout, stock_policy=check)
        receipt["rejected_warning_controls"][label] = rejected(raw)
    binary, watched, measured = compile_native(p106, p105, probe, receipt, tools, tool_paths, rs, cpp,
                                                role(cpp), translate, pins, opened_generated)
    digest, stable = p105["digest"], p105["stable_paths"]
    for mode in MODE_ORDER:
        label = mode_step(mode)
        argv = () if mode == "mounted" else ("--" + mode.replace("_", "-"),)
        require(digest(binary) == measured["binary"], "changed_model_before_mode", mode)
        raw = probe.step(label, (binary, *argv), timeout=STOCK_TIMEOUT[3])
        counts = results(mode, raw)
        negatives = result_controls(p105, mode, raw, counts)
        require(digest(binary) == measured["binary"], "changed_model_after_mode", mode)
        info = probe.steps[label]
        receipt["modes"][mode] = {
            "argv": list(argv), "counts": counts, "steps": {"simulate": info},
            "binary_sha256": measured["binary"], "stdout_sha256": info["log_sha256"],
            "rejected_result_controls": negatives,
        }

    require(tuple(receipt["modes"]) == MODE_ORDER and p103["clean_head"](probe, git, "after") == head,
            "checkout_or_mode_order_changed", TARGET)
    phase[0] = "postflight"
    project.postflight()
    probe.sample()
    require(tuple(probe.steps) == plan and probe.call_index == len(plan)
            and stable(source_paths) == source_sha and rs["fingerprints"](tool_paths) == tool_sha
            and stable(watched) == measured
            and all(digest(out / info["log"]) == info["log_sha256"] for info in probe.steps.values()),
            "changed_bound_source_tool_or_native_model", TARGET)
    receipt.update(assertions_enabled=True, binary_sha256=measured["binary"],
                   counts={mode: receipt["modes"][mode]["counts"] for mode in MODE_ORDER},
                   rejected_result_controls={mode: receipt["modes"][mode]["rejected_result_controls"]
                                             for mode in MODE_ORDER})


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--out-dir", type=Path, required=True)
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
        "schema_version": 1, "target": "wave16-dxa-audited-stock-upload", "steps": {}, "modes": {},
        "scope": "One optional modeled RS1 host upload and two existing stock roles; c0 paid original "
                 "upload, c7 exact readback audit receipt and c6 source/snapshot path retain distinct "
                 "ownership and results. No default routing, coherence, later snapshot observation, "
                 "physical or hardware performance claim. Prior P106/P111 unit gates are not executed by this target.",
        "mode_order": list(MODE_ORDER), "bound_direct": DIRECT,
    }
    phase = ["preflight"]
    try:
        verify(args, out, receipt, phase)
    except (GateError, RuntimeError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure={"phase": phase[0], "code": getattr(error, "code", "tool_or_io_error")})
        print(f"{phase[0]}: {error}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    with (out / "summary.json").open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(receipt, indent=2) + "\n")
    print(f"Modeled audited stock upload {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
