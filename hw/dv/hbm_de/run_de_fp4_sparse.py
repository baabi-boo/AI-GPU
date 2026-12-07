#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the independent AF4S sparse MXFP4 decoder. Not a Bitcomp test."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TOP = "VX_de_fp4_sparse"
RTL = ROOT / "hw" / "rtl" / "de" / f"{TOP}.sv"
DOC = RTL.parent / "FP4_SPARSE_V1.md"
BENCH = HERE / "tb_de_fp4_sparse.cpp"
FIXTURES = HERE / "de_fp4_vectors.py"
FIELDS = ("checks", "jobs", "valid_jobs", "failed_jobs", "checked_blocks", "bytes_consumed",
          "block_stalls", "response_stalls", "reset_aborts", "cycles")
COUNTERS = re.compile(r"PASS de_fp4_sparse" + "".join(fr" {field}=([1-9][0-9]*)" for field in FIELDS))
COUNTER_BEARING = re.compile(
    r"\b(?:PASS|FAIL)\s+de_fp4_sparse\b|\b(?:" + "|".join(FIELDS) + r")\s*="
    r"|\b(?:CHECKS_(?:PASSED|FAILED)|SVA_FAILURES)\b",
    flags=re.IGNORECASE,
)
# Intentional fixture and cycle coverage anchors for the fixed seeded corpus
# with this bench. A different corpus or schedule needs a new reviewed receipt.
EXPECTED_COUNTS = dict(zip(FIELDS, (182922, 93, 70, 23, 2055, 14547, 4105, 465, 2, 44978)))
MUTATIONS = {
    "drop_sparse_sign": (
        "block_weights[4*weight_index +: 4] <= pending_values[3:0];",
        "block_weights[4*weight_index +: 4] <= {1'b0, pending_values[2:0]};",
        "gold_sparse_signed_zero: weight payload mismatch",
    ),
    "ignore_odd_padding": (
        "if (literals_left == 1 && in_data[7:4] != 0) begin",
        "if (literals_left == 1 && in_data[7:4] != 0 && pending_nibbles != 0) begin",
        "bad_sparse_odd_padding: unexpected output block",
    ),
    "disable_block_bound": (
        "req_blocks != 0 && requested_blocks <= 32'(MAX_BLOCKS) &&",
        "req_blocks != 0 &&",
        "descriptor_above_max_blocks: invalid descriptor admitted a byte",
    ),
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def find_executable(program):
    path = shutil.which(program)
    if not path:
        raise RuntimeError(f"executable not found: {program}")
    return str(Path(path).absolute())


def read_counts(sim):
    candidates = [line for line in sim.splitlines() if COUNTER_BEARING.search(line)]
    match = COUNTERS.fullmatch(candidates[0]) if len(candidates) == 1 else None
    if not match:
        raise RuntimeError("missing or contradictory AF4S counter record")
    result = dict(zip(FIELDS, map(int, match.groups())))
    if result != EXPECTED_COUNTS:
        mismatches = [name for name in FIELDS if result[name] != EXPECTED_COUNTS[name]]
        raise RuntimeError("AF4S deterministic counter mismatch: " + ", ".join(mismatches))
    return result


def verify_counter_parser():
    def record(data):
        return "PASS de_fp4_sparse" + "".join(f" {name}={data[name]}" for name in FIELDS)

    good = record(EXPECTED_COUNTS)
    if read_counts(good) != EXPECTED_COUNTS:
        raise RuntimeError("valid deterministic AF4S record was rejected")
    invalid = {
        "missing": "no AF4S result",
        "duplicate": good + "\n" + good,
        "contradictory_extra": good + "\n" + record({**EXPECTED_COUNTS, "reset_aborts": 3}),
        "malformed_extra": good + "\n CHECKS==unknown",
        "generic_checks_failed": good + "\nCHECKS_FAILED=1",
        "generic_sva_failures": good + "\nSVA_FAILURES=1",
        "generic_malformed": good + "\nsva_failures : unknown",
        "generic_extra_check_count": good + "\nCHECKS_PASSED=182922",
        "impossible_totals": record({**EXPECTED_COUNTS, "checks": 1, "cycles": 1}),
        "dropped_jobs": record({**EXPECTED_COUNTS, "jobs": 1}),
        "numeric_junk": good.replace("valid_jobs=70", "valid_jobs=70x"),
    }
    for label, candidate in invalid.items():
        try:
            read_counts(candidate)
        except RuntimeError:
            pass
        else:
            raise RuntimeError(f"counter self-test wrongly accepted {label}")
    return sorted(invalid)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", required=True, type=Path, help="empty directory outside source checkout")
    ap.add_argument("--verilator", default=os.environ.get("VERILATOR_BIN", "verilator"))
    ap.add_argument("--yosys", help="optional Yosys for generic synthesis/check")
    ap.add_argument("--negative", action="store_true", help="exercise live sign/odd-padding/descriptor-bound mutants")
    args = ap.parse_args()

    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT):
        ap.error("--out-dir must be outside source checkout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        ap.error("--out-dir must be empty")
    verilator = find_executable(args.verilator)
    env = dict(os.environ)
    for name in ("VERILATOR_BIN", "MAKEFLAGS"):
        env.pop(name, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    steps = {}
    sources = [RTL, DOC, BENCH, FIXTURES, Path(__file__).resolve()]
    source_hashes = {str(path.relative_to(ROOT)): digest(path) for path in sources}
    general = [verilator, "--assert", "-DASSERTIONS", "-Wall", "--top-module", TOP]
    vector_file = out / "vectors.txt"

    def command(name, argv, expected=None):
        argv = [str(part) for part in argv]
        log = out / f"{name}.log"
        with log.open("w", encoding="utf-8") as f:
            result = subprocess.run(argv, cwd=out, env=env, stdout=f, stderr=subprocess.STDOUT,
                                    check=False, timeout=180)
        stdout = log.read_text(encoding="utf-8", errors="replace")
        if expected is None:
            if result.returncode != 0:
                raise RuntimeError(f"{name} exited with status {result.returncode}; see {log}")
        elif result.returncode == 0 or expected not in stdout:
            raise RuntimeError(f"{name} failed to witness {expected!r}; see {log}")
        if name in ("build_baseline", "lint") and re.search(r"%(?:Warning|Error|Fatal)\b", stdout):
            raise RuntimeError(f"strict baseline emitted a diagnostic; see {log}")
        steps[name] = {"argv": argv, "returncode": result.returncode, "log_sha256": digest(log)}
        return stdout

    def simulate(label, source, expected=None):
        binary = out / f"sim_{label}"
        command(f"build_{label}", [*general, "--cc", "--exe", "--build",
                                    "--Mdir", out / f"obj_{label}", "-j", "1",
                                    "-MAKEFLAGS", "OBJCACHE=", "-o", binary, source, BENCH])
        return command(f"sim_{label}", [binary, vector_file], expected), digest(binary)

    receipt_controls = verify_counter_parser()
    version = command("verilator", [verilator, "--version"]).strip()
    command("fixtures", [sys.executable, FIXTURES, vector_file])
    command("lint", [*general, "--lint-only", RTL])
    sim, binary_digest = simulate("baseline", RTL)
    receipt = {
        "schema": 1,
        "scope": "Project-native AF4S weight block leaf; existing raw DE selectors untouched; not Bitcomp",
        "rtl_inputs_sha256": source_hashes,
        "verilator": version,
        "golden_corpus_sha256": digest(vector_file),
        "binary_sha256": binary_digest,
        "counts": read_counts(sim),
        "rejected_counter_controls": receipt_controls,
        "steps": steps,
    }
    if args.yosys:
        yosys = find_executable(args.yosys)
        receipt["yosys"] = command("yosys", [yosys, "-V"]).strip()
        synth = command("synthesis", [yosys, "-Q", "-T", "-p",
            f'read_verilog -sv -DSYNTHESIS "{RTL}"; hierarchy -check -top {TOP}; '
            f"synth -top {TOP}; check -assert; stat"])
        if "Found and reported 0 problems." not in synth:
            raise RuntimeError("missing generic synthesis check result")
        receipt["generic_synthesis"] = "PASS"

    if args.negative:
        results = {}
        code = RTL.read_text(encoding="utf-8")
        for label, (before, after, expected) in MUTATIONS.items():
            if code.count(before) != 1:
                raise RuntimeError(f"ambiguous AF4S mutation anchor for {label}")
            directory = out / label
            directory.mkdir()
            source = directory / RTL.name
            source.write_text(code.replace(before, after), encoding="utf-8")
            _, binary = simulate(label, source, expected=expected)
            results[label] = {"status": "EXPECTED_FAILURE", "expected_detail": expected,
                              "rtl_sha256": digest(source), "binary_sha256": binary}
        receipt["mutations"] = results

    if source_hashes != {str(path.relative_to(ROOT)): digest(path) for path in sources}:
        raise RuntimeError("AF4S input changed mid-run; discard provisional evidence")
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(sim.rstrip())
    print(f"AF4S evidence: {out / 'summary.json'}")


if __name__ == "__main__":
    main()
