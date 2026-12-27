#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reproduce the opt-in AF4S-to-private-plane RTL qualification."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
from run_w16_a import ROOT, VERILATOR_DIAGNOSTIC, executable, run, select_slang, sha256

TOP = "VX_de_fp4_plane_store"
RTL = Path("hw/rtl/de")
DV = Path("hw/dv/hbm_de")
DECODER = RTL / "VX_de_fp4_sparse.sv"
ADAPTER = RTL / f"{TOP}.sv"
BENCH = DV / "tb_de_fp4_plane_store.cpp"
VECTORS = DV / "de_fp4_vectors.py"
SOURCES = (
    DECODER, ADAPTER, BENCH, VECTORS, RTL / "FP4_SPARSE_V1.md", RTL / "FP4_PLANE_STORE.md",
    DV / "run_w16_a.py", DV / "run_de_fp4_plane_store.py",
)
EXPECTED = {
    "checks": 234250, "jobs": 105, "successful": 75, "unsuccessful": 30, "blocks": 2063,
    "bytes_consumed": 14833, "weight_stalls": 2475, "scale_stalls": 10546, "weight_ahead": 1489,
    "scale_ahead": 45, "ack_wait": 2069, "zero_latency": 1336, "response_stalls": 525,
    "reset_aborts": 1, "cycles": 55044,
}
RESULT_BEARING = re.compile(
    r"\b(?:PASS|FAIL|CHECKS_(?:PASSED|FAILED)|SVA_FAILURES)\b"
    r"|\b(?:" + "|".join(EXPECTED) + r")\s*=", re.IGNORECASE
)
RESULT_LINE = "PASS de_fp4_plane_store" + "".join(f" {name}={value}" for name, value in EXPECTED.items())
MUTATIONS = {
    "reply_before_destination": (
        "if (decode_finished && !block_pending) begin",
        "if (decode_finished && (!block_pending || (weight_issued && scale_issued))) begin",
        "result published before terminal staging completion",
    ),
    "flip_scale_high_bit": (
        "scale_wr_data <= decoder_scale;", "scale_wr_data <= decoder_scale ^ 8'h80;",
        "opaque scale byte mismatch",
    ),
}


def check_result(stdout):
    rows = [line for line in stdout.splitlines() if RESULT_BEARING.search(line)]
    if rows != [RESULT_LINE]:
        raise RuntimeError("missing, malformed, contradictory or unexpected FP4 plane result")
    return dict(EXPECTED)


def validate_parser():
    check_result(RESULT_LINE)
    invalid = (
        "", RESULT_LINE + "\n" + RESULT_LINE, RESULT_LINE + "\nFAIL other",
        RESULT_LINE + "\nweight_stalls==bad", RESULT_LINE.replace("jobs=105", "jobs=0"),
        RESULT_LINE + "\nCHECKS_FAILED=1", RESULT_LINE + "\nsummary: sva_failures=2",
        RESULT_LINE + "\nCHECKS_FAILED==broken",
        RESULT_LINE + "\nCHECKS_PASSED=234250 CHECKS_FAILED=0 SVA_FAILURES=0",
    )
    for case in invalid:
        try:
            check_result(case)
        except RuntimeError:
            continue
        raise RuntimeError("negative result parser control falsely passed")
    return len(invalid)


