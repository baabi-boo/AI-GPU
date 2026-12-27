#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rebuild real AF4S fixtures and verify the RTL loader with a modeled dual PHY."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
from run_w16_a import ROOT, VERILATOR_DIAGNOSTIC, executable, run, select_slang, sha256

MODULE = "VX_de_fp4_native_stage"
TOP = "tb_de_fp4_native_stage_top"
DV = Path("hw/dv/hbm_de")
DE = Path("hw/rtl/de")
DXA = Path("hw/rtl/dxa/v2")
HBM = Path("hw/rtl/hbm3e")
SW = Path("sw/libs/aigpu_quant/fp4_sparse")
RTL = (
    *(HBM / f"VX_hbm3e_{part}.sv" for part in ("scheduler", "secded", "controller", "beat_guard", "guarded_top")),
)
STAGE = DE / f"{MODULE}.sv"
STAGE_RTL = (
    DXA / "VX_dxa_v2_de_feed.sv", DXA / "VX_dxa_v2_hbm_read.sv",
    DE / "VX_de_fp4_sparse.sv", DE / "VX_de_fp4_plane_store.sv", STAGE,
)
WRAPPER = DV / f"{TOP}.sv"
BENCH = DV / "tb_de_fp4_native_stage.cpp"
RUNNER = DV / "run_de_fp4_native_stage.py"
SOURCES = (*RTL, *STAGE_RTL, WRAPPER, BENCH, RUNNER, DV / "run_w16_a.py", DE / "FP4_NATIVE_STAGE.md",
           SW / "af4s.hpp", SW / "af4s.cpp", SW / "af4s_tool.cpp")
EXPECTED = {
    "checks": 2727, "successful": 3, "rejected": 8, "published_bytes": 153, "held_write_cycles": 95,
    "corrected": 1, "abort_drains": 1, "phy_returns_ch0": 28, "phy_returns_ch1": 68, "cycles": 1594,
}
RESULT = "PASS de_fp4_native_stage" + "".join(f" {name}={value}" for name, value in EXPECTED.items())
STATUS = re.compile(r"\b(?:PASS|FAIL|CHECKS_(?:PASSED|FAILED)|SVA_FAILURES)\b|\b(?:"
                    + "|".join(EXPECTED) + r")\s*=", re.IGNORECASE)
FIXTURES = (
    ("mixed_records", ("00" * 16 + "1032547698badcfe" * 2 + "84" * 11 + "00" * 5
                       + "84" * 11 + "06" + "00" * 4), "007fffd3",
     "41463453010004000200007f1032547698badcfe1032547698badcfe01ffffff3f00848484848484848484848400d384848484848484848484840600000000"),
    ("sparse_example", "030000000000800000000000000000f0", "ff", "414634530100010001ff01200080830f"),
)
MUTANTS = {
    "flip_staged_byte": (
        "payload <= NATIVE_DATA_BITS'(data) << {addr[BYTE_SHIFT-1:0], 3'b000};",
        "payload <= NATIVE_DATA_BITS'(data ^ 128'd1) << {addr[BYTE_SHIFT-1:0], 3'b000};",
        "exact physical destination or neighboring sentinel bytes differed",
    ),
    "abandon_pending_put": (
        "ABORT: if (!feed_busy && (&put_idle)) state <= RESPONSE;",
        "ABORT: if (!feed_busy) state <= RESPONSE;",
        "result before terminal physical completions",
    ),
}


def result(stdout):
    if [line for line in stdout.splitlines() if STATUS.search(line)] != [RESULT]:
        raise RuntimeError("native stage emitted an unexpected, incomplete or contradictory receipt")
    return dict(EXPECTED)


def controls():
    result(RESULT)
    for suffix in (RESULT, "FAIL de_fp4_native_stage", "CHECKS_FAILED=1", "sva_failures=2",
                   "checks==broken", "CHECKS_PASSED=232 CHECKS_FAILED=0 SVA_FAILURES=0"):
        try:
            result(RESULT + "\n" + suffix)
        except RuntimeError:
            continue
        raise RuntimeError("parser accepted a second native-stage result")
    return 6


