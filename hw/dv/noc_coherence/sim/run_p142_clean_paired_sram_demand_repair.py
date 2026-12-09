#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify an optional clean demand repair and a separately linked no-repair control."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
import subprocess
import sys
from types import ModuleType

DV = "hw/dv/noc_coherence/sim"
P141 = DV + "/run_p141_clean_paired_sram_empty_way.py"
P141_SHA = "af2166e1ae28848c91a26a43e5ddea9bb3d80d8d368a55eabfd162f4f39c8c5f"
ROOT_PROJECTION = "hw/scripts/derive_p142_clean_demand_repair.py"
REPAIR = "hw/rtl/coherence/l2_slc/VX_l2_clean_demand_repair_admit.sv"
BOARD_RECIPE = DV + "/derive_p142_demand_repair_board.py"
DV_STORE = DV + "/derive_p142_one_clean_codeword_fixture.py"
DRIVER_RECIPE = DV + "/derive_p142_clean_paired_demand_repair_cpp.py"
PINS = {
    ROOT_PROJECTION: "7d01c4c0e0d6b8bfb9c49f4d4c00f37b3fa5017bd39ed3ac35c080042fdd12b8",
    BOARD_RECIPE: "880c135594086c74711c6a264c1b77e7f468f3e0d1b86ba0f669fa79a20ecf03",
    DV_STORE: "f88872a3262a51490c75fd616ddc9266baddd1291a9eee60c445d210c3d48379",
    DRIVER_RECIPE: "6246aa64de1f9d7721828881c6b7b4ba68134b80831cade2e53ad6c0b7ee9d4f",
    REPAIR: "d721f605aff81694b89e985d55b9612a393d8f9d97cd9e783b98687770ea8104",
}
HIT = "tb_p2_clean_paired_sram_demand_repair_top"
MODEL = "V" + HIT
BOARD_SHA = "f50d9a36fde23ebc2a1ae6d638ae4bfbc82bea8eb270d61f24a661c5d43b5683"
CPP_SHA = "81ee41518f6ab8087033ad421a1e4e6cc9ebd7e83c95b8eb1fcbfae6e4903b8f"
PRODUCT_REPAIR_SHA = "105a8e05c151eb29d95dd30651507bb642552c2f7a09ecc8d4fd593bfbe0347d"
ABI_SHA = "c53fd980f9d5cb5d770ec7760811992fbe8f51321a86ba5cb67a7cfb51e25017"
MODE_PINS = {
    "repair": "36a7c78adefd5101c9996639e111c5fee848144e2273f98c35f6d19b0b60862c",
    "no-repair": "d09f324beca17101d3f7475fd4c94b0131519b0c5a0778874d138e3ac0b663ed",
}
EXPECTED_CONTROL = 'FAIL p2_clean_paired_sram_demand_repair upper demand corrects one actual SRAM word before any exact typed/public result c473: actual selected corrected READ_HIT offered before matching local scrub ACK'
EXPECTED_COUNTERS = {
    "checks": 56782,
    "cycles": 603,
    "declarations": 1,
    "init_low_physical_rows": 32,
    "init_high_physical_rows": 32,
    "core_take": 7,
    "core_pay": 7,
    "shared": 7,
    "guard": 7,
    "order_alloc": 7,
    "order_retire": 7,
    "storage_take": 7,
    "storage_pay": 7,
    "p2_read": 3,
    "backing_read": 3,
    "foreground_read": 3,
    "typed_read": 3,
    "phy_read": 3,
    "phy_pay": 3,
    "backing_write": 0,
    "phy_write": 0,
    "phy_read_lanes": 3,
    "autonomous_refresh_lanes": 15,
    "bank_installs": 3,
    "warm_bank_reads": 4,
    "ordinary_bank_acks": 7,
    "data_decodes": 4,
    "seeded_install": 1,
    "scrub_writes": 1,
    "scrub_acks": 1,
    "corrected_ce_mask": 4,
    "scrub_word_mask": 4,
    "scrub_row": 5,
    "repeated_ce_mask": 0,
    "typed_ce": 1,
    "public_ce": 1,
    "dir_take": 7,
    "dir_pay": 7,
    "dir_lookup": 7,
    "dir_write": 3,
    "dir_verify_reads": 3,
    "dir_verified": 3,
    "dir_already": 4,
    "a_dir_set": 0,
    "a_dir_way": 0,
    "b_dir_set": 4,
    "b_dir_way": 0,
    "a_lower_row": 4,
    "a_upper_row": 5,
    "b_lower_row": 0,
    "b_encoded_way": 0,
    "a_final_valid": 3,
    "b_final_valid": 1,
    "b_phy_lane": 0,
    "b_phy_col": 34,
    "b_phy_hold": 8,
    "a_ejection_hold": 8,
    "a_public_at": 150,
    "u_accepted_at": 151,
    "b_cas_at": 306,
    "b_phy_pay_at": 315,
    "b_typed_pay_at": 360,
    "b_bank_write_at": 362,
    "b_bank_ack_at": 363,
    "b_storage_pay_at": 366,
    "b_dir_pay_at": 378,
    "b_public_at": 398,
    "corrupted_install_at": 235,
    "corrected_decode_at": 471,
    "scrub_write_at": 472,
    "scrub_ack_at": 473,
    "repaired_endpoint_pay_at": 475,
    "repaired_storage_pay_at": 476,
    "repaired_dir_pay_at": 482,
    "repaired_public_pay_at": 502,
    "repeated_bank_at": 518,
    "repeated_decode_at": 519,
    "repeated_public_pay_at": 548,
    "last_warm_public_at": 594
}


