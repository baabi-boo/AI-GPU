#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run the opt-in, single-pseudo-channel HBM codeword memory verification."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
from run_w16_a import ROOT, VERILATOR_DIAGNOSTIC, executable, run, select_slang, sha256

TOP = "VX_hbm3e_codeword_channel"
HBM = Path("hw/rtl/hbm3e")
DV = Path("hw/dv/hbm_de")
ADAPTER = HBM / f"{TOP}.sv"
BENCH = DV / "tb_hbm3e_codeword_channel.cpp"
SCHEDULER = HBM / "VX_hbm3e_scheduler.sv"
PORT = HBM / "VX_hbm3e_codeword_port.sv"
LEAVES = {0: HBM / "VX_hbm3e_secded.sv", 1: HBM / "VX_hbm3e_symbol_ecc.sv"}
SOURCES = (ADAPTER, BENCH, HBM / "CODEWORD_CHANNEL.md", SCHEDULER, PORT, *LEAVES.values(),
           DV / "run_w16_a.py", DV / "run_hbm3e_codeword_channel.py")
FIELDS = ("format", "checks", "requests", "responses", "reads", "writes", "read_acks", "write_acks",
          "stored_beats", "corrected", "failed", "command_holds", "response_holds", "blocked_offers",
          "withheld_acks", "same_cycle", "bad_echoes", "refreshes", "reset_cancels", "cycles")
CASES = {
    "default_secded": (0, 2480, 16, 15, 9, 5, 8, 5, 4, 1, 7, 406, 71, 11, 46, 3, 4, 19, 1, 1189),
    "explicit_symbol": (1, 3048, 16, 15, 9, 5, 8, 5, 4, 1, 7, 406, 71, 11, 46, 3, 4, 30, 1, 1693),
}
MARKER = re.compile(r"\b(?:PASS|FAIL|CHECKS_(?:PASSED|FAILED)|SVA_FAILURES)\b|\b(?:"
                    + "|".join(FIELDS) + r")\s*=", re.IGNORECASE)
MUTANTS = (
    ("early_write_retirement", "state_q <= WAIT_CPL;", "state_q <= write_q ? RESULT : WAIT_CPL;",
     "command handshake was not separated from acknowledgment"),
    ("premature_echo_accept", "(state_q == WAIT_CPL || (state_q == WAIT_CAS && cas_fire))",
     "(state_q == WAIT_CPL || state_q == WAIT_CAS)",
     "unexpected media completion did not set sticky diagnostics"),
)


def canonical(name):
    return "PASS hbm3e_codeword_channel" + "".join(f" {key}={n}" for key, n in zip(FIELDS, CASES[name]))


def parse(name, output):
    if [line for line in output.splitlines() if MARKER.search(line)] != [canonical(name)]:
        raise RuntimeError(f"{name}: missing or contradictory strict scoreboard record")
    return dict(zip(FIELDS, CASES[name]))


def verify_parser():
    good = canonical("default_secded")
    parse("default_secded", good)
    controls = ("", canonical("explicit_symbol"), good + "\n" + good, good + "\nFAIL other",
                good + "\nCHECKS_FAILED=1", good + "\nsva_failures=1",
                good.replace("read_acks=8", "read_acks=0"), good + "\nstored_beats==broken")
    for bad in controls:
        try:
            parse("default_secded", bad)
        except RuntimeError:
            continue
        raise RuntimeError("record parser accepted a negative control")
    return len(controls)