def verify(args, out, env, receipt):
    verilator, yosys, cxx = map(executable, (args.verilator, args.yosys, args.cxx))
    inputs = {str(p): sha256(ROOT / p) for p in SOURCES}
    receipt["source_sha256"] = inputs
    receipt["rejected_parser_controls"] = controls()
    steps = receipt["steps"]

    def step(name, argv, *, cwd=out, strict=False):
        argv = [str(x) for x in argv]
        log = out / f"{name}.log"
        stdout = run(argv, log, cwd=cwd, env=env, timeout=args.timeout)
        if strict and VERILATOR_DIAGNOSTIC.search(stdout):
            raise RuntimeError(f"unexpected simulator warning/error in {log}")
        steps[name] = {"argv": argv, "log_sha256": sha256(log)}
        return stdout

    producer = out / "af4s"
    receipt["verilator_version"] = step("verilator_version", [verilator, "--version"]).strip()
    if not re.match(r"Verilator 5\.050\b", receipt["verilator_version"]):
        raise RuntimeError("requires project-pinned Verilator 5.050")
    receipt["yosys_version"] = step("yosys_version", [yosys, "-V"]).strip()
    slang_flags = select_slang(yosys, out, env, receipt, args.timeout)
    receipt["cxx_version"] = step("cxx_version", [cxx, "--version"]).splitlines()[0]
    step("producer_build", [cxx, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror", "-pedantic",
        ROOT / SW / "af4s.cpp", ROOT / SW / "af4s_tool.cpp", "-o", producer])
    receipt["producer_binary_sha256"] = sha256(producer)
    fixtures = receipt["fixtures"] = {}
    directories = []
    for name, weights, scales, frame in FIXTURES:
        folder = out / name
        folder.mkdir()
        files = [folder / item for item in ("weights.input", "scales.input", "frame.af4s")]
        files[0].write_bytes(bytes.fromhex(weights))
        files[1].write_bytes(bytes.fromhex(scales))
        step(f"produce_{name}", [producer, "pack", *files])
        if files[2].read_bytes() != bytes.fromhex(frame):
            raise RuntimeError(f"actual producer did not match fixed {name} frame")
        fixtures[name] = {path.name: sha256(path) for path in files}
        directories.append(folder)

    strict = [verilator, "--assert", "-DASSERTIONS", "-Wall", "--top-module", TOP]

    def sources(adapter):
        return [*(ROOT / p for p in RTL), *(ROOT / p for p in STAGE_RTL if p != STAGE), adapter, ROOT / WRAPPER]

    def build(name, adapter):
        obj = out / f"{name}.obj"
        step(f"build_{name}", [*strict, "--cc", "--exe", "--build", "-j", "1", "--Mdir", obj,
             "-MAKEFLAGS", "OBJCACHE=", "-CFLAGS", "-std=c++20", *sources(adapter), ROOT / BENCH], strict=True)
        return obj / f"V{TOP}"

    step("lint", [*strict, "--lint-only", *sources(ROOT / STAGE)], strict=True)
    sim = build("baseline", ROOT / STAGE)
    receipt["binary_sha256"] = sha256(sim)
    stdout = step("simulate", [sim, *directories], strict=True)
    receipt["counts"] = result(stdout)
    synth = step("stage_mapped_synth", [yosys, *slang_flags, "-p",
        f"read_slang -D SYNTHESIS --top {MODULE} {' '.join(map(str, STAGE_RTL))}; hierarchy -check -top {MODULE}; "
        f"synth -top {MODULE}; check -assert; stat"], cwd=ROOT)
    if not all(word in synth for word in ("Executing SYNTH pass", "Found and reported 0 problems.", "End of script.")):
        raise RuntimeError("missing generic mapped native-stage synthesis evidence")
    receipt["stage_only_mapped_synthesis"] = "pass"

    if args.negative:
        results = receipt["live_negative_controls"] = {}
        original = (ROOT / STAGE).read_text(encoding="utf-8")
        for name, (before, after, expected) in MUTANTS.items():
            if original.count(before) != 1:
                raise RuntimeError(f"ambiguous anchor for {name}")
            folder = out / name
            folder.mkdir()
            adapter = folder / STAGE.name
            adapter.write_text(original.replace(before, after), encoding="utf-8")
            mutation = build(name, adapter)
            log = out / f"simulate_{name}.log"
            with log.open("w", encoding="utf-8") as handle:
                rc = subprocess.run([mutation, *directories], stdout=handle, stderr=subprocess.STDOUT,
                                    cwd=out, env=env, timeout=args.timeout, check=False).returncode
            text = log.read_text(encoding="utf-8")
            if rc == 0 or expected not in text or re.search(r"^PASS\b", text, re.MULTILINE):
                raise RuntimeError(f"{name} did not exercise expected exact scoreboard failure")
            results[name] = {"returncode": rc, "expected_detail": expected, "source_sha256": sha256(adapter),
                             "binary_sha256": sha256(mutation), "log_sha256": sha256(log)}

    if inputs != {str(p): sha256(ROOT / p) for p in SOURCES}:
        raise RuntimeError("source changed mid-run, discard provisional evidence")
    for folder in directories:
        if any(sha256(folder / filename) != digest for filename, digest in fixtures[folder.name].items()):
            raise RuntimeError("producer fixture changed mid-run")
    return stdout


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-dir", type=Path, required=True, help="Empty directory outside the source checkout")
    p.add_argument("--verilator", default="verilator")
    p.add_argument("--yosys", default="yosys")
    p.add_argument("--cxx", default="c++")
    p.add_argument("--timeout", type=int, default=210)
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT) or args.timeout <= 0:
        p.error("requires out-of-tree --out-dir and positive --timeout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        p.error("out-dir must be empty")
    env = {name: value for name, value in os.environ.items() if name not in ("VERILATOR_BIN", "MAKEFLAGS")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    receipt = {"schema_version": 1, "scope": "AF4S to staged planes through RTL and a simulated dual PHY; no TCU/SoC",
               "assertions_enabled": True, "steps": {}}
    try:
        text = verify(args, out, env, receipt)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure=str(error))
        print(error, file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
        print(text.rstrip())
    path = out / "summary.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"AF4S native stage {receipt['outcome'].upper()}: {path}")
    return 0 if receipt["outcome"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