def need(condition, message):
    if not condition:
        raise ValueError(message)


def load_base(source):
    from hashlib import sha256
    path = source / P141
    raw = path.read_bytes()
    need(path.resolve(strict=True) == path and sha256(raw).hexdigest() == P141_SHA,
         "wrong exact P141 native build implementation")
    base = ModuleType("_p142_pinned_p141")
    base.__file__ = str(path)
    exec(compile(raw, str(path), "exec"), vars(base))
    return base


def consume(mode, raw):
    lines = raw.decode("ascii").splitlines()
    need(len(lines) == 1, "wrong single mounted result line")
    if mode == "no-repair":
        need(EXPECTED_CONTROL is not None and lines[0] == EXPECTED_CONTROL,
             "no-repair variant did not reach the exact expected real result")
        return {"earlier_actual_head_without_repair_ack": lines[0]}
    fields = lines[0].split()
    need(fields[:2] == ["PASS", "p2_clean_paired_sram_demand_repair_mounted"],
         "missing positive repair evidence")
    pairs = [re.fullmatch(r"([a-z0-9_]+)=(0|[1-9][0-9]*)", word) for word in fields[2:]]
    need(all(pairs) and len(pairs) == len({p[1] for p in pairs}), "invalid typed result counters")
    counters = {p[1]: int(p[2]) for p in pairs}
    need(counters == EXPECTED_COUNTERS, "changed measured positive causal result")
    return counters


def source_roles(base, manifest, selected, raw_top, selector, repair, board=None):
    production = [base.root_path(row["path"]) for row in manifest["sources"]]
    rtl = []
    for role in production:
        if role.name == Path(base.STOCK).name:
            rtl.append(selector)
            if repair is not None:
                rtl.append(repair)
            rtl.append(selected)
        elif role.name == base.RTL_TOP:
            rtl.append(raw_top)
        else:
            rtl.append(role)
    if board is not None:
        rtl.append(board)
    count = 72 + (repair is not None) + (board is not None)
    need(len(rtl) == len(set(rtl)) == count, "invalid ordered actual product roles")
    return rtl


def frontend(verilator, top, obj, source, manifest, rtl):
    tree = source / "hw/rtl"
    return [verilator, "--cc", "--output-split", "20000", "--language", "1800-2012",
            "--assert", "-Wall", "-Wno-fatal",
            "--top-module", top, "--Mdir", obj, *manifest["includes"], *manifest["defines"],
            "-y", tree / "libs", "-y", tree / "coherence/dir", *rtl]


