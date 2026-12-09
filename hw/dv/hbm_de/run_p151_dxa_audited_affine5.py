#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build and score the optional audited rank-five affine mounted model."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[3]
DV = Path(__file__).resolve().parent
TARGET = "dxa_v2_rv64_guarded_role_pair_rs_audited_affine5_tile"
TOP = f"tb_{TARGET}_top"
P112 = DV / "run_dxa_v2_rv64_guarded_role_pair_rs_audited_resident_buffered_snappy_tile.py"
P112_SHA = "01b50d0bef4b45e93a37650a6b8a0c996f9a6660bc80e174986ba116ed432e5d"
LEAF = ROOT / "hw/rtl/dxa/v2/VX_dxa_v2_guarded_affine5_profile.sv"
PRODUCT_RECIPE = ROOT / "hw/scripts/derive_dxa_audited_affine5_tile.py"
BOARD_RECIPE = DV / "derive_p151_affine5_board.py"
DRIVER_RECIPE = DV / "derive_p151_affine5_cpp.py"
UNIT = DV / "tb_dxa_v2_guarded_affine5_profile.sv"
UNIT_TOP = UNIT.stem
SOURCE_RECIPES = {UNIT: 'cbbaac40c306c397606a2c2c6a3bd579b9c9e84250533e748c5586e348222bd5',
                  LEAF: "a69516c2bb52cbc9174b9b9521f84614062d9587971b3c877cb3b1ae946b4b38",
                  PRODUCT_RECIPE: "cbb2a5ce9c5da88b93ff882710f10eb3e756a8d5767f945b14f79983585f3354",
                  BOARD_RECIPE: "4fb4a9cd8aab578162f8a3901cf1a0ff826b46a71e991a120dc7eeec4d1af396",
                  DRIVER_RECIPE: "c7a9ad5e4fbcc86a3e2702062cd353a08c3268c61e34761be1019de80f5702ba"}
VIEWS = {
    "p151-prod": (f"VX_{TARGET}.sv", "795ae8f96edd449bab9142858abd233022ec48757d89109de139f7b735945ae7", 5),
    "p151-board": (f"{TOP}.sv", "a9601d3694fb8b86391844fe3e5fd3076683e92affb0157e440d6b26e693c32d", 5),
    "p151-driver": (f"tb_{TARGET}.cpp", "61e1e56976c1708d05b038b3dc9d1be690a6f323462def6b468965c7b6b75e69", 39),
}
MODES = {"mounted": (), "upper_b_read_media_error": ("--upper-b-read-media-error",),
         "affine_span_reject": ("--affine-span-reject",)}
