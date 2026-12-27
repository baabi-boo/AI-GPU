# SPDX-License-Identifier: Apache-2.0
"""Verify the Wave 16 native HBM controller against a simulated PHY."""

import argparse
import json
import os
from pathlib import Path
import re
import sys

from run_w16_a import ROOT, VERILATOR_DIAGNOSTIC, executable, run, select_slang, sha256

TOP = "VX_hbm3e_controller"
HERE = Path(__file__).resolve().parent.relative_to(ROOT)
RTL = tuple(Path(f"hw/rtl/hbm3e/VX_hbm3e_{name}.sv")
            for name in ("scheduler", "secded", "controller"))
BENCH = HERE / "tb_hbm3e_controller.cpp"
DRIVERS = (HERE / "run_w16_native.py", HERE / "run_w16_a.py")
FIELDS = ("checks", "native_completions", "cas_ch0", "cas_ch1", "reset_cancellations")
RECORD = re.compile(r"PASS hbm3e_controller " + " ".join(f"{key}=([1-9][0-9]*)" for key in FIELDS))
RECORD_MARKER = re.compile(r"^\s*(?:PASS|FAIL)\b", re.IGNORECASE)


def read_counters(stdout):
    rows = [line for line in stdout.splitlines() if RECORD_MARKER.search(line)]
    match = RECORD.fullmatch(rows[0]) if len(rows) == 1 else None
    if match is None:
        raise RuntimeError("native controller: expected exactly one complete positive counter record")
    return {key: int(value) for key, value in zip(FIELDS, match.groups())}


def check_counter_parser():
    good = "PASS hbm3e_controller " + " ".join(f"{field}={i}" for i, field in enumerate(FIELDS, 1))
    if list(read_counters(good).values()) != list(range(1, len(FIELDS) + 1)):
        raise RuntimeError("native controller: positive counter fixture was not parsed")
    bad = {
        "missing": "test did not run",
        "duplicate": good + "\n" + good,
        "contradictory": good + "\nFAIL hbm3e_controller",
        "truncated": good.rsplit(" ", 1)[0],
        "unexpected_counter": good + " errors=1",
        "zero": good.replace("checks=1", "checks=0"),
        "wrong_target": good.replace("controller", "scheduler"),
    }
    for name, stdout in bad.items():
        try:
            read_counters(stdout)
        except RuntimeError:
            continue
        raise RuntimeError(f"native controller: accepted invalid {name} counter fixture")
    return sorted(bad)


def verify(args, output, env, receipt):
    verilator, yosys = executable(args.verilator), executable(args.yosys)
    receipt["verilator_version"] = run(
        [verilator, "--version"], output / "verilator.version", cwd=ROOT, env=env, timeout=10
    ).strip()
    if not re.search(r"\bVerilator 5\.050\b", receipt["verilator_version"]):
        raise RuntimeError("Wave 16 native receipts require the project-pinned Verilator 5.050")
    receipt["yosys_version"] = run(
        [yosys, "-V"], output / "yosys.version", cwd=ROOT, env=env, timeout=10
    ).strip()
    slang_flags = select_slang(yosys, output, env, receipt, args.timeout)
    receipt["counter_rejection_controls"] = check_counter_parser()
    inputs = {str(path): sha256(ROOT / path) for path in (*RTL, BENCH, *DRIVERS)}
    obj = output / "obj"
    binary = obj / f"V{TOP}"
    rtl = [str(ROOT / path) for path in RTL]
    options = ["--assert", "-DASSERTIONS", "-Wall", "--top-module", TOP]
    commands = {
        "lint": [verilator, "--lint-only", *options, "--Mdir", str(output / "lint-obj"), *rtl],
        "build": [verilator, "--cc", "--exe", "--build", "-j", "1", "-MAKEFLAGS", "OBJCACHE=",
                  *options, "--Mdir", str(obj), *rtl, str(ROOT / BENCH)],
        "simulate": [str(binary)],
        "synthesize": [yosys, *slang_flags, "-p",
                       f"read_slang -DSYNTHESIS --top {TOP} {' '.join(str(p) for p in RTL)}; "
                       f"synth -top {TOP}; check -assert; stat"],
    }
    receipt["source_sha256"] = inputs
    for name, command in commands.items():
        log = output / f"{name}.log"
        stdout = run(command, log, cwd=ROOT if name == "synthesize" else output,
                     env=env, timeout=args.timeout)
        if name != "synthesize" and VERILATOR_DIAGNOSTIC.search(stdout):
            raise RuntimeError(f"{log.name} contains a simulator warning or error")
        if name == "simulate":
            receipt["counters"] = read_counters(stdout)
        if name == "synthesize" and not all(marker in stdout for marker in (
            "Executing SYNTH pass", "Found and reported 0 problems.", "End of script."
        )):
            raise RuntimeError("missing successful synthesis and structural check receipt")
        receipt["steps"][name] = {"argv": command, "log_sha256": sha256(log)}
    if any(sha256(ROOT / path) != digest for path, digest in inputs.items()):
        raise RuntimeError("native verification input changed during the run")
    receipt["binary_sha256"] = sha256(binary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="New/empty evidence directory outside the checkout")
    parser.add_argument("--verilator", default="verilator", help="Project-pinned Verilator 5.050 wrapper")
    parser.add_argument("--yosys", default="yosys", help="Slang-enabled Yosys")
    parser.add_argument("--timeout", type=int, default=360, help="Per-gate timeout in seconds")
    args = parser.parse_args()
    output = args.out_dir.resolve()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if output == ROOT or ROOT in output.parents:
        parser.error("--out-dir must be outside the source checkout")
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        parser.error("--out-dir must be empty; do not overwrite an existing run")
    env = os.environ.copy()
    for name in ("MAKEFLAGS", "VERILATOR_BIN"):
        env.pop(name, None)
    receipt = {
        "schema_version": 1,
        "scope": "Native full-beat HBM controller at default geometry with a simulated PHY",
        "wave_complete": False,
        "default_parameters": True,
        "simulator_assertions_enabled": True,
        "steps": {},
    }
    try:
        verify(args, output, env, receipt)
    except (OSError, RuntimeError) as error:
        receipt.update(outcome="fail", failure=str(error))
        print(error, file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    path = output / "summary.json"
    path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"Wave 16 native controller {receipt['outcome'].upper()}: {path}")
    return 0 if receipt["outcome"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