def mode_run(mode, base, scope, src, manifest, old, product, board, cpp, tools):
    folder = scope.path / mode
    folder.mkdir()
    verilator, root, make = tools
    selector = src / base.SELECTOR
    repair = src / REPAIR if mode == "repair" else None
    expected = product if repair is not None else old / Path(base.STOCK).name
    selected = folder / Path(base.STOCK).name
    command = [sys.executable, "-I", "-S", "-B", src / DV_STORE, "--source", expected, "--out", selected]
    scope.exec(mode + "-verification-store", command, folder)
    scope.exec(mode + "-store-replay", [*command, "--check"], folder)
    need(base.pin(selected) == MODE_PINS[mode], "verification-only codeword placement bytes changed")
    rtl = source_roles(base, manifest, selected, old / base.RTL_TOP, selector, repair, board)
    obj = folder / "obj"
    arg = frontend(verilator, HIT, obj, src, manifest, rtl)
    raw = scope.exec(mode + "-translate", arg, folder, maximum=120)
    advisories = base.check_warnings(raw, src)
    header, dat = obj / (MODEL + ".h"), obj / (MODEL + "__verFiles.dat")
    need(base.pin(header) == ABI_SHA, "wrong actual generated demand-repair ABI")
    opened = base.frontend_inputs(dat, rtl, manifest, verilator, root)
    (folder / "actual-frontend-inputs.json").write_text(json.dumps(opened, sort_keys=True, indent=2) + "\n")
    refs = (src / DV / "p2_golden_ref.cpp", src / DV / "p2_golden_ref.h",
            src / "hw/dv/hbm_de/p102_rs_codeword_ref.hpp")
    frozen = {**opened, **{str(q): base.pin(q) for q in (cpp, header, dat, *refs)}}
    compiler = "/usr/bin/g++"
    common = [compiler, "-std=c++17", "-O0", "-Wall", "-Wextra", "-Werror",
              "-I" + str(obj), "-I" + str(src / DV), "-I" + str(src / "hw/dv/hbm_de"),
              "-isystem", root / "include", "-isystem", root / "include/vltstd"]
    scope.exec(mode + "-compile-driver", [*common, "-c", cpp, "-o", "driver.o"], folder)
    scope.exec(mode + "-compile-oracle", [*common, "-c", refs[0], "-o", "oracle.o"], folder)
    scope.exec(mode + "-compile-rtl", [make, "-C", obj, "-j2", "-f", MODEL + ".mk",
               "VM_PARALLEL_BUILDS=0", "OBJCACHE=", "CXX=" + compiler, "LINK=" + compiler,
               "OPT_FAST=-O0", "OPT_SLOW=-O0"], folder, maximum=300)
    elf = folder / MODEL
    scope.exec(mode + "-link", [compiler, "driver.o", "oracle.o", obj / (MODEL + "__ALL.a"),
               obj / "libverilated.a", "-pthread", "-lpthread", "-latomic", "-o", elf], folder)
    rc = 0 if repair is not None else 1
    result = consume(mode, scope.exec(mode + "-simulate", [elf], folder, expected=rc))
    need(all(base.pin(Path(k)) == v for k, v in frozen.items()), "scoped hardware or driver bytes changed")
    evidence = {"result": result, "expected_exit": rc, "abi_sha256": ABI_SHA, "actual_input_count": len(opened),
                "actual_input_ledger_sha256": base.pin(folder / "actual-frontend-inputs.json"),
                "file_manifest_sha256": base.pin(dat), "executable_sha256": base.pin(elf),
                "diagnostics": advisories}
    evidence.update(base.archive_phase(scope, mode))
    return evidence


