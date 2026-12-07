#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run the default-off multi-shape AF4S B publisher at its guard-client boundary."""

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
DV = Path("hw/dv/hbm_de")
FP4 = Path("sw/libs/aigpu_quant/fp4_sparse")
TOP = "VX_de_fp4_b_publish"
BENCH = DV / "tb_de_fp4_b_publish_multishape.cpp"
RTL = (DXA / "VX_dxa_v2_de_feed.sv", DXA / "VX_dxa_v2_hbm_read.sv",
       *(DE / f"VX_de_fp4_{p}.sv" for p in ("sparse", "plane_store", "native_stage", "b_publish")))
HOST = (FP4 / "af4s.cpp", FP4 / "tcu_layout/mxfp4_b_layout.cpp")
INPUTS = (*RTL, BENCH, *HOST, FP4 / "af4s.hpp", FP4 / "tcu_layout/mxfp4_b_layout.hpp",
          DE / "FP4_B_PUBLISH_MULTISHAPE.md", DV / "run_w16_a.py", DV / "run_de_fp4_b_publish_multishape.py")
FLOOR, HEADROOM, ARTIFACT_LIMIT = 10 << 30, 256 << 20, 128 << 20
FIELDS = ("checks", "jobs", "published", "rejected", "exact_bytes", "stage_fences", "meta_fences", "held_next",
          "wrong_echoes", "bare_rejects", "held_requests", "held_results", "cycles")
FIXED = {"jobs": 14, "published": 2, "rejected": 12, "exact_bytes": 24024, "stage_fences": 2, "meta_fences": 3,
         "held_next": 10, "wrong_echoes": 1, "bare_rejects": 10}
MARKERS = re.compile(r"\b(?:PASS|FAIL|CHECKS_(?:PASSED|FAILED)|SVA_FAILURES)\b|\b(?:"
                     + "|".join(FIELDS) + r")\s*=", re.IGNORECASE)
RESULT = re.compile("PASS de_fp4_b_publish_multishape" + "".join(f" {p}=([1-9][0-9]*)" for p in FIELDS))


def parse(output):
    rows = [line for line in output.splitlines() if MARKERS.search(line)]
    match = RESULT.fullmatch(rows[0]) if len(rows) == 1 else None
    if match is None:
        raise RuntimeError("missing or contradictory multi-shape witness record")
    values = dict(zip(FIELDS, map(int, match.groups())))
    if any(values[name] != n for name, n in FIXED.items()):
        raise RuntimeError("multi-shape test missed a directed witness")
    return values


def parser_checks():
    good = "PASS de_fp4_b_publish_multishape" + "".join(f" {key}={FIXED.get(key, 123)}" for key in FIELDS)
    parse(good)
    bad = ("", good + "\n" + good, good.replace("published=2", "published=1"),
           good + "\nFAIL other", good + "\nCHECKS_FAILED=1", good + "\nSVA_FAILURES=1",
           good + "\nexact_bytes==bad")
    for output in bad:
        try:
            parse(output)
        except RuntimeError:
            continue
        raise RuntimeError("strict witness parser accepted a negative record")
    return len(bad)


def verify(args, out, env, receipt):
    verilator, make = executable(args.verilator), executable(args.make)
    inputs = {str(p): sha256(ROOT / p) for p in INPUTS}
    receipt["source_sha256"] = inputs
    receipt["rejected_parser_controls"] = parser_checks()

    def step(label, arguments, *, cwd=out, strict=False):
        argv = [str(x) for x in arguments]
        log = out / f"{label}.log"
        report = run(argv, log, cwd=cwd, env=env, timeout=args.timeout)
        if strict and VERILATOR_DIAGNOSTIC.search(report):
            raise RuntimeError(f"{label}: Verilator diagnostics under strict gate")
        receipt["steps"][label] = {"argv": argv, "log_sha256": sha256(log)}
        return report

    def budget(label, starting=False):
        free = shutil.disk_usage(out).free
        used = 0
        for path in out.rglob("*"):
            info = path.lstat()
            if stat.S_ISREG(info.st_mode):
                used += info.st_blocks * 512
        receipt["storage"][label] = {"raw_available": free, "allocated_artifacts": used}
        if free < FLOOR + (HEADROOM if starting else 0) or used > ARTIFACT_LIMIT:
            raise RuntimeError(f"{label}: storage floor or artifact budget exceeded")

    receipt["verilator_version"] = step("verilator", [verilator, "--version"]).strip()
    if not re.match(r"Verilator 5\.050\b", receipt["verilator_version"]):
        raise RuntimeError("requires project-pinned Verilator 5.050")
    # Minimum width forces the largest valid job to exercise all 128 tags,
    # not merely distinct adjacent tags at the default eight-bit width.
    common = [verilator, "-Wall", "--assert", "-DASSERTIONS", "--top-module", TOP,
              "-GENABLE_MULTI_SHAPE=1'b1", "-GCLIENT_TAG_BITS=7"]
    rtl = [ROOT / p for p in RTL]
    step("lint_opt_in", [*common, "--lint-only", *rtl], strict=True)
    if not args.lint_only:
        budget("before_translate", True)
        obj = out / "multishape.obj"
        step("translate", [*common, "--cc", "--exe", "--output-split", "0", "--Mdir", obj,
             "-CFLAGS", "-std=c++20 -I" + shlex.quote(str(ROOT / FP4)),
             *rtl, ROOT / BENCH, *(ROOT / p for p in HOST)], strict=True)
        classes = (obj / f"V{TOP}_classes.mk").read_text()
        if not re.search(r"^VM_PARALLEL_BUILDS = 0$", classes, re.MULTILINE):
            raise RuntimeError("compile recipe did not disable split/PCH")
        budget("before_compile", True)
        step("compile", [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE="], cwd=obj, strict=True)
        if any(obj.rglob("*.gch")):
            raise RuntimeError("unexpected compiled PCH")
        budget("after_compile")
        binary = obj / f"V{TOP}"
        receipt["functional"] = {"counts": parse(step("simulate", [binary], strict=True)),
                                  "binary_sha256": sha256(binary)}
    if inputs != {str(p): sha256(ROOT / p) for p in INPUTS}:
        raise RuntimeError("exact source bytes changed while verifying")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="Empty evidence directory outside the checkout")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    parser.add_argument("--lint-only", action="store_true")
    parser.add_argument("--timeout", type=int, default=150)
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT) or args.timeout <= 0:
        parser.error("requires an out-of-tree output folder and positive timeout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir is not empty")
    env = {key: value for key, value in os.environ.items() if key not in ("VERILATOR_BIN", "MAKEFLAGS", "MFLAGS", "OBJCACHE")}
    env.update(OBJCACHE="", PYTHONDONTWRITEBYTECODE="1")
    receipt = {"schema_version": 1, "scope": "Opt-in multi-shape AF4S model, guarded-client boundary only",
               "client_tag_bits": 7, "assertions_enabled": True, "functional": "not_run", "steps": {}, "storage": {}}
    try:
        verify(args, out, env, receipt)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure=str(error))
        print(error, file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    summary = out / "summary.json"
    summary.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    qualifier = "lint only" if args.lint_only else "model"
    print(f"AF4S B multi-shape {qualifier} {receipt['outcome'].upper()}: {summary}")
    return 0 if receipt["outcome"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
