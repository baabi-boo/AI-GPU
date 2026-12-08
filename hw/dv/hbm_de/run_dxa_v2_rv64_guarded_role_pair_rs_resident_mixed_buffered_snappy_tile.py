#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reproduce the opt-in mixed host and protected resident stock integration."""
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
TARGET = "dxa_v2_rv64_guarded_role_pair_rs_resident_mixed_buffered_snappy_tile"
TOP = "tb_" + TARGET + "_top"
SV_NAME, CPP_NAME = TOP + ".sv", TOP + ".cpp"
RUNNER = DV / ("run_" + TARGET + ".py")
P106_POLICY = DV / "run_dxa_v2_rv64_guarded_role_pair_rs_resident_buffered_snappy_tile.py"
P106_POLICY_SHA256 = "1e105a61f8c23aac06982e4f609a69461939c70169fbb1f69041cdcad97a006a"
ANCESTOR_LEDGER_SHA256 = "843ccaa6190c9c175d8892790786a69951a7c5d2801c49e51b5cec5e78724e18"
SOURCE_LEDGER_SHA256 = "62c28adcc425bdcd2daf9c418d8811cc1ba8678bd8f7ea69e39541a08799c5ae"
DISPATCH = Path("hw/rtl/hbm3e/VX_hbm3e_axi_mixed_profile_dispatch.sv")
PRODUCT_GENERATOR = Path("hw/scripts") / ("derive_" + TARGET + ".py")
BOARD_GENERATOR = DV / "derive_p109_passive_board.py"
CPP_GENERATOR = DV / "derive_p109_mixed_stock_cpp.py"
PRODUCT = "VX_" + TARGET + ".sv"
PRODUCT_SHA256 = "db9264d765413e8c75d0e1ce5c1fe8c3042bae96f47a43da8009632ee4e235d3"
PRODUCT_MANIFEST = "p109-product-manifest.json"
PRODUCT_MANIFEST_SHA256 = "da9c3a334e12a0b247390b8ea6176e7d42b81f99e269f28202af98eddba8afbb"
FIXTURE_PINS = {
    "sv": (SV_NAME, "e93857e102034ef8cd5084cea19f86390849e4d290b9cf8024e7194f971d4ca6",
           "61b615bbffe4ba97b4e3e5270afbe8f12c35acd72300b2b9d3077475c9734e46"),
    "cpp": (CPP_NAME, "7be1f8d9e4329ef1d0df5af20e6b6ffdc658e25062d369038b703a3a0442ad23",
            "6ccc0afe209e1c80ae78260fd6ee2e1f7d94c76ad59e2aaaa9cbe8199198bec6"),
}
NEW_PINS = {
    "hw/rtl/hbm3e/VX_hbm3e_axi_mixed_profile_dispatch.sv": "f8c941580c778e384f5d10c88b11622275be0eeac2de2c672da2dc7a1c903ca9",
    "hw/scripts/derive_dxa_v2_rv64_guarded_role_pair_rs_resident_mixed_buffered_snappy_tile.py": "42c56f7e018445ab4abddb8838d05c254652356c6a7ea2b4c4f5345e300277de",
    "hw/dv/hbm_de/derive_p109_passive_board.py": "3964548370e0575f19b2b18b736f26998fb63276d716fe86935ff5c74f024b6b",
    "hw/dv/hbm_de/derive_p109_mixed_stock_cpp.py": "945f203382a122bd17c2e43ed746163f670134b7d772f19524d95cf986baf5e1"
}

