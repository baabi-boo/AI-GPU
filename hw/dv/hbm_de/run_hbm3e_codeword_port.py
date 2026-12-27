#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify the separate tagged HBM codeword wrapper and its two static formats."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
from run_w16_a import ROOT, VERILATOR_DIAGNOSTIC, executable, run, select_slang, sha256

TOP = "VX_hbm3e_codeword_port"
HBM = Path("hw/rtl/hbm3e")
DV = Path("hw/dv/hbm_de")
RTL = HBM / f"{TOP}.sv"
BENCH = DV / "tb_hbm3e_codeword_port.cpp"
LEAVES = {0: HBM / "VX_hbm3e_secded.sv", 1: HBM / "VX_hbm3e_symbol_ecc.sv"}
SOURCES = (RTL, *LEAVES.values(), BENCH, HBM / "CODEWORD_PORT.md",
           DV / "run_w16_a.py", DV / "run_hbm3e_codeword_port.py")
FIELDS = ("format", "data_bits", "checks", "encodes", "decodes", "corrected", "failed", "held_cycles",
          "blocked_offers", "reset_aborts", "cycles")
CASES = {
    "default_512": (0, 512, 14031, 6, 588, 578, 1, 1517, 13, 2, 2871),
    "symbol_512": (1, 512, 7219, 6, 84, 74, 1, 257, 119, 2, 5382),
    "secded_128": (0, 128, 4091, 6, 156, 146, 1, 437, 13, 2, 927),
}
MARKER = re.compile(r"\b(?:PASS|FAIL|CHECKS_(?:PASSED|FAILED)|SVA_FAILURES)\b|\b(?:"
                    + "|".join(FIELDS) + r")\s*=", re.IGNORECASE)


def canonical(case):
    return "PASS hbm3e_codeword_port" + "".join(f" {key}={n}" for key, n in zip(FIELDS, CASES[case]))


def parse(case, stdout):
    if [line for line in stdout.splitlines() if MARKER.search(line)] != [canonical(case)]:
        raise RuntimeError(f"{case} missing or contradictory strict codeword record")
    return dict(zip(FIELDS, CASES[case]))


def validate_parser():
    good = canonical("symbol_512")
    parse("symbol_512", good)
    patterns = ("", canonical("default_512"), good + "\n" + good, good + "\nFAIL other",
                good + "\nCHECKS_FAILED=1", good + "\nsva_failures=1", good + "\nfailed==broken")
    for invalid in patterns:
        try:
            parse("symbol_512", invalid)
        except RuntimeError:
            continue
        raise RuntimeError("negative codeword record control falsely passed")
    return len(patterns)


def geometry(mode, width):
    # Truly exercise the default parameter elaboration in default_512.
    result = []
    if mode:
        result.append(f"ECC_FORMAT={mode}")
    if width != 512:
        result.append(f"DATA_BITS={width}")
    return result


