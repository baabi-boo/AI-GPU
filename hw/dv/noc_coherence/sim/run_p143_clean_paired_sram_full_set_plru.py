#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify stock recency selection on the optional full clean paired SRAM set."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from types import ModuleType

DV = "hw/dv/noc_coherence/sim"
P142 = DV + "/run_p142_clean_paired_sram_demand_repair.py"
P142_SHA = "7a8e3455be0f29b74e7677ed95676bc891dfb43563d4e63ebe07ea56e0e48386"
FULL_SET = "hw/scripts/derive_p143_full_clean_plru.py"
ADAPTER = "hw/rtl/coherence/l2_slc/VX_l2_clean_full_set_plru.sv"
STOCK_POLICY = "hw/rtl/coherence/l2_slc/VX_l2_repl_policy.sv"
PRIORITY = "hw/rtl/libs/VX_priority_encoder.sv"
LZC = "hw/rtl/libs/VX_lzc.sv"
SCAN = "hw/rtl/libs/VX_scan.sv"
FIND = "hw/rtl/libs/VX_find_first.sv"
BOARD = DV + "/derive_p143_full_set_plru_board.py"
DRIVER = DV + "/derive_p143_clean_paired_full_set_plru_cpp.py"
TOP = "tb_p2_clean_paired_sram_full_set_plru_top"
MODEL = "V" + TOP
PINS = {
    FULL_SET: "20e725959fcecd1ca427476a68cd3c9fc4f946f9d8ab3b7f19db368b6874865a", BOARD: "7c899cc9868cf2e5b9eb655111a90e84b80fdd4b14f7ce1d7cd95ee8f2c1b789",
    DRIVER: "d0e76ee8ab0f7d7b106e9a606921fc02343d0f5e99c5f56349b2255c015e321d",
    ADAPTER: "0a682ebf694685a45e557888baf19ac794582ab46207b4e5e6da08af2a94e4c3",
    STOCK_POLICY: "cb78da30665484fec7e8f998d25606323b262664d917af0de29439ac446646ab",
    PRIORITY: "f8bd9d4a4cb3b3ffaa39fe058d9ee083c50b80c38d607f64fc842977e53a576a",
    LZC: "a25a05951796e2877886d5ade96304a71d130539fba125376cc14594d1f9eed8",
    SCAN: "1bf0cc6d47c1053b829611be58d3f8eaadcd0622c701e2fae6cd4ae8d2770443",
    FIND: "148dbbfbc0eba6b9bb53a3a6ef656556a90fb71b5630329b206bfbd132cdee90",
}
BOARD_SHA = "b555cd100e8fa3be5d16773b90ce5605eebfbeeb4e45058241479e41f4827fb4"
DRIVER_SHA = "47bac21e292da6ce13cdc9916b8d505bdbe22373481982ed915216f74467013c"
ABI_SHA = "851e9281f45ae4316d6358feffd49d39e6e6ad55530973dd89a66e151687def6"
RAW_ABI_SHA = "36bf881d34d4ff225212cfc148ef005913dcbdf8af2a3054364af2b3970b7310"
MODE_SHA = {
    "recency": "4dc9491983793b7cd316772137f232ede49be7be5819e49be0f3ae63b4248930",
    "no-warm-touch": "2b56972ca9e7415e346363b6ea475f44334cbb264cd7dd88896d091bcab31e27",
}
POSITIVE = {
    "checks": 112036,
    "cycles": 1158,
    "declarations": 1,
    "core_take": 13,
    "core_pay": 13,
    "shared": 13,
    "guard": 13,
    "order_alloc": 13,
    "order_retire": 13,
    "storage_take": 13,
    "storage_pay": 13,
    "leaf_pay": 13,
    "leaf_line_miss_pay": 6,
    "leaf_sector_miss_pay": 1,
    "p2_read": 7,
    "backing_read": 7,
    "foreground_read": 7,
    "typed_read": 7,
    "phy_read": 7,
    "phy_pay": 7,
    "backing_write": 0,
    "phy_write": 0,
    "phy_read_lanes": 3,
    "autonomous_refresh_lanes": 15,
    "bank_installs": 7,
    "warm_bank_reads": 6,
    "fill_touches": 7,
    "hit_touches": 6,
    "shaping_pays": 2,
    "shaping_touches": 2,
    "full_set_writes": 2,
    "dir_write": 6,
    "dir_verified": 6,
    "dir_already": 7,
    "a_lower_row": 4,
    "a_upper_row": 5,
    "b_cold_row": 0,
    "c_cold_row": 2,
    "d_cold_row": 6,
    "e_row": 6,
    "e_victim_tag": 19,
    "d_refetch_row": 0,
    "d_refetch_victim_tag": 17,
    "d_original_dir_way": 1,
    "d_refetch_dir_way": 1,
    "a_touch_at": 649,
    "b_touch_at": 700,
    "e_cas_at": 753,
    "e_typed_pay_at": 802,
    "e_bank_write_at": 804,
    "e_public_at": 840,
    "d_refetch_cas_at": 1068,
    "d_refetch_bank_write_at": 1119,
    "d_refetch_public_at": 1149
}
CONTROL = 'FAIL p2_clean_paired_sram_full_set_plru E true full-set cold READ then distinct W3 bank offer after both paid warm hits c804: full-set E bank offer did not evict W3 after both actual warm hits observed_way=0 observed_encoded_way=0 observed_row=0 stock_victim=0 paid_warm=2 touched_warm=0'


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def import_p142(source):
    path = source / P142
    raw = path.read_bytes()
    need(path.resolve(strict=True) == path and sha256(raw).hexdigest() == P142_SHA, "changed exact retained P142 runner")
    result = ModuleType("_p143_pinned_p142")
    result.__file__ = str(path)
    exec(compile(raw, str(path), "exec"), vars(result))
    return result