def verify(args, output, env, receipt):
    verilator, yosys = executable(args.verilator), executable(args.yosys)
    sources = {str(path): sha256(ROOT / path) for path in SOURCES}
    receipt["source_sha256"] = sources
    receipt["rejected_parser_controls"] = verify_parser()

    def step(label, argv, *, cwd=output, strict=False):
        argv = [str(word) for word in argv]
        log = output / (label + ".log")
        report = run(argv, log, cwd=cwd, env=env, timeout=args.timeout)
        if strict and VERILATOR_DIAGNOSTIC.search(report):
            raise RuntimeError(f"unexpected simulator diagnostics in {log.name}")
        receipt["steps"][label] = {"argv": argv, "log_sha256": sha256(log)}
        return report

    def common(mode, rtl):
        # Default case does not override the format, and neither case even
        # provides the other leaf to the elaborator.
        selection = ["-GECC_FORMAT=1"] if mode else []
        return [verilator, "-Wall", "--assert", "-DASSERTIONS", "--top-module", TOP,
                *selection, ROOT / LEAVES[mode], ROOT / PORT, ROOT / SCHEDULER, rtl]

    def build(label, mode, rtl):
        obj = output / (label + ".obj")
        step("build_" + label, [*common(mode, rtl), "--cc", "--exe", "--build", "-j", "1", "--Mdir",
             obj, "-MAKEFLAGS", "OBJCACHE=", "-CFLAGS", f"-std=c++20 -DCODEWORD_CHANNEL_FORMAT={mode}",
             ROOT / BENCH], strict=True)
        return obj / ("V" + TOP)

    receipt["verilator_version"] = step("verilator", [verilator, "--version"]).strip()
    if not re.match(r"Verilator 5\.050\b", receipt["verilator_version"]):
        raise RuntimeError("requires project-pinned Verilator 5.050")
    receipt["yosys_version"] = step("yosys", [yosys, "-V"]).strip()
    slang_flags = select_slang(yosys, output, env, receipt, args.timeout)
    for label, counters in CASES.items():
        mode = counters[0]
        step("lint_" + label, [*common(mode, ROOT / ADAPTER), "--lint-only"], strict=True)
        binary = build(label, mode, ROOT / ADAPTER)
        log = step("simulate_" + label, [binary], strict=True)
        counts = parse(label, log)
        selection = "-G ECC_FORMAT=1" if mode else ""
        mapping = step("synthesize_" + label, [yosys, *slang_flags, "-p",
            f"read_slang -D SYNTHESIS --top {TOP} {selection} {LEAVES[mode]} {PORT} {SCHEDULER} {ADAPTER}; "
            f"hierarchy -check -top {TOP}; synth -top {TOP}; check -assert; stat"], cwd=ROOT)
        if not all(record in mapping for record in ("Executing SYNTH pass", "Found and reported 0 problems.", "End of script.")):
            raise RuntimeError(f"{label}: missing complete generic synthesis and final check receipt")
        receipt["cases"][label] = {"counts": counts, "binary_sha256": sha256(binary),
                                  "selected_leaf": str(LEAVES[mode]), "generic_mapped_synthesis": "pass"}

    if args.negative:
        original = (ROOT / ADAPTER).read_text(encoding="utf-8")
        for label, anchor, replacement, detail in MUTANTS:
            if original.count(anchor) != 1:
                raise RuntimeError(f"mutation anchor must be unique for {label}")
            mutant = output / label / ADAPTER.name
            mutant.parent.mkdir()
            mutant.write_text(original.replace(anchor, replacement), encoding="utf-8")
            binary = build(label, 0, mutant)
            log = output / ("simulate_" + label + ".log")
            with log.open("w", encoding="utf-8") as handle:
                status = subprocess.run([binary], cwd=output, env=env, stdout=handle, stderr=subprocess.STDOUT,
                                        timeout=args.timeout, check=False).returncode
            report = log.read_text(encoding="utf-8")
            failures = [line for line in report.splitlines() if line.startswith("FAIL ")]
            if status != 1 or len(failures) != 1 or detail not in failures[0] or re.search(r"^PASS\b", report, re.MULTILINE):
                raise RuntimeError(f"{label}: expected the live model scoreboard to reject the mutant")
            receipt["negative_controls"][label] = {"returncode": status, "expected_detail": detail,
                "rtl_sha256": sha256(mutant), "binary_sha256": sha256(binary),
                "log_sha256": sha256(log)}
    if sources != {str(path): sha256(ROOT / path) for path in SOURCES}:
        raise RuntimeError("source changed during verification; rerun exact inputs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="New or empty directory outside the checkout")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--yosys", default="yosys")
    parser.add_argument("--timeout", type=int, default=180, help="Per-step timeout in seconds")
    parser.add_argument("--negative", action="store_true", help="Run live early-acknowledgment mutants")
    args = parser.parse_args()
    output = args.out_dir.resolve()
    if output.is_relative_to(ROOT) or args.timeout <= 0:
        parser.error("requires an out-of-tree --out-dir and a positive timeout")
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        parser.error("--out-dir is not empty")
    env = {key: value for key, value in os.environ.items() if key not in ("VERILATOR_BIN", "MAKEFLAGS")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    receipt = {"schema_version": 1, "scope": "Opt-in single pseudo-channel and modeled encoded storage only",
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
    print(f"HBM codeword channel {receipt['outcome'].upper()}: {path}")
    return 0 if receipt["outcome"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