def verify(args, out, env, receipt):
    verilator, yosys = executable(args.verilator), executable(args.yosys)
    sources = {str(path): sha256(ROOT / path) for path in SOURCES}
    receipt["source_sha256"] = sources
    receipt["rejected_parser_controls"] = validate_parser()
    steps = receipt["steps"]

    def step(name, argv, *, cwd=out, strict=False):
        argv = [str(arg) for arg in argv]
        log = out / f"{name}.log"
        stdout = run(argv, log, cwd=cwd, env=env, timeout=args.timeout)
        if strict and VERILATOR_DIAGNOSTIC.search(stdout):
            raise RuntimeError(f"unexpected simulator warning/error in {log.name}")
        steps[name] = {"argv": argv, "log_sha256": sha256(log)}
        return stdout

    def common(mode, width, adapter):
        return [verilator, "-Wall", "--assert", "-DASSERTIONS", "--top-module", TOP,
                *("-G" + arg for arg in geometry(mode, width)), ROOT / LEAVES[mode], adapter]

    def build(label, mode, width, adapter):
        obj = out / f"{label}.obj"
        step(f"build_{label}", [*common(mode, width, adapter), "--cc", "--exe", "--build", "-j", "1",
             "--Mdir", obj, "-MAKEFLAGS", "OBJCACHE=", "-CFLAGS",
             f"-std=c++20 -DCODEWORD_TEST_MODE={mode} -DCODEWORD_TEST_BITS={width}", ROOT / BENCH], strict=True)
        return obj / f"V{TOP}"

    receipt["verilator_version"] = step("verilator", [verilator, "--version"]).strip()
    if not re.match(r"Verilator 5\.050\b", receipt["verilator_version"]):
        raise RuntimeError("requires project-pinned Verilator 5.050")
    receipt["yosys_version"] = step("yosys", [yosys, "-V"]).strip()
    slang_flags = select_slang(yosys, out, env, receipt, args.timeout)
    for name, counters in CASES.items():
        mode, width = counters[:2]
        step(f"lint_{name}", [*common(mode, width, ROOT / RTL), "--lint-only"], strict=True)
        binary = build(name, mode, width, ROOT / RTL)
        stdout = step(f"simulate_{name}", [binary], strict=True)
        receipt["cases"][name] = {"counts": parse(name, stdout), "binary_sha256": sha256(binary),
                                  "selected_leaf": str(LEAVES[mode])}
        select = " ".join("-G " + parameter for parameter in geometry(mode, width))
        synth = step(f"mapped_synth_{name}", [yosys, *slang_flags, "-p",
             f"read_slang -D SYNTHESIS --top {TOP} {select} {LEAVES[mode]} {RTL}; "
             f"hierarchy -check -top {TOP}; synth -top {TOP}; check -assert; stat"], cwd=ROOT)
        if not all(summary in synth for summary in ("Executing SYNTH pass", "Found and reported 0 problems.", "End of script.")):
            raise RuntimeError(f"{name} missing complete mapped synthesis receipt")
        receipt["cases"][name]["generic_mapped_synthesis"] = "pass"

    closed = receipt["unsupported_formats"] = {}
    for label, params in (("reserved_format", "-G ECC_FORMAT=2"), ("symbol_wrong_width", "-G ECC_FORMAT=1 -G DATA_BITS=128")):
        status = step(label, [yosys, *slang_flags, "-p",
            f"read_slang -D SYNTHESIS --top {TOP} {params} {RTL}; prep -top {TOP}; "
            "sat -prove storage_format 3 -prove req_ready 0 -prove rsp_valid 0 -verify -show-ports"], cwd=ROOT)
        if "SAT proof finished - no model found: SUCCESS!" not in status:
            raise RuntimeError(f"{label} did not prove fail-closed with assertions disabled")
        closed[label] = "proved no admission or completion"

    if args.negative:
        source = (ROOT / RTL).read_text(encoding="utf-8")
        before = "end else if (accept_request) begin\n            accepted_tag <= req_tag;"
        after = "end else if (req_valid) begin\n            accepted_tag <= req_tag;"
        if source.count(before) != 1:
            raise RuntimeError("mutation anchor does not uniquely select accepted tag register")
        directory = out / "retag_unaccepted"
        directory.mkdir()
        temporary = directory / RTL.name
        temporary.write_text(source.replace(before, after), encoding="utf-8")
        binary = build("retag_unaccepted", 1, 512, temporary)
        log = out / "simulate_retag_unaccepted.log"
        with log.open("w", encoding="utf-8") as handle:
            rc = subprocess.run([binary], cwd=out, env=env, stdout=handle, stderr=subprocess.STDOUT,
                                timeout=args.timeout, check=False).returncode
        transcript = log.read_text(encoding="utf-8")
        detail = "result lost accepted tag or direction"
        if rc == 0 or detail not in transcript or re.search(r"^PASS\b", transcript, re.MULTILINE):
            raise RuntimeError("retag mutant did not fail the expected actual scoreboard check")
        receipt["live_negative"] = {"name": "retag_unaccepted", "expected_detail": detail, "returncode": rc,
                                   "rtl_sha256": sha256(temporary), "binary_sha256": sha256(binary), "log_sha256": sha256(log)}

    if sources != {str(path): sha256(ROOT / path) for path in SOURCES}:
        raise RuntimeError("source changed during verification")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out-dir", type=Path, required=True, help="Empty directory outside source checkout")
    p.add_argument("--verilator", default="verilator")
    p.add_argument("--yosys", default="yosys")
    p.add_argument("--timeout", type=int, default=180)
    p.add_argument("--negative", action="store_true", help="Also run a real tag-association RTL mutation")
    args = p.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT) or args.timeout <= 0:
        p.error("requires an out-of-tree --out-dir and a positive timeout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        p.error("--out-dir must be empty")
    env = {key: value for key, value in os.environ.items() if key not in ("VERILATOR_BIN", "MAKEFLAGS")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    receipt = {"schema_version": 1, "scope": "Tagged logical codec only; no controller or physical memory",
               "assertions_enabled": True, "steps": {}, "cases": {}}
    try:
        verify(args, out, env, receipt)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure=str(error))
        print(error, file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
        for name in CASES:
            print(canonical(name))
    path = out / "summary.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"HBM codeword port {receipt['outcome'].upper()}: {path}")
    return 0 if receipt["outcome"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
