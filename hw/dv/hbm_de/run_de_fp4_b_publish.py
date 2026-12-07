#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the opt-in AF4S B publish boundary at its five guarded-client ports."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys

sys.dont_write_bytecode = True
from run_w16_a import ROOT, VERILATOR_DIAGNOSTIC, executable, run, sha256

DE = Path("hw/rtl/de")
DXA = Path("hw/rtl/dxa/v2")
HBM = Path("hw/rtl/hbm3e")
DV = Path("hw/dv/hbm_de")
FP4 = Path("sw/libs/aigpu_quant/fp4_sparse")
TOP = "VX_de_fp4_b_publish"
RTL = DE / f"{TOP}.sv"
BENCH = DV / "tb_de_fp4_b_publish.cpp"
STAGE = (DXA / "VX_dxa_v2_de_feed.sv", DXA / "VX_dxa_v2_hbm_read.sv",
         *(DE / f"VX_de_fp4_{name}.sv" for name in ("sparse", "plane_store", "native_stage")))
GUARD = tuple(HBM / f"VX_hbm3e_{name}.sv"
              for name in ("scheduler", "secded", "controller", "beat_guard", "guarded_top"))
HOST = (FP4 / "af4s.cpp", FP4 / "tcu_layout/mxfp4_b_layout.cpp")
INPUTS = (RTL, BENCH, *STAGE, *GUARD, *HOST, FP4 / "af4s.hpp", FP4 / "tcu_layout/mxfp4_b_layout.hpp",
          DE / "FP4_B_PUBLISH.md", DV / "run_de_fp4_b_publish.py", DV / "run_w16_a.py")
FLOOR = 10 << 30
HEADROOM = 256 << 20
ARTIFACT_LIMIT = 128 << 20
FIXED = {"commands": 16, "published": 2, "rejected": 14, "exact_bytes": 1344, "plane_fences": 2,
         "terminal_meta_fences": 1, "wrong_echoes": 2, "blocked_commands": 13}
FIELDS = ("checks", "commands", "published", "rejected", "exact_bytes", "masked_puts", "plane_fences",
          "terminal_meta_fences", "wrong_echoes", "blocked_commands", "held_offer", "held_result", "cycles")
MARKERS = re.compile(r"\b(?:PASS|FAIL|CHECKS_(?:PASSED|FAILED)|SVA_FAILURES)\b|\b(?:"
                     + "|".join(FIELDS) + r")\s*=", re.IGNORECASE)
RESULT = re.compile("PASS de_fp4_b_publish" + "".join(f" {f}=([1-9][0-9]*)" for f in FIELDS))
MUTANT_ANCHOR = "end else if (meta_issued) begin\n                        state_q <= META_WAIT;"
MUTANT_REPLACEMENT = ("end else if (meta_issued) begin\n"
                      "                        state_q <= metadata_tile_q == 2'd3 ? RESPONSE : META_WAIT;")
MUTANT_DETAIL = "published before all terminal guarded plane acknowledgments"


def parse(output):
    rows = [line for line in output.splitlines() if MARKERS.search(line)]
    match = RESULT.fullmatch(rows[0]) if len(rows) == 1 else None
    if match is None:
        raise RuntimeError("modeled B publication emitted an invalid or contradictory record")
    counts = dict(zip(FIELDS, map(int, match.groups())))
    if any(counts[name] != n for name, n in FIXED.items()) or counts["masked_puts"] < 136:
        raise RuntimeError("modeled B publication missed required directed witnesses")
    return counts


def parser_controls():
    good = "PASS de_fp4_b_publish" + "".join(" " + k + "=" + str(FIXED.get(k, 756)) for k in FIELDS)
    parse(good)
    bad = ("", good + "\n" + good, good + "\nFAIL other", good + "\nCHECKS_FAILED=1",
           good + "\nSVA_FAILURES=1", good.replace("published=2", "published=0"), good + "\nmasked_puts==oops")
    for record in bad:
        try:
            parse(record)
        except RuntimeError:
            continue
        raise RuntimeError("publication parser accepted invalid evidence")
    return len(bad)


def occupied_bytes(output):
    total = 0
    for path in output.rglob("*"):
        info = path.lstat()
        if stat.S_ISREG(info.st_mode):
            total += info.st_blocks * 512
    return total


