#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check source-only error revocation with the actual read-failure and close owners."""

import argparse
from pathlib import Path
import re
import runpy
import sys

HERE = Path(__file__).resolve()
DV = HERE.parent
BASE = DV / "run_second_read_failure.py"
PRIOR = runpy.run_path(str(BASE))
COMMON = PRIOR["COMMON"]
OWNER, CLOSE = PRIOR["OWNER"], COMMON["CLOSE"]
DRIVER = DV / "second_source_error_verification.sv"
BENCH = DV / "tb_second_source_window_close_owner.sv"
SCENARIOS = DV / "tb_second_source_error_revoke.svh"
TIMING = DV / "tb_second_source_error_timing.svh"
FORMAL = DV / "formal_second_source_error_revoke.sv"
NATIVE = DV / "second_source_error_native.svh"
RTL = COMMON["ROOT"] / "hw/rtl"
STOCK_VERIFY = (
    RTL / "tmem/VX_tmem_pkg.sv", RTL / "tcu/v2/VX_tcu_v2_pkg.sv",
    RTL / "dxa/v2/VX_dxa_v2_tmem_shared_ports_pkg.sv",
    RTL / "dxa/v2/VX_dxa_v2_second_result_readback_owner.sv",
    RTL / "dxa/v2/VX_dxa_v2_second_guarded_result_verify_owner.sv",
)
require, sha = PRIOR["require"], PRIOR["sha"]
PARAMETERS = (
    (OWNER, "ENABLE_FAILURE", "ENABLE_SOURCE_REVOKE", "source revoke requires the failure observer"),
    (CLOSE, "ENABLE_CLOSE", "ENABLE_ERROR_REVOKE", "error revoke requires the source closer"),
)
SYNTHETIC = "SECOND_SOURCE_ERROR_FOUR_PASS cases=52 checks=8194"
STOCK = "SECOND_SOURCE_ERROR_STOCK_PASS cases=33 checks=4625"
ROW = "SECOND_SOURCE_ERROR_ROW_PASS cases=10 checks=1722"
TIMING_CHECKS = (4299, 4177, 4432, 4372)
DEPTH = 102
PROPERTIES = {
    "actual_book", "booked_once", "canonical_disable", "exact_status", "exact_time", "frozen_mask", "identity",
    "lane_one", "lane_zero", "matching_payment", "no_alias", "no_cutthrough", "no_early_result", "no_repeat",
    "no_unowned_issue", "ordinary_closed", "original_identity", "sealed", "stable", "tags",
    "retained_offer", "independent_drain", "one_edge_offer", "sticky_late", "current_fault",
}
COVERS = {
    "both_owed", "collateral_veto", "denied_one", "denied_zero", "full_pay", "original_held", "partial_pay",
    "stale_veto", "typed_hold", "wrong_head", "final_incident", "held_incident",
}


def result(run, name, command, marker):
    log = run.command(name, command)
    require(log.splitlines().count(marker) == 1 and "FATAL:" not in log and "%Error" not in log,
            name + ": missing exact completion")
    run.steps[name]["marker"] = marker
    print(name, marker)
    return log


