#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the native symbol-oriented ECC leaf, including an optional live mutant."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
TOP = "VX_hbm3e_symbol_ecc"
RTL = ROOT / "hw" / "rtl" / "hbm3e" / f"{TOP}.sv"
BENCH = HERE / "tb_hbm3e_symbol_ecc.cpp"
FIELDS = (
    "checks", "jobs", "golden_data_beats", "exhaustive_single_symbols",
    "two_interleave_locations", "multisyms_rejected", "detect_only_rejected",
    "response_backpressure_cycles", "max_latency", "cycles",
)
COUNTERS = re.compile(r"PASS hbm3e_symbol_ecc" + "".join(fr" {field}=([1-9][0-9]*)" for field in FIELDS))
COUNTER_BEARING = re.compile(
    r"^\s*(?:PASS|FAIL)\b|\b(?:CHECKS_(?:PASSED|FAILED)|SVA_FAILURES)\b|\b(?:"
    + "|".join(FIELDS) + r")\s*=",
    flags=re.IGNORECASE,
)
# The driver is a fixed, cycle-deterministic corpus: 64 oracle beats each
# run three ways, exhaustive locations/magnitudes and two-lane location
# pairs, explicit fail groups, two reset cancellations, and one final
# clean check. These counts attest that exact run, not product throughput.
EXPECTED_COUNTS = dict(zip(FIELDS, (
    2772378, 22016, 64, 18360, 1296, 1445, 720, 15720, 73, 1297313,
)))
MUTATION_EXPECTED = "tb_hbm3e_symbol_ecc: job 21109: fourth syndrome needed to reject false single-symbol alias"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_counters(stdout):
    markers = [line for line in stdout.splitlines() if COUNTER_BEARING.search(line)]
    match = COUNTERS.fullmatch(markers[0]) if len(markers) == 1 else None
    if match is None:
        raise RuntimeError("missing, ambiguous, or malformed symbol ECC checks")
    counts = dict(zip(FIELDS, map(int, match.groups())))
    if counts != EXPECTED_COUNTS:
        mismatches = [field for field in FIELDS if counts[field] != EXPECTED_COUNTS[field]]
        raise RuntimeError("symbol ECC deterministic counter mismatch: " + ", ".join(mismatches))
    return counts


def verify_counter_parser():
    def record(data):
        return "PASS hbm3e_symbol_ecc" + "".join(f" {name}={data[name]}" for name in FIELDS)

    good = record(EXPECTED_COUNTS)
    if parse_counters(good) != EXPECTED_COUNTS:
        raise RuntimeError("valid deterministic ECC counter control was rejected")
    malformed = {
        "missing": "simulation did not report counters",
        "duplicate": good + "\n" + good,
        "contradictory_extra": good + "\n" + record({**EXPECTED_COUNTS, "jobs": 2}),
        "generic_check_failure": good + "\nCHECKS_FAILED=1",
        "generic_sva_failure": "sva_failures=1\n" + good,
        "other_target": good + "\nFAIL different_target",
        "malformed_extra": good + "\n  CHECKS == bad",
        "impossible_totals": record({**EXPECTED_COUNTS, "checks": 1, "jobs": 1, "cycles": 1}),
        "dropped_overlap_cases": record({**EXPECTED_COUNTS, "two_interleave_locations": 1}),
        "impossible_cycle_delta": record({**EXPECTED_COUNTS, "cycles": 1297312}),
        "invalid_fraction": good.replace("max_latency=73", "max_latency=73.1"),
    }
    for name, output in malformed.items():
        try:
            parse_counters(output)
        except RuntimeError:
            pass
        else:
            raise RuntimeError(f"symbol ECC counter control wrongly accepted: {name}")
    return sorted(malformed)


def check_mutation_record(stdout, status):
    if status != 1 or stdout.splitlines() != [MUTATION_EXPECTED]:
        raise RuntimeError("S4-skip mutant did not fail with its exact directed check and status")


def verify_mutation_parser():
    check_mutation_record(MUTATION_EXPECTED + "\n", 1)
    bad = {
        "wrong_job": (MUTATION_EXPECTED.replace("21109", "21110"), 1),
        "wrong_status": (MUTATION_EXPECTED, 2),
        "did_not_fail": (MUTATION_EXPECTED, 0),
        "extra_diagnostic": (MUTATION_EXPECTED + "\nFAIL different_target", 1),
    }
    for name, (stdout, status) in bad.items():
        try:
            check_mutation_record(stdout, status)
        except RuntimeError:
            continue
        raise RuntimeError(f"S4 failure record control was wrongly accepted: {name}")
    return sorted(bad)