# Historical proof fingerprints, not inputs to a configured run. This gate
# regenerates a fresh model and checks exact normalized opens and output.
DIRECT = {
    "source": "7c140d43e192e507b2dee742fbeea2aac87a2b42",
    "tree": "77655404b749d12c4f2250eca5209d9a85e7546a",
    "parent": "fc170af2735c6b2b73a1a3388b0fa8c6f88a70b3",
    "archive": "a942e1df728d5ebe57de1ac3e9aad5bc133c5b5b05f9382ba1665972b64c184b",
    "artifact_count": 108,
    "binary": "5b9366162d1d02ec583cd77d067e8e68de0cd110417b686800df19b42a50ccfd",
    "verfiles": "0da90b133e4bd4a8a84c76ac09833efcb0b0e9a8eb02ccab28ff77c2be0d4fb4",
    "opened_count": 195,
    "opened_ledger": "6f801d0c8f7d066ccb224b56f37fbc20bbb0f08ceac6d0d920b5bf0783bd6c6e",
    "role_counts": {
        "tool": 3,
        "generated": 10,
        "git": 182
    },
    "frontend": {
        "lint": "055c8b396616dc0651a5e3a8db2ff3dc2bfa9d18176e8597b7f1bbf3d07eb703",
        "translate": "ee801104024e2986edd1e9fd2eebc4c01b6a64feefc8d44be8ab6195d4768429"
    },
    "build": {
        "serial_compile": "b1db17a33c8180861684b40d40ba13614693b2458571ddaba057e4cbf89e81da",
        "classes": "f53d8c04954002de03f059a8d03c5a8eb750e93eaccc1449ccfad15adea100cd"
    },
    "direct_deps": {
        "driver": "aa95fe59d9d94323008bead8dcfbd2d6adf67ffbcf38dae69ae2429865605ab5",
        "unity": "181d021891fe08d1ada099060f2dd68942a4856d2e1b734cac59bb192746b1b6"
    },
    "normalized_deps": {
        "driver": "bfe6aefa4fb1126cefa380788201af293f08338e0b1cd99e2e7ea3f358fd9444",
        "unity": "bf178cbdb675a07b8225c88cd28332cf46675f4d629d8ae23b7c4cb05bf3fef1"
    },
    "dep_count": {
        "driver": 7,
        "unity": 99
    }
}
MODE_ORDER = ("mounted", "upper_b_read_media_error", "corrected_first_b_read", "wrong_first")
MODE_ARGS = {mode: () if mode == "mounted" else ("--" + mode.replace("_", "-"),) for mode in MODE_ORDER}
MODE_LOG = {mode: "simulate-" + mode.replace("_", "-") for mode in MODE_ORDER}
MODE_PREFIX = {mode: "PASS " + TARGET + "_" + mode for mode in MODE_ORDER}
NATIVE_STDOUT_SHA256 = {
    "mounted": "03dd6d2847a099525e9009388ff66277a114817848dc4986e3172efcb18677dc",
    "upper_b_read_media_error": "c18da3b4b3ffaa3fb75478fc6593b698a3a3049d3b0c9547fcd47f9a3f559361",
    "corrected_first_b_read": "7bc1a1145154866b53b1e46965e54e39c1aa1f6cb7a35174a8cbc363335f05de",
    "wrong_first": "947a78664f2760cdb1687492395a9ad4f312f8c81cf1eb721a8e467366f24a88"
}
RESULTS = {
    "mounted": {
        "checks": 140573, "cycles": 2994, "mounts": 1, "aw_a": 1,
        "aw_b": 1, "actual_b_a": 1, "actual_b_b": 1, "same_id_aw_hold": 11,
        "c0_final_a": 2, "c0_final_b": 2, "loan_b": 1, "loan_a": 1,
        "reserve_b": 1, "reserve_a": 1, "clear_b": 1, "clear_a": 1,
        "bind_b": 1, "bind_a": 1, "prebind_hold": 11, "old_dcr": 1,
        "source_a_samples": 1255, "payload_b": 10, "payload_a": 10, "decoded_b": 72,
        "decoded_a": 72, "paid_b0": 72, "paid_b2": 72, "paid_a0": 72,
        "paid_a2": 72, "bank_commits": 36, "stock_waits": 4, "stock_txbar": 4,
        "stock_wakes": 4, "stock_loads": 4, "owner_drains": 4, "group_retires": 2,
        "release_b": 1, "release_a": 1, "phy_reads": 9, "phy_writes": 8,
        "phy_errors": 0, "native_returns": 17, "guard_admits": 17, "cold_early_w": 0,
        "scalar_aw": 1, "scalar_w": 1, "scalar_deny": 1, "scalar_deny_terminal": 1,
        "scalar_b": 1, "scalar_b_hold": 8, "audit_ar": 1, "audit_phy_reads": 1,
        "audit_phy_hold": 8, "audit_r": 1, "audit_r_hold": 8, "audit_while_bulk_b_held": 72,
        "hits_b": 8, "hits_a": 8, "misses_b": 2, "misses_a": 2,
        "fill_b": 2, "fill_a": 2, "c6_phy_b": 2, "c6_phy_a": 2,
        "c6_pay_b": 2, "c6_pay_a": 2, "phy_corrected": 0, "original_guard_corrected": 0,
        "source_corrected": 0, "corrected_retry_hold": 0, "ref0": 0, "ref1": 0,
        "ref2": 0, "ref3": 0,
    },
    "upper_b_read_media_error": {
        "checks": 60831, "cycles": 1335, "mounts": 1, "aw_a": 1,
        "aw_b": 1, "actual_b_a": 1, "actual_b_b": 1, "same_id_aw_hold": 11,
        "c0_final_a": 2, "c0_final_b": 2, "loan_b": 1, "loan_a": 0,
        "reserve_b": 1, "reserve_a": 0, "clear_b": 0, "clear_a": 0,
        "bind_b": 1, "bind_a": 0, "prebind_hold": 0, "old_dcr": 0,
        "source_a_samples": 916, "payload_b": 6, "payload_a": 0, "decoded_b": 37,
        "decoded_a": 0, "paid_b0": 32, "paid_b2": 32, "paid_a0": 0,
        "paid_a2": 0, "bank_commits": 8, "stock_waits": 0, "stock_txbar": 0,
        "stock_wakes": 0, "stock_loads": 0, "owner_drains": 2, "group_retires": 0,
        "release_b": 0, "release_a": 0, "phy_reads": 5, "phy_writes": 6,
        "phy_errors": 1, "native_returns": 11, "guard_admits": 11, "cold_early_w": 0,
        "scalar_aw": 1, "scalar_w": 1, "scalar_deny": 1, "scalar_deny_terminal": 1,
        "scalar_b": 1, "scalar_b_hold": 8, "audit_ar": 1, "audit_phy_reads": 1,
        "audit_phy_hold": 8, "audit_r": 1, "audit_r_hold": 8, "audit_while_bulk_b_held": 72,
        "hits_b": 4, "hits_a": 0, "misses_b": 2, "misses_a": 0,
        "fill_b": 1, "fill_a": 0, "c6_phy_b": 2, "c6_phy_a": 0,
        "c6_pay_b": 2, "c6_pay_a": 0, "phy_corrected": 0, "original_guard_corrected": 0,
        "source_corrected": 0, "corrected_retry_hold": 0, "ref0": 0, "ref1": 0,
        "ref2": 0, "ref3": 0,
    },
    "corrected_first_b_read": {
        "checks": 142348, "cycles": 3029, "mounts": 1, "aw_a": 1,
        "aw_b": 1, "actual_b_a": 1, "actual_b_b": 1, "same_id_aw_hold": 11,
        "c0_final_a": 2, "c0_final_b": 2, "loan_b": 1, "loan_a": 1,
        "reserve_b": 1, "reserve_a": 1, "clear_b": 1, "clear_a": 1,
        "bind_b": 1, "bind_a": 1, "prebind_hold": 11, "old_dcr": 1,
        "source_a_samples": 1325, "payload_b": 10, "payload_a": 10, "decoded_b": 72,
        "decoded_a": 72, "paid_b0": 72, "paid_b2": 72, "paid_a0": 72,
        "paid_a2": 72, "bank_commits": 36, "stock_waits": 4, "stock_txbar": 4,
        "stock_wakes": 4, "stock_loads": 4, "owner_drains": 4, "group_retires": 2,
        "release_b": 1, "release_a": 1, "phy_reads": 10, "phy_writes": 8,
        "phy_errors": 0, "native_returns": 18, "guard_admits": 18, "cold_early_w": 0,
        "scalar_aw": 1, "scalar_w": 1, "scalar_deny": 1, "scalar_deny_terminal": 1,
        "scalar_b": 1, "scalar_b_hold": 8, "audit_ar": 1, "audit_phy_reads": 1,
        "audit_phy_hold": 8, "audit_r": 1, "audit_r_hold": 8, "audit_while_bulk_b_held": 72,
        "hits_b": 7, "hits_a": 8, "misses_b": 3, "misses_a": 2,
        "fill_b": 2, "fill_a": 2, "c6_phy_b": 3, "c6_phy_a": 2,
        "c6_pay_b": 3, "c6_pay_a": 2, "phy_corrected": 1, "original_guard_corrected": 1,
        "source_corrected": 1, "corrected_retry_hold": 8, "ref0": 0, "ref1": 0,
        "ref2": 0, "ref3": 0,
    },
    "wrong_first": {
        "checks": 2695, "cycles": 64, "mounts": 1, "aw_a": 0,
        "aw_b": 0, "actual_b_a": 0, "actual_b_b": 0, "same_id_aw_hold": 0,
        "c0_final_a": 0, "c0_final_b": 0, "loan_b": 0, "loan_a": 0,
        "reserve_b": 0, "reserve_a": 0, "clear_b": 0, "clear_a": 0,
        "bind_b": 0, "bind_a": 0, "prebind_hold": 0, "old_dcr": 0,
        "source_a_samples": 0, "payload_b": 0, "payload_a": 0, "decoded_b": 0,
        "decoded_a": 0, "paid_b0": 0, "paid_b2": 0, "paid_a0": 0,
        "paid_a2": 0, "bank_commits": 0, "stock_waits": 0, "stock_txbar": 0,
        "stock_wakes": 0, "stock_loads": 0, "owner_drains": 0, "group_retires": 0,
        "release_b": 0, "release_a": 0, "phy_reads": 0, "phy_writes": 0,
        "phy_errors": 0, "native_returns": 0, "guard_admits": 0, "cold_early_w": 4,
        "scalar_aw": 0, "scalar_w": 0, "scalar_deny": 0, "scalar_deny_terminal": 0,
        "scalar_b": 0, "scalar_b_hold": 0, "audit_ar": 0, "audit_phy_reads": 0,
        "audit_phy_hold": 0, "audit_r": 0, "audit_r_hold": 0, "audit_while_bulk_b_held": 0,
        "hits_b": 0, "hits_a": 0, "misses_b": 0, "misses_a": 0,
        "fill_b": 0, "fill_a": 0, "c6_phy_b": 0, "c6_phy_a": 0,
        "c6_pay_b": 0, "c6_pay_a": 0, "phy_corrected": 0, "original_guard_corrected": 0,
        "source_corrected": 0, "corrected_retry_hold": 0, "ref0": 1, "ref1": 1,
        "ref2": 1, "ref3": 1,
    },
}

