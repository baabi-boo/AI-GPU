#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Cold tests of AF4S B publication through the real five-client guard and a modeled dual PHY."""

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
TOP = "tb_de_fp4_b_publish_guarded_top"
WRAPPER = DV / f"{TOP}.sv"
BENCH = DV / "tb_de_fp4_b_publish_guarded.cpp"
RTL = (DXA / "VX_dxa_v2_de_feed.sv", DXA / "VX_dxa_v2_hbm_read.sv",
       *(DE / f"VX_de_fp4_{p}.sv" for p in ("sparse", "plane_store", "native_stage", "b_publish")),
       *(HBM / f"VX_hbm3e_{p}.sv" for p in ("scheduler", "secded", "controller", "beat_guard", "guarded_top")),
       WRAPPER)
HOST = (FP4 / "af4s.cpp", FP4 / "tcu_layout/mxfp4_b_layout.cpp")
SOURCES = (*RTL, BENCH, *HOST, FP4 / "af4s.hpp", FP4 / "tcu_layout/mxfp4_b_layout.hpp",
           DV / "run_w16_a.py", DV / "run_de_fp4_b_publish_guarded.py")
FLOOR, HEADROOM, ARTIFACT_LIMIT = 10 << 30, 256 << 20, 128 << 20
FIELDS = ("checks", "jobs", "published", "rejected", "exact_bytes", "stage_fences", "metadata_fences", "phy_errors",
          "guard_errors", "blocked_next", "held_commands", "held_host_cycles", "responses_0", "responses_1", "cycles")
FIXED = {"jobs": 2, "published": 1, "rejected": 1, "exact_bytes": 672, "stage_fences": 2, "metadata_fences": 2,
         "phy_errors": 1, "guard_errors": 1, "blocked_next": 10}
MARKERS = re.compile(r"\b(?:PASS|FAIL|CHECKS_(?:PASSED|FAILED)|SVA_FAILURES)\b|\b(?:"
                     + "|".join(FIELDS) + r")\s*=", re.IGNORECASE)
RESULT = re.compile("PASS de_fp4_b_publish_guarded" + "".join(f" {f}=([1-9][0-9]*)" for f in FIELDS))


def parse(output):
    rows = [line for line in output.splitlines() if MARKERS.search(line)]
    match = RESULT.fullmatch(rows[0]) if len(rows) == 1 else None
    if match is None:
        raise RuntimeError("real guard model emitted a malformed or contradictory record")
    result = dict(zip(FIELDS, map(int, match.groups())))
    if any(result[key] != value for key, value in FIXED.items()):
        raise RuntimeError("real guard model missed a required directed witness")
    return result


def parser_controls():
    good = "PASS de_fp4_b_publish_guarded" + "".join(f" {key}={FIXED.get(key, 312)}" for key in FIELDS)
    parse(good)
    bad = ("", good + "\n" + good, good + "\nFAIL other", good + "\nCHECKS_FAILED=1",
           good + "\nSVA_FAILURES=1", good.replace("metadata_fences=2", "metadata_fences=1"))
    for record in bad:
        try:
            parse(record)
        except RuntimeError:
            continue
        raise RuntimeError("real guard model parser accepted invalid evidence")
    return len(bad)


def verify(args, out, env, receipt):
    verilator, make = executable(args.verilator), executable(args.make)
    seal = {str(p): sha256(ROOT / p) for p in SOURCES}
    receipt["source_sha256"] = seal
    receipt["rejected_parser_controls"] = parser_controls()

    def step(label, argv, *, cwd=out, strict=False):
        argv = [str(item) for item in argv]
        log = out / f"{label}.log"
        stdout = run(argv, log, cwd=cwd, env=env, timeout=args.timeout)
        if strict and VERILATOR_DIAGNOSTIC.search(stdout):
            raise RuntimeError(f"{label}: unexpected Verilator diagnostic")
        receipt["steps"][label] = {"argv": argv, "log_sha256": sha256(log)}
        return stdout

    def check_budget(phase, *, starting=False):
        free = shutil.disk_usage(out).free
        used = 0
        for path in out.rglob("*"):
            info = path.lstat()
            if stat.S_ISREG(info.st_mode):
                used += info.st_blocks * 512
        receipt["storage"][phase] = {"raw_available": free, "allocated_artifacts": used}
        if free < FLOOR + (HEADROOM if starting else 0) or used > ARTIFACT_LIMIT:
            raise RuntimeError(f"{phase}: workspace floor or isolated artifact budget exceeded")

    receipt["verilator_version"] = step("verilator", [verilator, "--version"]).strip()
    if not re.match(r"Verilator 5\.050\b", receipt["verilator_version"]):
        raise RuntimeError("requires project-pinned Verilator 5.050")
    common = [verilator, "-Wall", "--assert", "-DASSERTIONS", "--top-module", TOP]
    step("lint", [*common, "--lint-only", *(ROOT / p for p in RTL)], strict=True)
    check_budget("before_translate", starting=True)
    obj = out / "guarded_model.obj"
    step("translate", [*common, "--cc", "--exe", "--output-split", "0", "--Mdir", obj,
         "-CFLAGS", "-std=c++20 -I" + shlex.quote(str(ROOT / FP4)),
         *(ROOT / p for p in RTL), ROOT / BENCH, *(ROOT / p for p in HOST)], strict=True)
    classes = (obj / f"V{TOP}_classes.mk").read_text()
    if not re.search(r"^VM_PARALLEL_BUILDS = 0$", classes, re.MULTILINE):
        raise RuntimeError("generated build did not disable split/PCH compilation")
    check_budget("before_one_compile", starting=True)
    step("single_compile", [make, "-j1", "-f", f"V{TOP}.mk", "OBJCACHE="], cwd=obj, strict=True)
    if any(obj.rglob("*.gch")):
        raise RuntimeError("unexpected compiled PCH")
    check_budget("after_one_compile")
    binary = obj / f"V{TOP}"
    transcript = step("simulate", [binary], strict=True)
    receipt["counts"] = parse(transcript)
    receipt["binary_sha256"] = sha256(binary)
    if seal != {str(p): sha256(ROOT / p) for p in SOURCES}:
        raise RuntimeError("checked source bytes changed during this run")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True, help="Empty evidence directory outside the checkout")
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--make", default="make")
    parser.add_argument("--timeout", type=int, default=150, help="Per-step timeout in seconds")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT) or args.timeout <= 0:
        parser.error("requires a positive timeout and out-of-tree --out-dir")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    env = {k: v for k, v in os.environ.items() if k not in ("VERILATOR_BIN", "MAKEFLAGS", "MFLAGS", "OBJCACHE")}
    env.update(PYTHONDONTWRITEBYTECODE="1", OBJCACHE="")
    receipt = {"schema_version": 1, "scope": "Test only: AF4S B publisher and actual five-client native RTL, modeled PHY",
               "assertions_enabled": True, "steps": {}, "storage": {}}
    try:
        verify(args, out, env, receipt)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure=str(error))
        print(error, file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    path = out / "summary.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"AF4S B real guarded model {receipt['outcome'].upper()}: {path}")
    return 0 if receipt["outcome"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