def executable(value):
    found = shutil.which(value)
    if not found:
        raise RuntimeError(f"executable not found: {value}")
    return str(Path(found).absolute())


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", required=True, type=Path, help="new or empty external evidence directory")
    ap.add_argument("--verilator", default=os.environ.get("VERILATOR_BIN", "verilator"))
    ap.add_argument("--yosys", help="optional path to Yosys for generic synthesis/check")
    ap.add_argument("--negative", action="store_true", help="require the real S4 alias fixture to catch an S4-skip mutant")
    args = ap.parse_args()

    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        ap.error("--out-dir must be outside the checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        ap.error("--out-dir must be empty")
    verilator = executable(args.verilator)
    common = [verilator, "--assert", "-DASSERTIONS", "-Wall", "--top-module", TOP]
    env = dict(os.environ)
    # Both knobs are controlled explicitly by this runner; Perl Verilator
    # wrappers use VERILATOR_BIN internally and cannot inherit their own path.
    for key in ("VERILATOR_BIN", "MAKEFLAGS"):
        env.pop(key, None)
    sources = [RTL, BENCH, Path(__file__).resolve()]
    hashes = {str(p.relative_to(ROOT)): digest(p) for p in sources}
    traces = {}

    def run(name, command, *, s4_mutation=False):
        argv = [str(part) for part in command]
        log = out / f"{name}.log"
        with log.open("w", encoding="utf-8") as stream:
            result = subprocess.run(argv, cwd=out, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                    timeout=180, check=False)
        stdout = log.read_text(encoding="utf-8", errors="replace")
        if s4_mutation:
            check_mutation_record(stdout, result.returncode)
        elif result.returncode != 0:
            raise RuntimeError(f"{name} exited with {result.returncode}; review {log}")
        if name.startswith(("lint", "build")) and re.search(r"%(?:Error|Fatal|Warning)\b", stdout):
            raise RuntimeError(f"{name} unexpectedly emitted a diagnostic; review {log}")
        traces[name] = {"argv": argv, "returncode": result.returncode, "log_sha256": digest(log)}
        return stdout

    def build_and_run(source, suffix="", *, s4_mutation=False):
        exe = out / f"sim{suffix}"
        small_flags = [] if not suffix else ["-Wno-UNUSEDSIGNAL"]  # deliberately unused S4 guess in mutant only
        run(f"build{suffix}", [*common, *small_flags, "--cc", "--exe", "--build",
                               "--Mdir", out / f"obj{suffix}", "-j", "1", "-MAKEFLAGS", "OBJCACHE=",
                               "-o", exe, source, BENCH])
        return run(f"test{suffix}", [exe], s4_mutation=s4_mutation), digest(exe)

    counter_controls = verify_counter_parser()
    mutation_controls = verify_mutation_parser()
    version = run("verilator", [verilator, "--version"]).strip()
    if not version.startswith("Verilator 5.050 "):
        raise RuntimeError("symbol ECC evidence requires project-pinned Verilator 5.050")
    run("lint", [*common, "--lint-only", RTL])
    sim, binary_hash = build_and_run(RTL)
    receipt = {
        "schema": 1,
        "scope": "Logical two-interleave native symbol ECC leaf only; no HBM device mapping or qualification",
        "verilator": version,
        "source_sha256": hashes,
        "binary_sha256": binary_hash,
        "counts": parse_counters(sim),
        "rejected_counter_controls": counter_controls,
        "rejected_mutation_report_controls": mutation_controls,
        "steps": traces,
    }

    if args.yosys:
        yosys = executable(args.yosys)
        receipt["yosys"] = run("yosys", [yosys, "-V"]).strip()
        smoke = run("synthesis", [yosys, "-Q", "-T", "-p", f'read_verilog -sv -DSYNTHESIS "{RTL}"; '
                                  f"hierarchy -check -top {TOP}; synth -top {TOP}; check -assert; stat"])
        if "Found and reported 0 problems." not in smoke:
            raise RuntimeError("Yosys did not attest a successful check")
        receipt["generic_synthesis"] = "PASS"

    if args.negative:
        source = RTL.read_text(encoding="utf-8")
        anchor = "                                                 && (guess_s4[lane] == accum[lane][3])"
        # S4 remains an independent syndrome check in the original DUT.
        # Substitute only the last locator predicate in an external copy.
        replacement = "                                                 "
        if source.count(anchor) != 1:
            raise RuntimeError("S4 mutation anchor missing or ambiguous")
        mutant = out / RTL.name
        mutant.write_text(source.replace(anchor, replacement), encoding="utf-8")
        _, code_hash = build_and_run(mutant, "_s4_ignored", s4_mutation=True)
        receipt["s4_ignored_mutation"] = {
            "verdict": "EXPECTED_FAILURE", "source_sha256": digest(mutant), "binary_sha256": code_hash,
        }

    if hashes != {str(p.relative_to(ROOT)): digest(p) for p in sources}:
        raise RuntimeError("symbol ECC source changed mid-run")
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(sim.rstrip())
    print(f"Symbol ECC evidence: {out / 'summary.json'}")


if __name__ == "__main__":
    main()
