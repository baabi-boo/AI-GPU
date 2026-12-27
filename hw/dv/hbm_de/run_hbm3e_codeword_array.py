#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the opt-in two-channel array with two actual codeword paths."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
from run_w16_a import ROOT, VERILATOR_DIAGNOSTIC, executable, run, select_slang, sha256

TOP = "VX_hbm3e_codeword_array"
HBM = Path("hw/rtl/hbm3e")
DV = Path("hw/dv/hbm_de")
ARRAY = HBM / f"{TOP}.sv"
BENCH = DV / "tb_hbm3e_codeword_array.cpp"
CORE = tuple(HBM / f"VX_hbm3e_{part}.sv" for part in ("scheduler", "codeword_port", "codeword_channel"))
LEAVES = {0: HBM / "VX_hbm3e_secded.sv", 1: HBM / "VX_hbm3e_symbol_ecc.sv"}
SOURCES = (ARRAY, BENCH, HBM / "CODEWORD_ARRAY.md", *CORE, *LEAVES.values(),
           DV / "run_w16_a.py", DV / "run_hbm3e_codeword_array.py")
FIELDS = ("format", "checks", "requests", "responses", "reset_cancels", "reads_0", "reads_1", "commits_0",
          "commits_1", "corrected", "failed", "cmd_holds_0", "result_holds", "duplicate_blocked",
          "peer_progress", "collisions", "dual_replies", "priority_0", "priority_1", "refresh_0", "refresh_1", "cycles")
CASES = {
    "default_secded": (0, 619, 15, 13, 2, 6, 7, 1, 1, 1, 1, 37, 72, 13, 1, 2, 4, 2, 1, 14, 14, 679),
    "explicit_symbol": (1, 717, 15, 13, 2, 6, 7, 1, 1, 1, 1, 107, 72, 13, 1, 2, 4, 2, 1, 21, 21, 1056),
}
MARKER = re.compile(r"\b(?:PASS|FAIL|CHECKS_(?:PASSED|FAILED)|SVA_FAILURES)\b|\b(?:"
                    + "|".join(FIELDS) + r")\s*=", re.IGNORECASE)
MUTANTS = (
    ("fixed_priority", "next_channel_q <= !rsp_channel;", "next_channel_q <= 1'b0;",
     "round-robin priority did not rotate on tied completions"),
    ("late_preference_preempts", "wire rsp_channel = hold_q ? held_channel_q",
     "wire rsp_channel = hold_q ? (ch_rsp_valid[next_channel_q] ? next_channel_q : held_channel_q)",
     "host result lost lane/tag or direction"),
    ("admit_duplicate", "&& storage_format != 2'd3 && !duplicate_tag;",
     "&& storage_format != 2'd3;", "duplicate live host tag accepted on free peer lane"),
)


def canonical(case):
    return "PASS hbm3e_codeword_array" + "".join(f" {key}={n}" for key, n in zip(FIELDS, CASES[case]))


def parse(case, output):
    if [line for line in output.splitlines() if MARKER.search(line)] != [canonical(case)]:
        raise RuntimeError(f"{case}: missing or contradictory strict array model record")
    return dict(zip(FIELDS, CASES[case]))


def verify_parser():
    good = canonical("default_secded")
    parse("default_secded", good)
    controls = ("", canonical("explicit_symbol"), good + "\n" + good,
                good + "\nFAIL other", good + "\nCHECKS_FAILED=1", good + "\nsva_failures=1",
                good.replace("peer_progress=1", "peer_progress=0"), good + "\npriority_1==broken")
    for bad in controls:
        try:
            parse("default_secded", bad)
        except RuntimeError:
            continue
        raise RuntimeError("array record parser accepted a negative control")
    return len(controls)