def parse(mode, payload):
    lines = payload.decode("ascii").splitlines()
    need(len(lines) == 1, "expected one mounted terminal line")
    if mode == "no-warm-touch":
        need(CONTROL is not None and lines[0] == CONTROL, "wrong actual preedge no-warm-touch discriminator")
        return {"preedge_offer": lines[0], "bank_write_accepted": False}
    fields = lines[0].split()
    need(fields[:2] == ["PASS", "p2_clean_paired_sram_full_set_plru_mounted"], "wrong mounted positive result")
    pairs = [re.fullmatch(r"([a-z0-9_]+)=(0|[1-9][0-9]*)", x) for x in fields[2:]]
    need(all(pairs) and len(pairs) == len({x[1] for x in pairs}), "invalid measured replacement counters")
    counters = {x[1]: int(x[2]) for x in pairs}
    need(counters == POSITIVE, "changed measured ordered clean PLRU outcomes")
    return counters


def filelist(base, prior, source, manifest, derived, board=None):
    rtl = []
    for item in manifest["sources"]:
        file = base.root_path(item["path"])
        if file.name == Path(base.STOCK).name:
            rtl.extend(source / role for role in (base.SELECTOR, prior.REPAIR, PRIORITY, LZC, STOCK_POLICY, ADAPTER))
            file = derived / file.name
        elif file.name == base.RTL_TOP:
            file = derived / file.name
        rtl.append(file)
    if board is not None:
        rtl.append(board)
    need(len(rtl) == len(set(rtl)) == (78 if board is not None else 77), "wrong definitive RTL closure")
    return rtl


def translate(scope, base, prior, source, manifest, tools, mode, rtl, *, mounted):
    v, root, _make = tools
    folder = scope.path / mode
    folder.mkdir()
    obj = folder / "obj"
    top = TOP if mounted else base.RTL_TOP.removesuffix(".sv")
    model = "V" + top
    command = prior.frontend(v, top, obj, source, manifest, rtl)
    raw = scope.exec(mode + "-translate", command, folder, maximum=120)
    expected = ABI_SHA if mounted else RAW_ABI_SHA
    header, dat = obj / (model + ".h"), obj / (model + "__verFiles.dat")
    need(base.pin(header) == expected, "actual generated model ABI differs")
    opened = base.frontend_inputs(dat, rtl, manifest, v, root)
    need(len(opened) == (96 if mounted else 95), "unexpected full-set frontend closure")
    if not mounted:
        need(not any(Path(q).name.startswith("tb_") for q in opened), "model fixture leaked into fault-free production")
    ledger = folder / "actual-frontend-inputs.json"
    ledger.write_text(json.dumps(opened, sort_keys=True, indent=2) + "\n")
    first = {"abi_sha256": expected, "actual_input_count": len(opened), "ordered_rtl_inputs": len(rtl),
             "actual_input_sha256": base.pin(ledger), "file_manifest_sha256": base.pin(dat),
             "diagnostics": base.check_warnings(raw, source)}
    return folder, obj, first, opened