EVIDENCE = {'opened_count': 195,
 'role_counts': {'tool': 3, 'generated': 9, 'git': 183},
 'opened_ledger': '46d337549c29c3d89aca588b99708d37994bb19ab8d96123d6b298875c62c768',
 'dep_count': {'driver': 7, 'unity': 99},
 'normalized_deps': {'driver': 'c6b2dd0c54bd3e4a5fc19d9336a19ce73d319a63eaca7ef7f03969d03f03e09a',
                     'unity': 'feaa738473a6b1c7d55b0d5820566b70883f6e374e71a748d2e512be2b0f58e7'},
 'cases': {'mounted': {'sha256': '11f0d1016b5bace932270ed2feb9fba4633c254e0cb6ff366521d07dfae08965',
                       'counts': {'checks': 247526,
                                  'cycles': 4659,
                                  'mounts': 1,
                                  'aw_a': 1,
                                  'aw_b': 1,
                                  'actual_b_a': 1,
                                  'actual_b_b': 1,
                                  'same_id_aw_hold': 11,
                                  'c0_final_a': 2,
                                  'c0_final_b': 2,
                                  'loan_b': 1,
                                  'loan_a': 1,
                                  'reserve_b': 1,
                                  'reserve_a': 1,
                                  'clear_b': 1,
                                  'clear_a': 1,
                                  'bind_b': 1,
                                  'bind_a': 1,
                                  'prebind_hold': 11,
                                  'old_dcr': 1,
                                  'source_a_samples': 1990,
                                  'payload_b': 32,
                                  'payload_a': 32,
                                  'source_bytes_b': 32,
                                  'source_bytes_a': 32,
                                  'paid_b0': 48,
                                  'paid_b2': 48,
                                  'paid_a0': 48,
                                  'paid_a2': 48,
                                  'fill_b0': 16,
                                  'fill_b2': 16,
                                  'fill_a0': 16,
                                  'fill_a2': 16,
                                  'upper_phy_pay_b': 1812,
                                  'upper_phy_pay_a': 3827,
                                  'upper_src_pay_b': 1857,
                                  'upper_src_pay_a': 3872,
                                  'upper_held_b': 8,
                                  'upper_held_a': 8,
                                  'span_reject_hold': 0,
                                  'bank_commits': 192,
                                  'stock_waits': 4,
                                  'stock_txbar': 4,
                                  'stock_wakes': 4,
                                  'stock_loads': 4,
                                  'owner_drains': 4,
                                  'group_retires': 2,
                                  'release_b': 1,
                                  'release_a': 1,
                                  'phy_reads': 12,
                                  'phy_writes': 8,
                                  'phy_errors': 0,
                                  'native_returns': 20,
                                  'guard_admits': 20,
                                  'cold_early_w': 0,
                                  'hits_b': 30,
                                  'hits_a': 30,
                                  'misses_b': 2,
                                  'misses_a': 2,
                                  'fill_b': 2,
                                  'fill_a': 2,
                                  'c6_phy_b': 2,
                                  'c6_phy_a': 2,
                                  'c6_pay_b': 2,
                                  'c6_pay_a': 2,
                                  'audit_capture_a': 2,
                                  'audit_capture_b': 2,
                                  'audit_commands_a': 1,
                                  'audit_commands_b': 1,
                                  'audit_reads_a': 2,
                                  'audit_reads_b': 2,
                                  'audit_receipts_a': 1,
                                  'audit_receipts_b': 1,
                                  'audit_prefix_a': 128,
                                  'audit_prefix_b': 128,
                                  'audit_status_a': 0,
                                  'audit_status_b': 0,
                                  'audit_pre_b_a': 11,
                                  'audit_pre_b_b': 9,
                                  'audit_report_hold_a': 8,
                                  'audit_report_hold_b': 8,
                                  'c7_phy_reads': 4,
                                  'qualified_final': 0,
                                  'parked_final': 0,
                                  'clean_wrong_backing': 0,
                                  'stock_pre_b_hold': 9,
                                  'stock_pre_audit_receipt': 138,
                                  'stock_held_audit_receipt': 8,
                                  'parked_b_submit_hold': 0,
                                  'parked_b_during_a': 0,
                                  'ref0': 0,
                                  'ref1': 0,
                                  'ref2': 0,
                                  'ref3': 0}},
           'upper_b_read_media_error': {'sha256': '9b22a9f2469024e419496b8ebd0a9a63c3640c0df800b029736865ed5f80e7cc',
                                        'counts': {'checks': 106366,
                                                   'cycles': 2055,
                                                   'mounts': 1,
                                                   'aw_a': 1,
                                                   'aw_b': 1,
                                                   'actual_b_a': 1,
                                                   'actual_b_b': 1,
                                                   'same_id_aw_hold': 11,
                                                   'c0_final_a': 2,
                                                   'c0_final_b': 2,
                                                   'loan_b': 1,
                                                   'loan_a': 0,
                                                   'reserve_b': 1,
                                                   'reserve_a': 0,
                                                   'clear_b': 0,
                                                   'clear_a': 0,
                                                   'bind_b': 1,
                                                   'bind_a': 0,
                                                   'prebind_hold': 0,
                                                   'old_dcr': 0,
                                                   'source_a_samples': 1406,
                                                   'payload_b': 29,
                                                   'payload_a': 0,
                                                   'source_bytes_b': 28,
                                                   'source_bytes_a': 0,
                                                   'paid_b0': 28,
                                                   'paid_b2': 28,
                                                   'paid_a0': 0,
                                                   'paid_a2': 0,
                                                   'fill_b0': 0,
                                                   'fill_b2': 0,
                                                   'fill_a0': 0,
                                                   'fill_a2': 0,
                                                   'upper_phy_pay_b': 1812,
                                                   'upper_phy_pay_a': 0,
                                                   'upper_src_pay_b': 1818,
                                                   'upper_src_pay_a': 0,
                                                   'upper_held_b': 8,
                                                   'upper_held_a': 0,
                                                   'span_reject_hold': 0,
                                                   'bank_commits': 56,
                                                   'stock_waits': 0,
                                                   'stock_txbar': 0,
                                                   'stock_wakes': 0,
                                                   'stock_loads': 0,
                                                   'owner_drains': 2,
                                                   'group_retires': 0,
                                                   'release_b': 0,
                                                   'release_a': 0,
                                                   'phy_reads': 8,
                                                   'phy_writes': 6,
                                                   'phy_errors': 1,
                                                   'native_returns': 14,
                                                   'guard_admits': 14,
                                                   'cold_early_w': 0,
                                                   'hits_b': 27,
                                                   'hits_a': 0,
                                                   'misses_b': 2,
                                                   'misses_a': 0,
                                                   'fill_b': 1,
                                                   'fill_a': 0,
                                                   'c6_phy_b': 2,
                                                   'c6_phy_a': 0,
                                                   'c6_pay_b': 2,
                                                   'c6_pay_a': 0,
                                                   'audit_capture_a': 2,
                                                   'audit_capture_b': 2,
                                                   'audit_commands_a': 1,
                                                   'audit_commands_b': 1,
                                                   'audit_reads_a': 2,
                                                   'audit_reads_b': 2,
                                                   'audit_receipts_a': 1,
                                                   'audit_receipts_b': 1,
                                                   'audit_prefix_a': 128,
                                                   'audit_prefix_b': 128,
                                                   'audit_status_a': 0,
                                                   'audit_status_b': 0,
                                                   'audit_pre_b_a': 11,
                                                   'audit_pre_b_b': 9,
                                                   'audit_report_hold_a': 8,
                                                   'audit_report_hold_b': 8,
                                                   'c7_phy_reads': 4,
                                                   'qualified_final': 3,
                                                   'parked_final': 2,
                                                   'clean_wrong_backing': 0,
                                                   'stock_pre_b_hold': 9,
                                                   'stock_pre_audit_receipt': 138,
                                                   'stock_held_audit_receipt': 8,
                                                   'parked_b_submit_hold': 0,
                                                   'parked_b_during_a': 0,
                                                   'ref0': 0,
                                                   'ref1': 0,
                                                   'ref2': 0,
                                                   'ref3': 0}},
           'affine_span_reject': {'sha256': 'df4cd911cc071de6ca5e7ba612a993b1f7a102b61b67fc7e751f4eab80e2abbe',
                                  'counts': {'checks': 27685,
                                             'cycles': 664,
                                             'mounts': 1,
                                             'aw_a': 1,
                                             'aw_b': 1,
                                             'actual_b_a': 1,
                                             'actual_b_b': 1,
                                             'same_id_aw_hold': 11,
                                             'c0_final_a': 2,
                                             'c0_final_b': 2,
                                             'loan_b': 0,
                                             'loan_a': 0,
                                             'reserve_b': 0,
                                             'reserve_a': 0,
                                             'clear_b': 0,
                                             'clear_a': 0,
                                             'bind_b': 0,
                                             'bind_a': 0,
                                             'prebind_hold': 0,
                                             'old_dcr': 0,
                                             'source_a_samples': 0,
                                             'payload_b': 0,
                                             'payload_a': 0,
                                             'source_bytes_b': 0,
                                             'source_bytes_a': 0,
                                             'paid_b0': 0,
                                             'paid_b2': 0,
                                             'paid_a0': 0,
                                             'paid_a2': 0,
                                             'fill_b0': 0,
                                             'fill_b2': 0,
                                             'fill_a0': 0,
                                             'fill_a2': 0,
                                             'upper_phy_pay_b': 0,
                                             'upper_phy_pay_a': 0,
                                             'upper_src_pay_b': 0,
                                             'upper_src_pay_a': 0,
                                             'upper_held_b': 0,
                                             'upper_held_a': 0,
                                             'span_reject_hold': 16,
                                             'bank_commits': 0,
                                             'stock_waits': 0,
                                             'stock_txbar': 0,
                                             'stock_wakes': 0,
                                             'stock_loads': 0,
                                             'owner_drains': 0,
                                             'group_retires': 0,
                                             'release_b': 0,
                                             'release_a': 0,
                                             'phy_reads': 4,
                                             'phy_writes': 4,
                                             'phy_errors': 0,
                                             'native_returns': 8,
                                             'guard_admits': 8,
                                             'cold_early_w': 0,
                                             'hits_b': 0,
                                             'hits_a': 0,
                                             'misses_b': 0,
                                             'misses_a': 0,
                                             'fill_b': 0,
                                             'fill_a': 0,
                                             'c6_phy_b': 0,
                                             'c6_phy_a': 0,
                                             'c6_pay_b': 0,
                                             'c6_pay_a': 0,
                                             'audit_capture_a': 2,
                                             'audit_capture_b': 2,
                                             'audit_commands_a': 1,
                                             'audit_commands_b': 1,
                                             'audit_reads_a': 2,
                                             'audit_reads_b': 2,
                                             'audit_receipts_a': 1,
                                             'audit_receipts_b': 1,
                                             'audit_prefix_a': 128,
                                             'audit_prefix_b': 128,
                                             'audit_status_a': 0,
                                             'audit_status_b': 0,
                                             'audit_pre_b_a': 11,
                                             'audit_pre_b_b': 9,
                                             'audit_report_hold_a': 8,
                                             'audit_report_hold_b': 8,
                                             'c7_phy_reads': 4,
                                             'qualified_final': 3,
                                             'parked_final': 0,
                                             'clean_wrong_backing': 0,
                                             'stock_pre_b_hold': 0,
                                             'stock_pre_audit_receipt': 0,
                                             'stock_held_audit_receipt': 0,
                                             'parked_b_submit_hold': 0,
                                             'parked_b_during_a': 0,
                                             'ref0': 0,
                                             'ref1': 0,
                                             'ref2': 0,
                                             'ref3': 0}}}}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def parse_case(raw, mode, proof):
    line, *other = raw.splitlines()
    prefix = f"PASS {TARGET}_{mode}"
    words = line.split()
    require(" ".join(words[:2]) == prefix and not other and raw.endswith("\n"),
            f"unexpected mounted transcript for {mode}")
    row = {}
    for item in words[2:]:
        key, value = item.split("=", 1)
        require(key not in row and value.isascii() and value.isdecimal(), f"invalid {mode} counter")
        row[key] = int(value)
    require(row == proof["cases"][mode]["counts"]
            and hashlib.sha256(raw.encode()).hexdigest() == proof["cases"][mode]["sha256"],
            f"{mode} did not reproduce the direct observation")
    return row