PROJECT_STEPS = ("derive-p109-product-top", "derive-p109-product-manifest", "derive-p109-sv", "derive-p109-cpp")
STOCK_TIMEOUT = (90, 110, 280, 75)
TOOL_PATH = re.compile(r"/[A-Za-z0-9_./-]+")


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
    # Load only the byte-pinned recipe. Neither P106's runner entry point nor
    # either historical leaf test is part of the mounted proof here.
    path = ROOT / P106_POLICY
    require(path.is_file() and path.resolve(strict=True) == path, "noncanonical_ancestor_policy", path.name)
    raw = path.read_bytes()
    require(sha(raw) == P106_POLICY_SHA256, "ancestor_policy_drift", path.name)
    scope = {"__file__": str(path), "__name__": "_frozen_p106_recipe"}
    exec(compile(raw, str(path), "exec", dont_inherit=True), scope)
    require(scope["ROOT"] == ROOT, "ancestor_checkout_drift", path.name)
    return scope


def inventory(p106, p105):
    policies, old, paths, prior = p106["inventory"](p105)
    role = P106_POLICY.as_posix()
    require(len(old) == 246 and len(paths) == len(prior) == 247 and set(prior) - set(old) == {role}
            and prior[role] == P106_POLICY_SHA256 and p105["ledger"](prior) == ANCESTOR_LEDGER_SHA256,
            "ancestor_stock_source_scope_drift", TOP)
    require(prior.keys().isdisjoint(NEW_PINS)
            and set(NEW_PINS) == {p.as_posix() for p in (DISPATCH, PRODUCT_GENERATOR, BOARD_GENERATOR, CPP_GENERATOR)},
            "changed_mixed_source_scope", TOP)
    pins = prior | NEW_PINS
    require(len(pins) == 251 and RUNNER.as_posix() not in pins and p105["ledger"](pins) == SOURCE_LEDGER_SHA256,
            "source_ledger_drift", TOP)
    paths = {path: p105["canonical"](ROOT / path) for path in (*pins, RUNNER.as_posix())}
    sources = p105["stable_paths"](paths)
    require(len(sources) == 252 and {key: sources[key] for key in pins} == pins, "changed_pinned_source", TOP)
    return policies, pins, paths, sources