def run_model(mode, scope, base, prior, source, manifest, derived, board, cpp, tools):
    folder, obj, result, pinned = translate(scope, base, prior, source, manifest, tools, mode,
                                            filelist(base, prior, source, manifest, derived, board), mounted=True)
    _v, kit, make = tools
    refs = [source / DV / "p2_golden_ref.cpp", source / DV / "p2_golden_ref.h",
            source / "hw/dv/hbm_de/p102_rs_codeword_ref.hpp"]
    frozen = {**pinned, **{str(f): base.pin(f) for f in (cpp, *refs)}}
    compiler = "/usr/bin/g++"
    common = [compiler, "-std=c++17", "-O0", "-Wall", "-Wextra", "-Werror",
              "-I"+str(obj), "-I"+str(source / DV), "-I"+str(source / "hw/dv/hbm_de"),
              "-isystem", kit / "include", "-isystem", kit / "include/vltstd"]
    scope.exec(mode + "-compile-checker", [*common, "-c", cpp, "-o", "driver.o"], folder)
    scope.exec(mode + "-compile-oracle", [*common, "-c", refs[0], "-o", "oracle.o"], folder)
    scope.exec(mode + "-compile-rtl", [make, "-C", obj, "-j2", "-f", MODEL + ".mk",
               "VM_PARALLEL_BUILDS=0", "OBJCACHE=", "CXX=" + compiler, "LINK=" + compiler,
               "OPT_FAST=-O0", "OPT_SLOW=-O0"], folder, maximum=300)
    exe = folder / MODEL
    scope.exec(mode + "-link", [compiler, "driver.o", "oracle.o", obj / (MODEL + "__ALL.a"),
               obj / "libverilated.a", "-pthread", "-lpthread", "-latomic", "-o", exe], folder)
    expected = 0 if mode == "recency" else 1
    raw = scope.exec(mode + "-simulate", [exe], folder, expected=expected)
    result.update(outcome=parse(mode, raw), executable_sha256=base.pin(exe), expected_exit=expected)
    need(all(base.pin(Path(q)) == h for q, h in frozen.items()), "frozen mounted source changed")
    result.update(base.archive_phase(scope, mode))
    return result