def view(project, label, recipe, original, destination):
    dirname, info = destination, VIEWS[destination]
    name, expected, _ = info
    out = project.out / dirname
    raw = project.probe.step(label, (project.python, "-B", recipe, "--source", original,
                                     "--out-dir", out))
    meta = json.loads(raw)
    if destination == "p151-prod":
        observed = (meta["artifact"], meta["projected_sha256"], meta["edit_count"])
    else:
        observed = (meta["file"], meta["sha256"], meta["edits"])
    require(observed == info and meta["inverse_verified"] is True
            and meta["source_sha256"] == digest(original), f"unexpected generated {dirname} manifest")
    return project.remember(out, {name: expected})[name]


def verify(args, out, receipt, phase):
    canonical_self = Path(__file__).resolve()
    files = {P112: P112_SHA, **SOURCE_RECIPES}
    require(all(path.resolve(strict=True) == path and digest(path) == value
                for path, value in files.items()), "P151 or P112 source pin changed")
    p112 = runpy.run_path(str(P112))
    p106 = p112["load_p106"]()
    p105 = p106["load_p105"]()
    policies, pins, source_paths, source_sha = p112["inventory"](p106, p105)
    p103, _, host, stock, rs = policies
    for f in (*files, canonical_self):
        role = f.relative_to(ROOT).as_posix()
        if role not in source_paths:
            source_paths[role], source_sha[role] = f, digest(f)
    pins = pins | {LEAF.relative_to(ROOT).as_posix(): SOURCE_RECIPES[LEAF]}
    tools, tool_paths, tool_sha = rs["configure_tools"](args)
    verilator, make, cxx, git, python = tools
    receipt.update(source_sha256=source_sha, tool_sha256=tool_sha,
                   storage={"required_initial_free_bytes": rs["START"], "sampled_abort_bytes": rs["ABORT"],
                            "artifact_cap_bytes": rs["CAP"]})
    anchor, ancestor = p112["step_order"](p106, p105, p103)
    simulations = tuple("simulate-" + mode.replace("_", "-") for mode in MODES)
    unit_plan = ("unit-translate", "unit-compile", "unit-run")
    plan = (*ancestor[:5], *unit_plan, *ancestor[5:5+59], "affine-product", "affine-board", "affine-driver",
            "lint", "translate", "compile", *simulations, *ancestor[-3:])
    require(ancestor[5+59:5+62] == ("lint", "translate", "compile")
            and len(set(plan)) == len(plan), "inherited projection steps changed")
    probe = p112["make_probe"](p105, out, rs, receipt, phase, anchor, plan)
    head = p103["clean_head"](probe, git, "before")
    receipt["checkout_head"] = head
    listed = probe.step("git-tracked", (git, "--no-optional-locks", "-C", ROOT,
                        "ls-files", "--error-unmatch", "--", *sorted(source_paths)), timeout=15).splitlines()
    require(len(listed) == len(source_paths) and set(listed) == set(source_paths), "untracked input")
    require(probe.step("verilator-version", (verilator, "--version"), timeout=10)
            == rs["VERILATOR_VERSION"] + "\n", "unexpected Verilator version")

    probe.step("unit-translate", (verilator, "--cc", "--exe", "--main", "--timing", "-DASSERTIONS", "--assert",
                                    "-Wall", "--language", "1800-2012", "--Mdir", "affine-unit.obj",
                                    "--top-module", UNIT_TOP, LEAF, UNIT), timeout=30)
    probe.step("unit-compile", (make, "-j1", "-f", "V"+UNIT_TOP+".mk", "OBJCACHE=", "CXX="+str(cxx),
                                "LINK="+str(cxx), "V"+UNIT_TOP),
               cwd=out / "affine-unit.obj", timeout=55)
    unit_raw = probe.step("unit-run", (out / "affine-unit.obj" / ("V"+UNIT_TOP),), timeout=20)
    require(unit_raw.splitlines().count("PASS p151_guarded_affine5_profile vectors=29") == 1,
            "wrong isolated affine admission proof")
    receipt["unit_vectors"] = 29

    project = host["Project"](probe, python)
    before, inc, old_cpp, core, prior_open = p112["prepare"](p106, p105, project, pins, policies)
    product = view(project, "affine-product", PRODUCT_RECIPE, before[-2], "p151-prod")
    board = view(project, "affine-board", BOARD_RECIPE, before[-1], "p151-board")
    cpp = view(project, "affine-driver", DRIVER_RECIPE, old_cpp, "p151-driver")
    hdl = (*before[:-2], LEAF, product, board)
    require(len(hdl) == len(set(hdl)) == 55 and len(prior_open) == 9, "changed HDL roles")
    generated = {f: (f.relative_to(out).as_posix(), digest(f))
                 for f in (*prior_open[:-2], product, board)}
    receipt["generated_sources"] = project.generated_ledger()
    lint, translate = p105["native_commands"](rs, stock, hdl, inc, cpp, TOP, False)
    inherited, _ = p112["stock_warnings"](p106, p105, p103, stock, core)
    old = f"In instance '{p112['TOP']}.u_dut."
    new = f"In instance '{TOP}.u_dut."

    def diagnostics(raw):
        require(raw.count(new) == 5 and old not in raw, "wrong mounted warning hierarchy")
        return inherited(raw.replace(new, old))

    probe.step("lint", (verilator, *lint), timeout=90, stock_policy=diagnostics)
    probe.step("translate", (verilator, *translate), timeout=100, stock_policy=diagnostics)
    obj, stem = out / "obj", "V" + TOP
    manifests = {name: p105["canonical"](obj / (stem + suffix)) for name, suffix in
                 (("classes", "_classes.mk"), ("makefile", ".mk"), ("verfiles", "__verFiles.dat"))}
    before_model = p105["stable_paths"](manifests)
    require([line for line in manifests["classes"].read_text().splitlines()
             if line.startswith("VM_PARALLEL_BUILDS")] == ["VM_PARALLEL_BUILDS = 0"], "parallel or PCH build")
    raw = manifests["verfiles"].read_text()
    opened, stamps = p106["opened_inputs"](p105, raw, translate, pins, generated, tool_paths,
                                          rs, EVIDENCE, False)
    receipt["opened_input_sha256"] = stamps
    probe.sample(reserve=True)
    probe.step("compile", (make, "-j1", "-f", stem + ".mk", "OBJCACHE=", "VM_PARALLEL_BUILDS=0",
                           "CXX=" + str(cxx), "LINK=" + str(cxx)), cwd=obj, timeout=280)
    require(not any(f.suffix in (".pch", ".gch") for f in obj.rglob("*"))
            and p105["stable_paths"](manifests) == before_model, "native model manifest changed")
    deps = {"driver": obj / (cpp.stem + ".d"), "unity": obj / (stem + "__ALL.d")}
    watch = {**manifests, **opened, **{f"deps/{k}": v for k, v in deps.items()}}
    receipt["compiler_inputs"] = {}
    for kind, file in deps.items():
        roles, paths = p105["compiler_roles"](file.read_text(), kind, cpp, cpp.relative_to(out).as_posix(),
                                              TOP, obj, tool_paths, rs, EVIDENCE)
        receipt["compiler_inputs"][kind] = roles
        watch.update({f"{kind}/{k}": v for k, v in paths.items()})
    binary = p105["canonical"](obj / stem)
    with binary.open("rb") as f:
        require(f.read(4) == b"\x7fELF" and os.access(binary, os.X_OK), "not an executable model")
    watch["binary"] = binary
    sealed = p105["stable_paths"](watch)
    receipt["model_sha256"] = sealed
    receipt["mode_results"] = {}
    for (mode, argv), label in zip(MODES.items(), simulations, strict=True):
        require(digest(binary) == sealed["binary"], "binary changed before run")
        raw = probe.step(label, (binary, *argv), timeout=75)
        receipt["mode_results"][mode] = parse_case(raw, mode, EVIDENCE)
        require(digest(binary) == sealed["binary"], "binary changed after run")
    require(p103["clean_head"](probe, git, "after") == head and tuple(probe.steps) == plan,
            "changed checkout or recorded build steps")
    project.postflight()
    probe.sample()
    require(p105["stable_paths"](watch) == sealed and p105["stable_paths"](source_paths) == source_sha
            and rs["fingerprints"](tool_paths) == tool_sha
            and all(digest(out / info["log"]) == info["log_sha256"] for info in probe.steps.values()),
            "verified inputs, tool or logs were modified")


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT) or not out.is_dir() or any(out.iterdir()):
        parser.error("--out-dir must be an empty directory outside the source tree")
    receipt = {"schema_version": 1, "target": "wave16-dxa-audited-affine5", "steps": {},
               "scope": "Opt-in RV64 modeled logical RS stock pair; no physical or default-path claim."}
    phase = ["preflight"]
    try:
        verify(args, out, receipt, phase)
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        receipt.update(outcome="fail", failure={"step": phase[0], "detail": str(error)})
        print(f"{phase[0]}: {error}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    with (out / "summary.json").open("x") as stream:
        json.dump(receipt, stream, indent=2, sort_keys=True)
        stream.write("\n")
    print(f"P151 mounted evidence: {out / 'summary.json'}")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