def step_order(p106, p105, p103):
    anchor, old = p106["step_order"](p105, p103)
    require(len(old) == len(set(old)) == 74 and old[:5] == anchor[:5]
            and old[5:9] == p106["BUFFER_STEPS"]
            and old[-14:-10] == p106["PROJECT_STEPS"]
            and old[-10:-7] == ("lint", "translate", "compile")
            and old[-7:-3] == tuple(MODE_LOG[m] for m in MODE_ORDER)
            and old[-3:] == ("git-root-after", "git-head-after", "git-status-after"),
            "ancestor_step_order_drift", TOP)
    plan = (*old[:5], *old[9:-10], *PROJECT_STEPS, *old[-10:])
    require(len(plan) == len(set(plan)) == 74, "duplicate_or_missing_mixed_step", TOP)
    return anchor, plan


def make_probe(p105, out, rs, receipt, phase, anchor, plan):
    class Probe(p105["Probe"]):
        def __init__(self):
            super().__init__(out, rs, receipt, phase, anchor)
            self.plan = plan

        def sample(self, reserve=False):
            require(not any((self.out / key).exists() for key in ("selector", "buffer")),
                    "ancestor_test_outside_mounted_scope", TOP)
            super().sample(reserve)

    return Probe()


def fixture_file(project, label, generator, original, role, kind, manifest):
    filename, stamp, log = FIXTURE_PINS[kind]
    directory = project.out / role
    directory.mkdir()
    raw = project.probe.step(label, (project.python, "-B", ROOT / generator, original, directory / filename),
                             exact_stdout=log)
    require(json.loads(raw) == manifest, "mixed_fixture_inverse_drift", label)
    return project.remember(directory, {filename: stamp})[filename]


def prepare(p106, p105, project, pins, policies):
    earlier, includes, earlier_cpp, core, prior_opens = p106["prepare"](p105, project, pins, policies)
    require(len(earlier) == len(set(earlier)) == 53 and len(prior_opens) == 9
            and earlier[-2].name == p106["PRODUCT"] and earlier[-1].name == p106["SV_NAME"]
            and prior_opens[-2:] == earlier[-2:] and earlier_cpp.name == p106["CPP_NAME"]
            and p105["digest"](earlier[-2]) == p106["PRODUCT_SHA256"],
            "changed_exact_buffered_stock_or_ancestor_fixture", TOP)
    dispatcher = ROOT / DISPATCH
    dispatch_sha = pins[DISPATCH.as_posix()]
    argv = (project.python, "-B", ROOT / PRODUCT_GENERATOR, "--stock", earlier[-2],
            "--dispatcher", dispatcher, "--emit")
    raw = project.probe.step(PROJECT_STEPS[0], (*argv, "top"), exact_stdout=PRODUCT_SHA256)
    info = project.probe.step(PROJECT_STEPS[1], (*argv, "manifest"), exact_stdout=PRODUCT_MANIFEST_SHA256)
    require(json.loads(info) == {
        "checked_ports_including_perf": 303, "dispatcher_sha256": dispatch_sha,
        "explicit_original_named_pins": 302, "header_inverse": True, "original_parameters": 18,
        "output_sha256": PRODUCT_SHA256, "port_fields_per_profile": 31,
        "stock_sha256": p106["PRODUCT_SHA256"],
    }, "mixed_product_inverse_drift", TOP)
    rtl = p105["write_product"](project, "p109-prod", {
        PRODUCT: (raw, PRODUCT_SHA256), PRODUCT_MANIFEST: (info, PRODUCT_MANIFEST_SHA256),
    })[PRODUCT]
    board = fixture_file(project, PROJECT_STEPS[2], BOARD_GENERATOR, earlier[-1], "p109-board", "sv", {
        "board": FIXTURE_PINS["sv"][1], "old": p106["FIXTURE_PINS"]["sv"][1],
        "inverse": True, "profile_observers": 15,
    })
    cpp = fixture_file(project, PROJECT_STEPS[3], CPP_GENERATOR, earlier_cpp, "p109-cpp", "cpp", {
        "driver": FIXTURE_PINS["cpp"][1], "old": p106["FIXTURE_PINS"]["cpp"][1],
        "inverse": True, "replacement_sites": 41,
    })
    # The previous product remains live. Its old passive top and old driver
    # are regenerated as projection sources only, and neither is compiled.
    hdl = (*earlier[:-1], dispatcher, rtl, board)
    generated_open = (*prior_opens[:-1], rtl, board)
    require(len(hdl) == len(set(hdl)) == 55 and len(includes) == 11
            and len(generated_open) == len(set(generated_open)) == 10
            and earlier[-1] not in hdl and earlier_cpp not in hdl
            and all(TOOL_PATH.fullmatch(str(p)) for p in (*hdl, *includes, cpp)),
            "unexpected_mixed_frontend_scope", TOP)
    return hdl, includes, cpp, core, generated_open