def run(args):
    source = Path(args.source_root)
    base = load_base(source)
    source = base.root_path(source, directory=True)
    build = base.root_path(args.build_root, directory=True)
    out = base.root_path(args.out_dir, directory=True)
    need(not build.is_relative_to(source) and out.is_relative_to(build) and out != build
         and not any(out.iterdir()), "require empty out-of-tree output")
    source_pins = {**base.PINS, **PINS}
    need(all(base.pin(base.root_path(source / role)) == value for role, value in source_pins.items()),
         "source/tooling input differs from the admitted proof")
    verilator = base.root_path(args.verilator)
    root = base.root_path(args.verilator_root, directory=True)
    make = base.root_path(args.make)
    sdk = verilator.parents[1]
    need(verilator == sdk / "bin/verilator" and root == sdk / "share/verilator"
         and make == Path("/usr/bin/make"), "wrong pinned native roots")
    tools = {sdk / path: value for path, value in base.TOOL_FILES.items()}
    tools.update((Path(path), value) for path, value in base.NATIVE_EXECUTABLES.items())
    need(all(base.pin(q) == x for q, x in tools.items()), "native tool inputs differ")
    context = base.ScopedRun(out, {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "LANG": "C", "TZ": "UTC",
                                  "VERILATOR_ROOT": str(root)})
    py = [sys.executable, "-I", "-S", "-B"]
    version = context.exec("verilator-version", [verilator, "--version"], out)
    need(version.startswith(b"Verilator 5.050 2026-07-01 rev v5.050"), "wrong Verilator version")
    bundle = out / "bundle"
    compose = [*py, source / base.ASSEMBLER, "--source-root", source, "--build-root", build, "--out-dir", bundle]
    context.exec("production-assembly", compose, out)
    context.exec("independent-production-replay", [*compose, "--check"], out)
    manifest = json.loads((bundle / "manifest.json").read_text())
    need(manifest["top"] == base.RTL_TOP.removesuffix(".sv") and len(manifest["sources"]) == 71
         and len(manifest["implicit_sources"]) == 14, "wrong nominal product bundle")
    original = out / "empty-way-base"
    context.exec("original-empty-way", [*py, source / base.PLACEMENT, "--root",
                 bundle / "rtl" / base.RTL_TOP, "--residency", source / base.STOCK,
                 "--selector", source / base.SELECTOR, "--mode", "empty-way", "--out-dir", original], out)
    product_dir = out / "product"
    product_dir.mkdir()
    product = product_dir / Path(base.STOCK).name
    projection = [*py, source / ROOT_PROJECTION, "--source", original / Path(base.STOCK).name, "--out", product]
    context.exec("repair-product-projection", projection, out)
    context.exec("repair-product-replay", [*projection, "--check"], out)
    need(base.pin(product) == PRODUCT_REPAIR_SHA, "wrong repair product bytes")
    raw_hdl = source_roles(base, manifest, product, original / base.RTL_TOP,
                           source / base.SELECTOR, source / REPAIR)
    raw_top = base.RTL_TOP.removesuffix(".sv")
    raw_dir = out / "raw-product"
    raw_dir.mkdir()
    raw_obj = raw_dir / "obj"
    raw_log = context.exec("fault-free-production-elaboration",
                          frontend(verilator, raw_top, raw_obj, source, manifest, raw_hdl),
                          raw_dir, maximum=120)
    raw_header = raw_obj / ("V" + raw_top + ".h")
    raw_dat = raw_obj / ("V" + raw_top + "__verFiles.dat")
    need(base.pin(raw_header) == "36bf881d34d4ff225212cfc148ef005913dcbdf8af2a3054364af2b3970b7310",
         "fault-free production interface differs")
    raw_inputs = base.frontend_inputs(raw_dat, raw_hdl, manifest, verilator, root)
    need(len(raw_hdl) == 73 and len(raw_inputs) == 90 and all(not Path(name).name.startswith("tb_")
         for name in raw_inputs), "testbench or unexpected inputs in the fault-free production check")
    raw_ledger = raw_dir / "actual-frontend-inputs.json"
    raw_ledger.write_text(json.dumps(raw_inputs, sort_keys=True, indent=2) + "\n")
    raw_evidence = {"ordered_sv_inputs": len(raw_hdl), "actual_reads": len(raw_inputs),
                    "actual_inputs_sha256": base.pin(raw_ledger), "raw_header_sha256": base.pin(raw_header),
                    "manifest_sha256": base.pin(raw_dat), "advisories": base.check_warnings(raw_log, source),
                    "native_simulation": False}
    raw_evidence.update(base.archive_phase(context, "raw-product"))
    seeded = json.loads(context.exec("reference-seeds", [*py, source / base.SEEDS, "--source-root", source,
                                                        "--out-dir", out / "reference-seeds"], out))
    original_board = out / (base.TOP + ".sv")
    context.exec("original-passive-board", [*py, source / base.BOARD_RECIPE, "--source", seeded["board"],
                                            "--out", original_board], out)
    board = out / (HIT + ".sv")
    context.exec("repair-passive-board", [*py, source / BOARD_RECIPE, "--source", original_board, "--out", board], out)
    prior_driver = out / "empty-way-driver"
    context.exec("original-driver", [*py, source / base.CPP_RECIPE, seeded["driver"], prior_driver], out)
    driver_folder = out / "repair-driver"
    context.exec("repair-driver-projection", [*py, source / DRIVER_RECIPE,
                                             prior_driver / (base.TOP + ".cpp"), driver_folder], out)
    cpp = driver_folder / (HIT + ".cpp")
    need(base.pin(board) == BOARD_SHA and base.pin(cpp) == CPP_SHA, "wrong passive board or actual checker")
    results = {mode: mode_run(mode, base, context, source, manifest, original, product, board, cpp,
                              (verilator, root, make)) for mode in ("repair", "no-repair")}
    need(results["repair"]["executable_sha256"] != results["no-repair"]["executable_sha256"],
         "same executable for positive and no-repair control")
    context.exec("final-production-replay", [*compose, "--check"], out)
    need(all(base.pin(source / role) == value for role, value in source_pins.items())
         and all(base.pin(q) == x for q, x in tools.items()), "changed protected source/tool input")
    receipt = {"schema_version": 1, "outcome": "pass", "scope": "offline modeled clean sector ECC repair only",
               "fault_free_production_elaboration": raw_evidence,
               "minimum_free_bytes": context.min_free, "peak_output_bytes": context.peak, "results": results}
    (out / "summary.json").write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    print("P142 mounted gate PASS: one modeled SRAM masked repair before the held read and actual no-repair control")


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    for opt in ("source-root", "build-root", "out-dir", "verilator", "verilator-root", "make"):
        parser.add_argument(f"--{opt}", required=True)
    try:
        run(parser.parse_args())
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, f"P142 mounted gate: {error}\n")


if __name__ == "__main__":
    main()