def verify(args, out, env, receipt):
    verilator, yosys = executable(args.verilator), executable(args.yosys)
    hashes = {str(path): sha256(ROOT / path) for path in SOURCES}
    receipt["source_sha256"] = hashes
    receipt["rejected_parser_controls"] = validate_parser()
    common = [verilator, "--assert", "-DASSERTIONS", "-Wall", "--top-module", TOP]
    vector_file = out / "vectors.txt"
    steps = receipt["steps"]

    def step(name, argv, *, cwd=out, no_verilator_diagnostics=False):
        argv = [str(value) for value in argv]
        log = out / f"{name}.log"
        stdout = run(argv, log, cwd=cwd, env=env, timeout=args.timeout)
        if no_verilator_diagnostics and VERILATOR_DIAGNOSTIC.search(stdout):
            raise RuntimeError(f"{log.name} has a Verilator diagnostic")
        steps[name] = {"argv": argv, "log_sha256": sha256(log)}
        return stdout

    def build(name, adapter):
        path = out / f"{name}.obj"
        step(f"build_{name}", [*common, "--cc", "--exe", "--build", "-j", "1", "--Mdir", path,
             "-MAKEFLAGS", "OBJCACHE=", "-CFLAGS", "-std=c++20", ROOT / DECODER, adapter, ROOT / BENCH],
             no_verilator_diagnostics=True)
        return path / f"V{TOP}"

    receipt["verilator_version"] = step("verilator", [verilator, "--version"]).strip()
    if not re.match(r"Verilator 5\.050\b", receipt["verilator_version"]):
        raise RuntimeError("FP4 plane receipts require project-pinned Verilator 5.050")
    receipt["yosys_version"] = step("yosys", [yosys, "-V"]).strip()
    slang_flags = select_slang(yosys, out, env, receipt, args.timeout)
    step("fixtures", [sys.executable, ROOT / VECTORS, vector_file])
    receipt["corpus_sha256"] = sha256(vector_file)
    step("lint", [*common, "--lint-only", ROOT / DECODER, ROOT / ADAPTER], no_verilator_diagnostics=True)
    step("lint_small_aperture", [*common, "--lint-only", "-GADDR_BITS=11", "-GMAX_BLOCKS=31",
         ROOT / DECODER, ROOT / ADAPTER], no_verilator_diagnostics=True)
    binary = build("reference", ROOT / ADAPTER)
    receipt["binary_sha256"] = sha256(binary)
    stdout = step("simulate", [binary, vector_file], no_verilator_diagnostics=True)
    receipt["counts"] = check_result(stdout)

    synth = step("mapped_synth", [yosys, *slang_flags, "-p",
        f"read_slang -D SYNTHESIS --top {TOP} {DECODER} {ADAPTER}; hierarchy -check -top {TOP}; "
        f"synth -top {TOP}; check -assert; stat"], cwd=ROOT)
    if not all(result in synth for result in ("Executing SYNTH pass", "Found and reported 0 problems.", "End of script.")):
        raise RuntimeError("missing mapped synth/check result")
    receipt["generic_mapped_synthesis"] = "pass"

    if args.negative:
        source = (ROOT / ADAPTER).read_text(encoding="utf-8")
        mutants = receipt["live_negative_controls"] = {}
        for name, (before, after, expected) in MUTATIONS.items():
            if source.count(before) != 1:
                raise RuntimeError(f"ambiguous mutation anchor for {name}")
            directory = out / name
            directory.mkdir()
            temporary = directory / ADAPTER.name
            temporary.write_text(source.replace(before, after), encoding="utf-8")
            mutated = build(name, temporary)
            log = out / f"simulate_{name}.log"
            with log.open("w", encoding="utf-8") as f:
                rc = subprocess.run([mutated, vector_file], cwd=out, env=env, stdout=f,
                                    stderr=subprocess.STDOUT, timeout=args.timeout, check=False).returncode
            transcript = log.read_text(encoding="utf-8")
            if rc == 0 or expected not in transcript or re.search(r"^PASS\b", transcript, re.MULTILINE):
                raise RuntimeError(f"{name} did not trigger the expected exact scoreboard failure")
            mutants[name] = {"returncode": rc, "expected_detail": expected, "rtl_sha256": sha256(temporary),
                             "binary_sha256": sha256(mutated), "log_sha256": sha256(log)}

    if hashes != {str(path): sha256(ROOT / path) for path in SOURCES}:
        raise RuntimeError("input changed during exact FP4 plane verification")
    return stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="Empty directory outside the source checkout")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--yosys", default="yosys")
    parser.add_argument("--timeout", type=int, default=180, help="Per-step time bound in seconds")
    parser.add_argument("--negative", action="store_true", help="Also verify two live adapter fault mutations")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT) or args.timeout <= 0:
        parser.error("--out-dir must be outside checkout and --timeout positive")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    env = {key: value for key, value in os.environ.items() if key not in ("VERILATOR_BIN", "MAKEFLAGS")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    receipt = {"schema_version": 1, "scope": "AF4S to two modeled private staging destinations; no TCU/SoC",
               "assertions_enabled": True, "steps": {}}
    try:
        stdout = verify(args, out, env, receipt)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure=str(error))
        print(error, file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
        print(stdout.rstrip())
    path = out / "summary.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"FP4 plane store {receipt['outcome'].upper()}: {path}")
    return 0 if receipt["outcome"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