def stock_warnings(p106, p105, p103, stock, core):
    accept, reject = p106["stock_warnings"](p105, p103, stock, core)
    current = f"In instance '{TOP}.u_dut.u_split."
    predecessor = f"In instance '{p106['TOP']}.u_dut."

    def normalize(raw):
        return raw.replace(current, predecessor)

    def check(raw):
        require(raw.count(current) == 5 and predecessor not in raw,
                "wrong_mixed_stock_warning_hierarchy", TOP)
        return accept(normalize(raw))

    def controls(raw):
        return [*reject(normalize(raw)),
                *p105["parse_controls"](check, {
                    "mixed_outer_wrapper_omitted": normalize(raw),
                    "different_inner_stock_instance": raw.replace(current, f"In instance '{TOP}.u_dut.other.", 1),
                })]

    return check, controls


def opened_inputs(p105, raw, translate, pins, generated, tool_paths, rs):
    lines = raw.splitlines()
    command = " ".join(map(str, translate))
    require([line for line in lines if re.match(r"^C\b", line)] == [f'C "{command}"'],
            "unbound_translation", "actual compiler flags, model, fixture or ordered HDL differ")
    tool_roles = {tool_paths["verilator/" + k].resolve(strict=True): ("verilator/" + k, stamp)
                  for k, stamp in rs["VERILATOR_OPENED"].items()}
    require(len(generated) == 10 and not generated.keys() & tool_roles.keys(), "generated_open_alias", TOP)
    paths, stamps, counts = {}, {}, {}
    for line in lines:
        if not re.match(r"^S\b", line):
            continue
        fields = shlex.split(line)
        require(len(fields) == 9 and fields[0] == "S"
                and all(re.fullmatch(r"[0-9]+", item) for item in fields[1:7]),
                "invalid_model_source_record", "malformed actual Verilator S record")
        path = Path(fields[-1])
        require(str(path) == fields[-1], "noncanonical_model_source", path.name)
        if path.is_relative_to(ROOT):
            rel = path.relative_to(ROOT).as_posix()
            require(rel in pins and path.suffix in (".sv", ".vh"), "unexpected_repository_open", path.name)
            role, expected, kind = "repository/" + rel, pins[rel], "git"
        elif path in generated:
            role, expected = generated[path]
            kind = "generated"
        else:
            require(path in tool_roles, "unexpected_tool_open", path.name)
            role, expected = tool_roles[path]
            kind = "tool"
        require(role not in paths and p105["canonical"](path).stat().st_size == int(fields[1])
                and p105["digest"](path) == expected, "duplicate_or_changed_model_open", role)
        paths[role] = path
        stamps[role] = expected
        counts[kind] = counts.get(kind, 0) + 1
    require(len(paths) == DIRECT["opened_count"] and counts == DIRECT["role_counts"]
            and p105["ledger"](stamps) == DIRECT["opened_ledger"], "opened_source_ledger_drift", TOP)
    return paths, stamps


def manifest_controls(p105, bind, raw, old_product):
    command = next(line for line in raw.splitlines(keepends=True) if line.startswith("C "))
    row = next(line for line in raw.splitlines(keepends=True) if line.startswith("S "))
    fields = shlex.split(row)
    bad_size = re.sub(r"^S( +)[0-9]+", lambda m: "S" + m[1] + str(int(fields[1]) + 1), row, count=1)
    overrides = {
        "wrong_model": command.replace("--top-module " + TOP, "--top-module foreign_top", 1),
        "wrong_fixture": command.replace(CPP_NAME, "foreign_driver.cpp", 1),
        "wrong_cpp_standard": command.replace("-std=c++17", "-std=c++20", 1),
        "missing_assert": command.replace(" --assert", "", 1),
        "missing_assert_define": command.replace(" -DASSERTIONS", "", 1),
        "different_include_scope": command.replace(" -Wall ", " -Wall -I/foreign ", 1),
        "generic_warning_waiver": command.replace("-Wno-fatal", "-Wno-WIDTH", 1),
        "wrong_dispatcher": command.replace(DISPATCH.name, "foreign_dispatch.sv", 1),
        "wrong_buffered_ancestor": command.replace(old_product, "foreign_ancestor.sv", 1),
        "wrong_product": command.replace(PRODUCT, "foreign_mixed_product.sv", 1),
        "wrong_board": command.replace(SV_NAME, "foreign_passive_board.sv", 1),
        "wrong_compile_order": command.replace(DISPATCH.name, "swap.sv", 1).replace(
            old_product, DISPATCH.name, 1).replace("swap.sv", old_product, 1),
    }
    return p105["parse_controls"](bind, {
        **{key: raw.replace(command, bad, 1) for key, bad in overrides.items()},
        "extra_command": raw + command, "duplicate_source": raw + row,
        "missing_source": raw.replace(row, "", 1), "incorrect_source_size": raw.replace(row, bad_size, 1),
        "foreign_source": raw.replace(row, row[:row.rindex(' "') + 2] + '/foreign.sv"\n', 1),
    })