def verify(args, output, env, receipt):
    verilator = executable(args.verilator)
    inputs = {str(p): sha256(ROOT / p) for p in INPUTS}
    receipt["source_sha256"] = inputs
    receipt["rejected_parser_controls"] = parser_controls()

    def step(label, arguments, *, cwd=output, strict=False):
        argv = [str(word) for word in arguments]
        log = output / f"{label}.log"
        report = run(argv, log, cwd=cwd, env=env, timeout=args.timeout)
        if strict and VERILATOR_DIAGNOSTIC.search(report):
            raise RuntimeError(f"{label}: strict simulator diagnostics")
        receipt["steps"][label] = {"argv": argv, "log_sha256": sha256(log)}
        return report

    def budget(label, *, about_to_compile=False):
        available = shutil.disk_usage(output).free
        retained = occupied_bytes(output)
        receipt["storage"][label] = {"raw_available": available, "allocated_artifacts": retained}
        if retained > ARTIFACT_LIMIT or available < FLOOR + (HEADROOM if about_to_compile else 0):
            raise RuntimeError(f"{label}: disk budget violated; no more builds attempted")

    def compiler(label, rtl):
        budget(label + "_before", about_to_compile=True)
        make = executable(args.make)
        obj = output / f"{label}.obj"
        common = [verilator, "-Wall", "--assert", "-DASSERTIONS", "--top-module", TOP]
        step("translate_" + label, [*common, "--cc", "--exe", "--output-split", "0", "--Mdir", obj,
             "-CFLAGS", "-std=c++20 -I" + shlex.quote(str(ROOT / FP4)),
             *(ROOT / p for p in STAGE), rtl, ROOT / BENCH, *(ROOT / p for p in HOST)], strict=True)
        classes = (obj / ("V" + TOP + "_classes.mk")).read_text()
        if not re.search(r"^VM_PARALLEL_BUILDS = 0$", classes, re.MULTILINE):
            raise RuntimeError("generated Makefile did not disable the split-build PCH path")
        step("compile_" + label, [make, "-j1", "-f", "V" + TOP + ".mk", "OBJCACHE="], cwd=obj, strict=True)
        if any(obj.rglob("*.gch")):
            raise RuntimeError("unexpected PCH generated")
        budget(label + "_after")
        return obj / ("V" + TOP)

    receipt["verilator_version"] = step("verilator", [verilator, "--version"]).strip()
    if not re.match(r"Verilator 5\.050\b", receipt["verilator_version"]):
        raise RuntimeError("requires project-pinned Verilator 5.050")
    lint = [verilator, "-Wall", "--assert", "-DASSERTIONS", "--lint-only", "--top-module"]
    step("lint_publisher", [*lint, TOP, *(ROOT / p for p in STAGE), ROOT / RTL], strict=True)
    step("lint_published_five_client_guard", [*lint, "VX_hbm3e_guarded_top", "-GCLIENTS=5",
         "-GCLIENT_TAG_BITS=8", "-GNATIVE_TAG_BITS=8", *(ROOT / p for p in GUARD)], strict=True)
    if not args.lint_only:
        baseline = compiler("functional", ROOT / RTL)
        stdout = step("simulate", [baseline], strict=True)
        receipt["functional"] = {"counts": parse(stdout), "binary_sha256": sha256(baseline)}
        if args.negative:
            original = (ROOT / RTL).read_text()
            if original.count(MUTANT_ANCHOR) != 1:
                raise RuntimeError("timing mutation did not uniquely target final put ingress")
            mutated = output / "early_metadata_ingress" / RTL.name
            mutated.parent.mkdir()
            mutated.write_text(original.replace(MUTANT_ANCHOR, MUTANT_REPLACEMENT))
            binary = compiler("early_metadata_ingress", mutated)
            log = output / "simulate_early_metadata_ingress.log"
            with log.open("w") as handle:
                result = subprocess.run([binary], cwd=output, env=env, stdout=handle,
                                        stderr=subprocess.STDOUT, timeout=args.timeout, check=False)
            if result.returncode != 1 or not re.fullmatch(r"FAIL de_fp4_b_publish " + re.escape(MUTANT_DETAIL)
                                                         + r" cycle=[0-9]+\n", log.read_text()):
                raise RuntimeError("live premature-publication mutant did not fail the actual scoreboard")
            receipt["negative"] = {"returncode": result.returncode, "expected_detail": MUTANT_DETAIL,
                "binary_sha256": sha256(binary), "rtl_sha256": sha256(mutated), "log_sha256": sha256(log)}
    if inputs != {str(p): sha256(ROOT / p) for p in INPUTS}:
        raise RuntimeError("exact source inputs changed during verification")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="Fresh empty directory outside the source checkout")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    parser.add_argument("--timeout", type=int, default=150)
    parser.add_argument("--lint-only", action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT) or args.timeout <= 0 or (args.lint_only and args.negative):
        parser.error("unsupported lint/negative combination, timeout or --out-dir")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir is not empty")
    env = {k: v for k, v in os.environ.items() if k not in ("VERILATOR_BIN", "MAKEFLAGS", "MFLAGS", "OBJCACHE")}
    env["OBJCACHE"] = ""
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    receipt = {"schema_version": 1, "scope": "Opt-in client-boundary model, not guarded-system or TCU execution",
               "mode": "static_only" if args.lint_only else "functional_model", "assertions_enabled": True,
               "functional": "not_run", "steps": {}, "storage": {}}
    try:
        verify(args, out, env, receipt)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure=str(error))
        print(error, file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    path = out / "summary.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"AF4S B {receipt['mode']} {receipt['outcome'].upper()}: {path}")
    return 0 if receipt["outcome"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