def run(args):
    source = Path(args.source_root)
    prior = import_p142(source)
    base = prior.load_base(source)
    source = base.root_path(source, directory=True)
    build = base.root_path(args.build_root, directory=True)
    out = base.root_path(args.out_dir, directory=True)
    need(not build.is_relative_to(source) and out.is_relative_to(build) and out != build
         and not any(out.iterdir()), "fresh canonical out-of-tree destination required")
    pins = {**base.PINS, **prior.PINS, **PINS}
    need(all(base.pin(base.root_path(source / role)) == value for role, value in pins.items()),
         "changed exact verified source role")
    verilator, make = base.root_path(args.verilator), base.root_path(args.make)
    root = base.root_path(args.verilator_root, directory=True)
    suite = verilator.parents[1]
    tool_pins = {suite / role: value for role, value in base.TOOL_FILES.items()}
    tool_pins.update((Path(role), value) for role, value in base.NATIVE_EXECUTABLES.items())
    need(verilator == suite / "bin/verilator" and root == suite / "share/verilator"
         and make == Path("/usr/bin/make") and all(base.pin(q) == h for q, h in tool_pins.items()),
         "wrong exact native assets")
    scope = base.ScopedRun(out, {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "LANG": "C", "TZ": "UTC",
                                 "VERILATOR_ROOT": str(root)})
    py = [sys.executable, "-I", "-S", "-B"]
    need(scope.exec("verilator-version", [verilator, "--version"], out).startswith(b"Verilator 5.050 2026-07-01 rev v5.050"),
         "wrong Verilator")
    bundle = out / "bundle"
    compose = [*py, source / base.ASSEMBLER, "--source-root", source, "--build-root", build, "--out-dir", bundle]
    scope.exec("production-assembly", compose, out)
    scope.exec("independent-production-replay", [*compose, "--check"], out)
    manifest = json.loads((bundle / "manifest.json").read_bytes())
    need(len(manifest["sources"]) == 71 and len(manifest["implicit_sources"]) == 14,
         "changed original product closure")
    # The stock priority encoder's lexical generate includes VX_scan. Bind
    # its actual frontend read even if the full clean set never uses it.
    manifest["implicit_sources"].append({"path": str(source / SCAN), "sha256": PINS[SCAN]})
    p141 = out / "empty-way-base"
    scope.exec("exact-prior-placement", [*py, source / base.PLACEMENT, "--root", bundle / "rtl" / base.RTL_TOP,
               "--residency", source / base.STOCK, "--selector", source / base.SELECTOR,
               "--mode", "empty-way", "--out-dir", p141], out)
    p142 = out / "repair-src"
    p142.mkdir()
    old = p142 / Path(base.STOCK).name
    scope.exec("exact-prior-repair", [*py, source / prior.ROOT_PROJECTION,
               "--source", p141 / old.name, "--out", old], out)
    need(base.pin(old) == prior.PRODUCT_REPAIR_SHA, "unexpected prior fault-free repair role")
    products = {}
    for mode in MODE_SHA:
        directory = out / ("variant-" + mode)
        command = [*py, source / FULL_SET, "--root", p141 / base.RTL_TOP, "--residency", old,
                   "--out-dir", directory]
        if mode == "no-warm-touch":
            command.append("--control-no-hit-touch")
        scope.exec(mode + "-projection", command, out)
        scope.exec(mode + "-projection-check", [*command, "--check"], out)
        need(base.pin(directory / old.name) == MODE_SHA[mode], "wrong stock policy projection mode")
        products[mode] = directory
    tools = verilator, root, make
    _, _, production, _ = translate(scope, base, prior, source, manifest, tools, "raw-product",
                                     filelist(base, prior, source, manifest, products["recency"]), mounted=False)
    production.update(base.archive_phase(scope, "raw-product"))
    seeds = json.loads(scope.exec("reference-seeds", [*py, source / base.SEEDS, "--source-root", source,
                                                     "--out-dir", out / "reference-seeds"], out))
    previous_board = out / (base.TOP + ".sv")
    scope.exec("previous-passive-board", [*py, source / base.BOARD_RECIPE, "--source", seeds["board"],
                                          "--out", previous_board], out)
    board = out / (TOP + ".sv")
    scope.exec("full-set-passive-board", [*py, source / BOARD, "--source", previous_board, "--out", board], out)
    prior_driver = out / "prior-driver"
    scope.exec("previous-driver", [*py, source / base.CPP_RECIPE, seeds["driver"], prior_driver], out)
    checker = out / "full-set-checker"
    scope.exec("full-set-driver", [*py, source / DRIVER, prior_driver / (base.TOP + ".cpp"), checker], out)
    cpp = checker / (TOP + ".cpp")
    need(base.pin(board) == BOARD_SHA and base.pin(cpp) == DRIVER_SHA, "wrong full-set observations/checker")
    results = {mode: run_model(mode, scope, base, prior, source, manifest, products[mode], board, cpp, tools)
               for mode in products}
    need(results["recency"]["executable_sha256"] != results["no-warm-touch"]["executable_sha256"],
         "same binary cannot count as a true control")
    scope.exec("final-production-replay", [*compose, "--check"], out)
    need(all(base.pin(source / role) == h for role, h in pins.items())
         and all(base.pin(f) == h for f, h in tool_pins.items()), "protected input changed across modes")
    receipt = {"schema_version": 1, "outcome": "pass", "scope": "optional modeled full-clean-set replacement only",
               "fault_free_production_elaboration_not_native": production, "results": results,
               "minimum_free_bytes": scope.min_free, "peak_output_bytes": scope.peak}
    (out / "summary.json").write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n")
    print("P143 mounted gate PASS: actual aged-victim choice and compiled no-warm-touch comparison")


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    for opt in ("source-root", "build-root", "out-dir", "verilator", "verilator-root", "make"):
        parser.add_argument(f"--{opt}", required=True)
    try:
        run(parser.parse_args())
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, f"P143 mounted gate: {error}\n")


if __name__ == "__main__":
    main()