def compile_model(p105, probe, receipt, tools, tool_paths, rs, cpp, cpp_role, translate, pins, generated, old_product):
    probe.phase[0] = "mixed-frontend-inputs"
    canonical, digest, stable = p105["canonical"], p105["digest"], p105["stable_paths"]
    obj, prefix = probe.out / "obj", "V" + TOP
    model = {key: canonical(obj / name) for key, name in (
        ("classes", prefix + "_classes.mk"), ("makefile", prefix + ".mk"), ("manifest", prefix + "__verFiles.dat"),
    )}
    require(re.findall(rb"(?m)^VM_PARALLEL_BUILDS = (.+)$", model["classes"].read_bytes()) == [b"0"],
            "parallel_unity_generation", TOP)
    model_sha = stable(model)
    raw = model["manifest"].read_bytes().decode("utf-8", "strict")
    bind = lambda text: opened_inputs(p105, text, translate, pins, generated, tool_paths, rs)
    opens, stamps = bind(raw)
    receipt.update(verilator_input_sha256=stamps, opened_input_ledger_sha256=DIRECT["opened_ledger"],
                   verfiles_sha256=model_sha["manifest"], class_manifest_sha256=model_sha["classes"],
                   model_makefile_sha256=model_sha["makefile"],
                   rejected_manifest_controls=manifest_controls(p105, bind, raw, old_product))

    probe.sample(reserve=True)
    _, make, cxx, _, _ = tools
    cxxarg = shlex.quote(str(cxx))
    probe.step("compile", (make, "-j1", "-f", prefix + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                           "CXX=" + cxxarg, "LINK=" + cxxarg), cwd=obj, timeout=STOCK_TIMEOUT[2])
    require(not any(path.suffix in (".pch", ".gch") for path in probe.out.rglob("*"))
            and stable(model) == model_sha, "compiler_changed_frontend_or_used_pch", TOP)

    probe.phase[0] = "mixed-compiler-inputs"
    dep = {"driver": canonical(obj / (cpp.stem + ".d")), "unity": canonical(obj / (prefix + "__ALL.d"))}
    roles, rejected, deps = {}, {}, {}
    for key, path in dep.items():
        raw = path.read_bytes().decode("utf-8", "strict")
        parse = lambda text: p105["compiler_roles"](text, key, cpp, cpp_role, TOP, obj, tool_paths, rs, DIRECT)
        roles[key], opened = parse(raw)
        deps.update({key + "/" + role: file for role, file in opened.items()})
        ref = prefix + (".h" if key == "driver" else "__Syms.h")
        rejected[key] = p105["parse_controls"](parse, {
            "new_model_header": raw.replace(ref, "foreign_model.h", 1),
            "foreign_runtime": raw.replace("verilated.h", "foreign_runtime.h", 1),
            "extra_dependency": raw + "foreign_dependency.h\n",
        })
    binary = canonical(obj / prefix)
    with binary.open("rb") as executable:
        require(executable.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "non_native_executable", TOP)
    receipt.update(cpp_dependency_roles=roles, cpp_dependency_manifest_sha256=digest(dep["driver"]),
                   model_dependency_manifest_sha256=digest(dep["unity"]),
                   rejected_cpp_dependency_controls=rejected["driver"],
                   rejected_model_dependency_controls=rejected["unity"])
    watched = {**model, **dep, **opens, **deps, "binary": binary}
    return binary, watched, stable(watched)


def expected_stdout(mode):
    return MODE_PREFIX[mode] + "".join(f" {key}={value}" for key, value in RESULTS[mode].items()) + "\n"


def native_results(mode, raw):
    expect = RESULTS[mode]
    pattern = re.escape(MODE_PREFIX[mode]) + "".join(f" {key}=(0|[1-9][0-9]*)" for key in expect) + r"\n"
    found = re.fullmatch(pattern, raw)
    require(found is not None, "invalid_exact_mixed_record", mode)
    row = dict(zip(expect, map(int, found.groups())))
    require(row == expect and sha(raw.encode("ascii")) == NATIVE_STDOUT_SHA256[mode]
            and row["mounts"] == 1 and row["checks"] > 0 and 0 < row["cycles"] < 18000,
            "changed_exact_mixed_trajectory", mode)
    refs = [row[f"ref{i}"] for i in range(4)]
    if mode == "wrong_first":
        allowed = {"checks", "cycles", "mounts", "cold_early_w", *(f"ref{i}" for i in range(4))}
        require(refs == [1, 1, 1, 1] and row["cold_early_w"] == 4
                and all(value == 0 for key, value in row.items() if key not in allowed),
                "wrong_format_admitted_tested_mixed_demand", mode)
        return row

    require(refs == [0, 0, 0, 0] and row["cold_early_w"] == 0 and row["same_id_aw_hold"] >= 11
            and row["aw_a"] == row["aw_b"] == row["actual_b_a"] == row["actual_b_b"] == 1
            and row["c0_final_a"] == row["c0_final_b"] == 2
            and row["reserve_b"] == row["bind_b"] == row["loan_b"] == 1 and row["source_a_samples"] >= 8,
            "changed_original_bulk_source_payment_or_selection", mode)
    require(all(row[key] == 1 for key in (
        "scalar_aw", "scalar_w", "scalar_deny", "scalar_deny_terminal", "scalar_b",
        "audit_ar", "audit_phy_reads", "audit_r",
    )) and row["scalar_b_hold"] == row["audit_phy_hold"] == row["audit_r_hold"] == 8
         and row["audit_while_bulk_b_held"] == 72,
         "missing_owned_local_denial_or_independent_phy_read_during_held_bulk_b", mode)
    for side in ("b", "a"):
        require(row[f"payload_{side}"] == row[f"hits_{side}"] + row[f"misses_{side}"]
                and row[f"misses_{side}"] == row[f"c6_phy_{side}"] == row[f"c6_pay_{side}"],
                "logical_and_physical_c6_accounting_mixed", mode)
    # Each published descriptor beat generates one genuine metadata READ.
    require(row["guard_admits"] == row["native_returns"] == row["phy_reads"] + row["phy_writes"]
            and row["phy_reads"] == row["c6_phy_a"] + row["c6_phy_b"] + row["audit_phy_reads"]
            + row["phy_writes"] - row["c0_final_a"] - row["c0_final_b"],
            "mixed_scalar_stock_and_metadata_debt_drift", mode)
    corrected = int(mode == "corrected_first_b_read")
    require(row["phy_corrected"] == row["original_guard_corrected"] == row["source_corrected"] == corrected
            and row["corrected_retry_hold"] == 8 * corrected,
            "missing_exact_c6_correction_or_followup_read_hold", mode)
    if mode == "upper_b_read_media_error":
        require(row["payload_b"] == 6 and row["hits_b"] == 4 and row["misses_b"] == 2 and row["fill_b"] == 1
                and row["decoded_b"] == 37 and row["paid_b0"] == row["paid_b2"] == 32
                and row["bank_commits"] == 8 and row["owner_drains"] == 2
                and row["phy_reads"] == 5 and row["phy_writes"] == 6 and row["phy_errors"] == 1
                and all(not row[key] for key in (
                    "payload_a", "decoded_a", "paid_a0", "paid_a2", "fill_a", "bind_a", "reserve_a", "loan_a",
                    "clear_a", "clear_b", "release_a", "release_b", "group_retires", "stock_waits",
                    "stock_txbar", "stock_wakes", "stock_loads", "prebind_hold", "old_dcr",
                )), "failed_upper_credit_or_unselected_a_promoted", mode)
    else:
        require(row["payload_b"] == row["payload_a"] == 10 and row["fill_a"] == row["fill_b"] == 2
                and row["misses_a"] == 2 and row["misses_b"] == 2 + corrected
                and row["phy_reads"] == 9 + corrected and row["phy_writes"] == 8 and row["phy_errors"] == 0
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
        "wrong_key": raw.replace(" checks=", " foreign_checks=", 1),
        "duplicated_key": raw.replace(" checks=", " cycles=", 1),
        "noncanonical_decimal": raw.replace(" checks=", " checks=0", 1),
        "signed_decimal": raw.replace(" checks=", " checks=+", 1),
        "wrong_order": MODE_PREFIX[mode] + " " + " ".join((fields[1], fields[0], *fields[2:])) + "\n",
        **{"other_mode_" + other: expected_stdout(other) for other in MODE_ORDER if mode != other},
        **{f"changed_{key}": raw.replace(f" {key}={value}", f" {key}={value+1}", 1)
           for key, value in RESULTS[mode].items()},
    })