def verify(args, output, env, receipt):
    verilator, yosys = executable(args.verilator), executable(args.yosys)
    sources = {str(path): sha256(ROOT / path) for path in SOURCES}
    receipt["source_sha256"] = sources
    receipt["rejected_parser_controls"] = verify_parser()

    def step(label, arguments, *, cwd=output, strict=False):
        argv = [str(word) for word in arguments]
        log = output / f"{label}.log"
        report = run(argv, log, cwd=cwd, env=env, timeout=args.timeout)
        if strict and VERILATOR_DIAGNOSTIC.search(report):
            raise RuntimeError(f"unexpected simulator diagnostics in {log.name}")
        receipt["steps"][label] = {"argv": argv, "log_sha256": sha256(log)}
        return report

    def common(mode, array):
        return [verilator, "-Wall", "--assert", "-DASSERTIONS", "--top-module", TOP,
                *(["-GECC_FORMAT=1"] if mode else []),
                ROOT / LEAVES[mode], *(ROOT / source for source in CORE), array]

    def build(label, mode, array):
        obj = output / (label + ".obj")
        step("build_" + label, [*common(mode, array), "--cc", "--exe", "--build", "-j", "1", "--Mdir",
             obj, "-MAKEFLAGS", "OBJCACHE=", "-CFLAGS", f"-std=c++20 -DCODEWORD_ARRAY_FORMAT={mode}",
             ROOT / BENCH], strict=True)
        return obj / ("V" + TOP)

    receipt["verilator_version"] = step("verilator", [verilator, "--version"]).strip()
    if not re.match(r"Verilator 5\.050\b", receipt["verilator_version"]):
        raise RuntimeError("requires project-pinned Verilator 5.050")
    receipt["yosys_version"] = step("yosys", [yosys, "-V"]).strip()
    slang_flags = select_slang(yosys, output, env, receipt, args.timeout)
    for label, counters in CASES.items():
        mode = counters[0]
        step("lint_" + label, [*common(mode, ROOT / ARRAY), "--lint-only"], strict=True)
        binary = build(label, mode, ROOT / ARRAY)
        counts = parse(label, step("simulate_" + label, [binary], strict=True))
        selection = "-G ECC_FORMAT=1" if mode else ""
        core_files = " ".join(str(source) for source in CORE)
        mapping = step("synthesize_" + label, [yosys, *slang_flags, "-p",
            f"read_slang -D SYNTHESIS --top {TOP} {selection} {LEAVES[mode]} {core_files} {ARRAY}; "
            f"hierarchy -check -top {TOP}; synth -top {TOP}; check -assert; stat"], cwd=ROOT)
        if not all(record in mapping for record in ("Executing SYNTH pass", "Found and reported 0 problems.", "End of script.")):
            raise RuntimeError(f"{label}: missing complete mapped synthesis and check result")
        receipt["cases"][label] = {"counts": counts, "binary_sha256": sha256(binary),
                                  "selected_leaf": str(LEAVES[mode]), "generic_mapped_synthesis": "pass"}

    if args.negative:
        original = (ROOT / ARRAY).read_text(encoding="utf-8")
        for label, anchor, replacement, detail in MUTANTS:
            if original.count(anchor) != 1:
                raise RuntimeError(f"mutation anchor must be unique for {label}")
            mutant = output / label / ARRAY.name
            mutant.parent.mkdir()
            mutant.write_text(original.replace(anchor, replacement), encoding="utf-8")
            binary = build(label, 0, mutant)
            log = output / f"simulate_{label}.log"
            with log.open("w", encoding="utf-8") as stream:
                status = subprocess.run([binary], cwd=output, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                        timeout=args.timeout, check=False).returncode
            report = log.read_text(encoding="utf-8")
            if status != 1 or not re.fullmatch(r"FAIL hbm3e_codeword_array " + re.escape(detail)
                                                + r" cycle=[0-9]+\n", report):
                raise RuntimeError(f"{label}: live model scoreboard did not reject the mutant as expected")
            receipt["negative_controls"][label] = {"returncode": status, "expected_detail": detail,
                "rtl_sha256": sha256(mutant), "binary_sha256": sha256(binary),
                "log_sha256": sha256(log)}
    if sources != {str(path): sha256(ROOT / path) for path in SOURCES}:
        raise RuntimeError("source changed during verification; rerun against stable inputs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="Empty directory outside the checkout")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--yosys", default="yosys")
    parser.add_argument("--timeout", type=int, default=180, help="Per-step timeout in seconds")
    parser.add_argument("--negative", action="store_true", help="Also run live top-level arbitration and tag mutants")
    args = parser.parse_args()
    output = args.out_dir.resolve()
    if output.is_relative_to(ROOT) or args.timeout <= 0:
        parser.error("requires an out-of-tree --out-dir and a positive timeout")
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        parser.error("--out-dir is not empty")
    env = {key: value for key, value in os.environ.items() if key not in ("VERILATOR_BIN", "MAKEFLAGS")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    receipt = {"schema_version": 1, "scope": "Opt-in two-channel codeword array with modeled encoded storage",
               "assertions_enabled": True, "steps": {}, "cases": {}, "negative_controls": {}}
    try:
        verify(args, output, env, receipt)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure=str(error))
        print(error, file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
        for label in CASES:
            print(canonical(label))
    path = output / "summary.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"HBM codeword array {receipt['outcome'].upper()}: {path}")
    return 0 if receipt["outcome"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