def simulate(run, args):
    ver = COMMON["simulation_tools"](run, args)
    run.track((DRIVER, BENCH, SCENARIOS, TIMING, NATIVE, *STOCK_VERIFY, COMMON["STOCK"], *COMMON["FEED"]))
    for leaf, enabled, feature, diagnostic in PARAMETERS:
        run.lint(ver, leaf, enabled)
        log = run.command("active-" + feature, [ver, "--lint-only", "-Wall", "--language", "1800-2012",
                          "--assert", "-DASSERTIONS", "--top-module", leaf.stem,
                          f"-G{enabled}=1'b1", f"-G{feature}=1'b1", leaf])
        require("VerilationReport" in log.replace(" ", "") and not re.search(r"^%(?:Warning|Error|Fatal)", log, re.M),
                feature + ": active assertion lint")
        label = "invalid-" + feature
        binary = run.out / (label + ".vvp")
        run.command(label + "-build", [run.iverilog, "-g2012", "-s", leaf.stem,
                    f"-P{leaf.stem}.{feature}=1", "-o", binary, leaf])
        log = run.command(label, [run.vvp, binary], expect=1)
        require(log.count("FATAL:") == 1 and diagnostic in log and "PASS" not in log, label + ": wrong refusal")

    def sources(stock, observer=OWNER, closer=CLOSE):
        real = ("-DP246_REAL_SOURCE", COMMON["STOCK"], *COMMON["FEED"]) if stock else ()
        return ["-I" + str(DV), "-DP248_SOURCE_ERROR", *real, observer, closer, DRIVER, BENCH]

    def build(label, source):
        binary = run.out / (label + ".vvp")
        run.command(label + "-build", [run.iverilog, "-g2012", "-s", BENCH.stem, "-o", binary, *source])
        return [run.vvp, binary]

    result(run, "controls", build("controls", sources(False)), SYNTHETIC)
    result(run, "stock", build("stock", sources(True)), STOCK)
    # Reject early handoff, payment on VALID alone and a stale outcome
    # at the last native payment. Keep each private verification copy.
    for label, leaf, original, replacement, reason in (
        ("too-early", OWNER, "if (&quiet_q) begin", "if (quiet_q == 6'd62) begin",
         "source permission appeared before 64 quiet edges"),
        ("unstable", CLOSE, "wire error_pay = error_rsp_valid && error_rsp_ready === 1'b1;",
         "wire error_pay = error_rsp_valid;", "held error receipt changed before READY"),
        ("stale-snapshot", CLOSE, "&& !fault_active && !error_incident ? OK : PROTOCOL;",
         "&& !fault_active ? OK : PROTOCOL;", "held error result lost the original status or invented a release"),
    ):
        body = leaf.read_text()
        require(body.count(original) == 1, label + ": unexpected mutation site")
        path = run.out / (label + "-" + leaf.name)
        path.write_text(body.replace(original, replacement))
        source = sources(True, observer=path) if leaf == OWNER else sources(True, closer=path)
        log = run.command(label, build(label, source), expect=1)
        require(log.count("FATAL:") == 1 and reason in log and "PASS" not in log, label + ": wrong diagnosis")
        run.steps[label].update(altered_rtl_sha256=sha(path), marker=reason)
        print(label, "rejected", reason)
    result(run, "restored", build("restored", sources(True)), STOCK)

    flags = "OBJCACHE= CXX=/usr/bin/g++ LINK=/usr/bin/g++ OPT_FAST=-O0 OPT_SLOW=-O0 VM_PARALLEL_BUILDS=0"
    # Keep the original simulator comparison. Separately replace the
    # scripted C3 with a real verifier, a third stock window and a P239
    # readback owner. Both profiles must pass all original stock cases.
    for prefix, extra in (("", ()), ("row-", ("-DP248_REAL_VERIFY", *STOCK_VERIFY))):
        obj = run.out / (prefix + "obj")
        build_name, label = prefix + "native-build", prefix + "assertions"
        log = run.command(build_name, [ver, "--binary", "-j", "1", "-MAKEFLAGS", flags,
                          "--timing", "--assert", "-DASSERTIONS", "--language", "1800-2012",
                          "--top-module", BENCH.stem, "--Mdir", obj, *extra, *sources(True)], timeout=180)
        require(not re.search(r"^%(?:Warning|Error|Fatal)", log, re.M), "unexpected native diagnostics")
        binary = obj / ("V" + BENCH.stem)
        require(binary.read_bytes()[:4] == b"\x7fELF", "missing assertion executable")
        run.steps[build_name]["elf_sha256"] = sha(binary)
        log = result(run, label, [binary], STOCK)
        if extra:
            require(log.splitlines().count(ROW) == 1, "missing paid result-row and native C3 checks")
            run.steps[label]["row_marker"] = ROW
            print(label, ROW)
            for seed, count in zip(PRIOR["SEEDS"], TIMING_CHECKS, strict=True):
                marker = f"SECOND_SOURCE_ERROR_TIMING_PASS seed={seed} cases=9 checks={count}"
                trace = result(run, f"row-seed-{seed}", [binary, f"+TIMING_SEED={seed}"], marker)
                require(trace.splitlines().count(ROW) == trace.splitlines().count(STOCK) == 1
                        and trace.count("SECOND_SOURCE_ERROR_TIMING_PASS") == 1,
                        f"incorrect native test inventory at seed {seed}")


def formal(run, args):
    profiles = [(leaf.stem, leaf, f"-G {enabled}=1 -G {feature}=1 ") for leaf, enabled, feature, _ in PARAMETERS]
    PRIOR["bounded_proof"](run, args, (OWNER, CLOSE, DRIVER, FORMAL), profiles, DEPTH, PROPERTIES, COVERS, set(),
                           packed_state=False)
    print(f"Z3 depth {DEPTH}, {len(PROPERTIES)} assertions, {len(COVERS)} covers, fixed prefix and variable stalls")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--formal", action="store_true", help="run bounded checks and synthesis")
    for exe in ("iverilog", "vvp", "verilator", "yosys", "z3"):
        parser.add_argument("--" + exe, default=exe)

    def check(run, args):
        run.track((BASE,))
        (formal if args.formal else simulate)(run, args)

    return COMMON["run_suite"](parser, "Second source error revoke", HERE, check)


if __name__ == "__main__":
    sys.exit(main())