def check_recorded_pins():
    require(all(re.fullmatch(r"[0-9a-f]{40}", DIRECT[key]) for key in ("source", "tree", "parent"))
            and set(DIRECT["frontend"]) == {"lint", "translate"}
            and set(DIRECT["build"]) == {"serial_compile", "classes"}
            and set(DIRECT["dep_count"]) == set(DIRECT["direct_deps"]) == set(DIRECT["normalized_deps"])
            == {"driver", "unity"} and DIRECT["opened_count"] == sum(DIRECT["role_counts"].values())
            and DIRECT["dep_count"] == {"driver": 7, "unity": 99} and DIRECT["artifact_count"] == 108,
            "unsealed_exact_model_manifest", TOP)
    stamps = (P106_POLICY_SHA256, ANCESTOR_LEDGER_SHA256, SOURCE_LEDGER_SHA256, PRODUCT_SHA256,
              PRODUCT_MANIFEST_SHA256, DIRECT["archive"], DIRECT["binary"], DIRECT["verfiles"],
              DIRECT["opened_ledger"], *DIRECT["frontend"].values(), *DIRECT["build"].values(),
              *DIRECT["direct_deps"].values(), *DIRECT["normalized_deps"].values(),
              *NEW_PINS.values(), *NATIVE_STDOUT_SHA256.values(),
              *(stamp for entry in FIXTURE_PINS.values() for stamp in entry[1:]))
    require(all(re.fullmatch(r"[0-9a-f]{64}", stamp) for stamp in stamps)
            and tuple(NATIVE_STDOUT_SHA256) == tuple(RESULTS) == MODE_ORDER
            and sum(value["checks"] for value in RESULTS.values()) == 346447
            and all(len(value) == 74 and tuple(value) == tuple(RESULTS["mounted"]) for value in RESULTS.values()),
            "unsealed_numeric_or_source_pin", TOP)


def verify(args, out, receipt, phase):
    phase[0] = "pins"
    check_recorded_pins()
    p106 = load_p106()
    p105 = p106["load_p105"]()
    policies, pins, source_paths, sources = inventory(p106, p105)
    p103, snappy, host, stock, rs = policies
    tools, tool_paths, tool_sha = rs["configure_tools"](args)
    verilator, _, _, git, python = tools
    require(len(tool_sha) == 17 and tool_sha.keys() == tool_paths.keys(),
            "unexpected_pinned_tool_scope", TOP)
    receipt.update(
        tool_sha256=tool_sha, source_sha256=sources, source_ledger_sha256=SOURCE_LEDGER_SHA256,
        ancestor_ledger_sha256=ANCESTOR_LEDGER_SHA256,
        ancestor_policy_sha256=({P106_POLICY.as_posix(): P106_POLICY_SHA256, p106["P105_POLICY"].as_posix():
                                 p106["P105_POLICY_SHA256"]} | p103["POLICY_PIN"] | snappy["HOST_POLICY_PIN"] | host["ANCESTORS"]),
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
    anchor, plan = step_order(p106, p105, p103)
    probe = make_probe(p105, out, rs, receipt, phase, anchor, plan)
    head = p103["clean_head"](probe, git, "before")
    receipt["checkout_head"] = head
    found = probe.step("git-tracked", (git, "--no-optional-locks", "-C", ROOT, "ls-files", "--error-unmatch",
                                      "--", *sorted(source_paths)), timeout=15).splitlines()
    require(len(found) == len(set(found)) == len(source_paths) and set(found) == set(source_paths),
            "untracked_bound_source", TOP)
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10) == rs["VERILATOR_VERSION"] + "\n",
            "changed_tool_version", TOP)

    project = host["Project"](probe, python)
    hdl, includes, cpp, core, generated_open = prepare(p106, p105, project, pins, policies)
    emitted = project.generated_ledger()
    require(len(project.generated) == 41 and len(emitted) == 61, "projection_artifact_count_drift", TOP)
    receipt["generated_source_sha256"] = emitted
    receipt["generated_fixture_sha256"] = {role: emitted[role] for role in
                                           ("p109-board/" + SV_NAME, "p109-cpp/" + CPP_NAME)}
    receipt["configured_header_sha256"] = stock["CONFIGURED_HEADER_SHA256"]
    compiled = {path: (path.relative_to(out).as_posix(), emitted[path.relative_to(out).as_posix()])
                for path in generated_open}

    def source_role(path):
        return path.relative_to(ROOT if path.is_relative_to(ROOT) else out).as_posix()

    lint, translate = p105["native_commands"](rs, stock, hdl, includes, cpp, TOP, False)
    receipt["verilator_command_binding"] = {
        "hdl_top": TOP, "ordered_hdl": [source_role(path) for path in hdl],
        "ordered_includes": [source_role(path) for path in includes], "cpp": source_role(cpp),
        "cpp_sha256": p105["digest"](cpp), "cpp_standard": "c++17",
    }
    check, rejects = stock_warnings(p106, p105, p103, stock, core)
    for label, argv, timeout in zip(("lint", "translate"), (lint, translate), STOCK_TIMEOUT[:2]):
        raw = probe.step(label, (verilator, *argv), timeout=timeout, stock_policy=check)
        receipt.setdefault("rejected_warning_controls", {})[label] = rejects(raw)
    binary, watched, model_sha = compile_model(p105, probe, receipt, tools, tool_paths, rs, cpp, source_role(cpp),
                                               translate, pins, compiled, p106["PRODUCT"])
    digest, stable = p105["digest"], p105["stable_paths"]
    for mode in MODE_ORDER:
        label, argv = MODE_LOG[mode], MODE_ARGS[mode]
        require(digest(binary) == model_sha["binary"], "shared_model_changed_before_mode", mode)
        raw = probe.step(label, (binary, *argv), timeout=STOCK_TIMEOUT[3])
        measures = native_results(mode, raw)
        rejected = result_controls(p105, mode, raw)
        require(digest(binary) == model_sha["binary"], "shared_model_changed_after_mode", mode)
        info = probe.steps[label]
        receipt["modes"][mode] = {
            "argv": list(argv), "counts": measures, "steps": {"simulate": info},
            "stdout_sha256": info["log_sha256"], "binary_sha256": model_sha["binary"],
            "rejected_result_controls": rejected,
        }
    require(tuple(receipt["modes"]) == MODE_ORDER and p103["clean_head"](probe, git, "after") == head,
            "checkout_or_mixed_modes_changed", TOP)
    phase[0] = "postflight"
    project.postflight()
    probe.sample()
    require(tuple(probe.steps) == plan and probe.call_index == len(plan) and stable(source_paths) == sources
            and stable(tool_paths) == tool_sha and stable(watched) == model_sha
            and all(digest(out / info["log"]) == info["log_sha256"] for info in probe.steps.values()),
            "changed_evidence_inputs", "model, source, tool, generated files or step logs changed")
    receipt.update(assertions_enabled=True, binary_sha256=model_sha["binary"],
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
        "scope": "One opt-in mixed host and the existing stock pair on the modeled four-lane RS1 path. "
                 "A valid narrow masked WRITE to B's protected lower beat returns a held original scalar "
                 "SLVERR locally before same-AWID bulk reuse; it emits no external scalar WRITE. After "
                 "both real B upload WRITE acknowledgments, a separate clean upper-B scalar READ "
                 "pays its original lane-selected R while older original bulk B remains held and B has "
                 "no prepared source credit. The original paid bulk B then allows B's stock job. "
                 "Healthy and corrected runs execute resident B then A with original snapshot, firmware "
                 "and release witnesses. The separate later matched c6 upper B READ error keeps the "
                 "32/0/32 committed prefix and leaves A unlaunched and unreleased. A corrected first c6 "
                 "B-lower return does not allocate and an actual retry READ pays before reuse. Cold "
                 "accepts a wrong-format declaration, blocks tested mixed demand and emits modeled REF "
                 "on every lane. No independent ancestor leaf run, active pre-B stock submit probe, "
                 "default route, generic AXI/concurrent stock, coherence or physical qualification.",
        "mode_order": list(MODE_ORDER), "modes": {}, "steps": {},
        "bound_direct_source": DIRECT["source"], "bound_direct_tree": DIRECT["tree"], "bound_direct_parent": DIRECT["parent"],
        "bound_direct_model_sha256": DIRECT["binary"], "bound_direct_verfiles_sha256": DIRECT["verfiles"],
        "bound_direct_cpp_dependency_sha256": DIRECT["direct_deps"]["driver"],
        "bound_direct_model_dependency_sha256": DIRECT["direct_deps"]["unity"],
        "bound_direct_archive_sha256": DIRECT["archive"], "bound_direct_artifact_count": DIRECT["artifact_count"],
        "bound_direct_frontend_sha256": DIRECT["frontend"], "bound_direct_build_sha256": DIRECT["build"],
        "bound_direct_stdout_sha256": NATIVE_STDOUT_SHA256,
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
    print(f"Modeled mixed host/resident stock {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
