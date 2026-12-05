#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run a matched nominal/expected-failure pair against one P2 integration binary."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import signal
import subprocess
import sys

TB = "[tb_p2_sva_integration] "
SUMMARY_PREFIX = f"{TB}CHECKS_"
FAIL_PREFIX = f"{TB}FAIL:"
ARM_PREFIX = f"{TB}P2_SVA_CANARY_ARMED"
ALARM_PREFIX = f"{TB}WATCHDOG_ALERT"
ARMED = f"{ARM_PREFIX} watchdog_limit=1"
# The harness counters are at most 64 bits. Limit digits before converting.
POSITIVE_DECIMAL = r"[1-9][0-9]{0,19}"
SUMMARY = re.compile(
    rf"{re.escape(SUMMARY_PREFIX)}PASSED=({POSITIVE_DECIMAL}) "
    rf"CHECKS_FAILED=0 SVA_FAILURES=0 cycles=({POSITIVE_DECIMAL})"
)
ALARM = re.compile(rf"{re.escape(ALARM_PREFIX)} cycle=({POSITIVE_DECIMAL})")
ASSERTION_NAME = "TOP.VX_p2_coh_sva_wrap.a_soc_no_deadlock"
# Verilator may print a basename for the assertion and a build path for $stop.
WRAPPER_LOCATION = r"(?:.*[/\\])?VX_p2_coh_sva_wrap\.sv:(?P<line>[1-9][0-9]*)"
ASSERT = re.compile(
    rf"\[[0-9]+\] %Error: {WRAPPER_LOCATION}: Assertion failed in "
    rf"{re.escape(ASSERTION_NAME)}: VX_p2_coh_sva_wrap: SVA noc_deadlock_alert asserted"
)
STOP = re.compile(rf"%Error: {WRAPPER_LOCATION}: Verilog \$stop")
ERROR = re.compile(r"(?:\[[^\]]*\][ \t]+)?%Error(?:[-:]|[ \t]|$)")


def classify(mode: str, returncode: int, log: str) -> tuple[bool, dict]:
    if mode not in ("nominal", "canary"):
        raise ValueError(mode)

    footers: list[str] = []
    arms: list[tuple[int, str]] = []
    alarms: list[tuple[int, str]] = []
    errors: list[tuple[int, str]] = []
    # Use one line representation for both detection and capture so CRLF logs
    # cannot observe a marker in one representation but fail to extract it in another.
    for lineno, line in enumerate(log.splitlines()):
        prefix = line.lstrip()
        if prefix.startswith(FAIL_PREFIX):
            return False, {}
        if prefix.startswith(SUMMARY_PREFIX):
            footers.append(line)
        elif prefix.startswith(ARM_PREFIX):
            arms.append((lineno, line))
        elif prefix.startswith(ALARM_PREFIX):
            alarms.append((lineno, line))
        if ERROR.match(prefix):
            errors.append((lineno, line))

    if mode == "nominal":
        if returncode != 0 or len(footers) != 1 or arms or alarms or errors:
            return False, {}
        summary = SUMMARY.fullmatch(footers[0])
        if summary is None:
            return False, {}
        return True, {"checks_passed": int(summary[1]), "cycles": int(summary[2])}

    # A timeout, silence, synthetic footer, unrelated assertion/crash or generic
    # nonzero exit must never count as detecting the injected condition.
    if returncode not in (1, -signal.SIGABRT) or footers or len(arms) != 1 or len(alarms) != 1 or len(errors) != 2:
        return False, {}
    (arm_at, arm), = arms
    (alarm_at, alarm_text), = alarms
    (assert_at, assertion_text), (stop_at, stop_text) = errors
    alarm = ALARM.fullmatch(alarm_text)
    assertion = ASSERT.fullmatch(assertion_text)
    stop = STOP.fullmatch(stop_text)
    if not (
        arm == ARMED
        and alarm is not None and assertion is not None and stop is not None
        and assertion["line"] == stop["line"]
        and arm_at < alarm_at < assert_at < stop_at
    ):
        return False, {}
    return True, {"assertion": ASSERTION_NAME, "alarm_cycle": int(alarm[1])}


def run_pair(sim: Path, out: Path) -> bool:
    out.mkdir(parents=True, exist_ok=True)
    # Read the same binary before both probes; never rebuild or modify RTL.
    digest = hashlib.sha256()
    with sim.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    report = {"schema": 1, "simulator_sha256": digest.hexdigest(), "runs": {}}
    ok = True
    for mode, args in (("nominal", []), ("canary", ["+p2-sva-watchdog-canary"])):
        try:
            p = subprocess.run([str(sim), *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               timeout=120, check=False)
            rc, log = p.returncode, p.stdout.decode("utf-8", errors="replace")
        except subprocess.TimeoutExpired as e:
            rc, log = 124, (e.stdout or b"").decode("utf-8", errors="replace") + "\nTIMEOUT\n"
        except OSError as e:
            rc, log = 127, f"Could not execute simulator: {e}\n"
        match, facts = classify(mode, rc, log)
        (out / f"{mode}.log").write_text(log, encoding="utf-8")
        report["runs"][mode] = {"returncode": rc, "matched": match, **facts}
        ok = ok and match
    report["verdict"] = "PASS" if ok else "FAIL"
    (out / "canary_results.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    return ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sim", type=Path, required=True, help="Already-built sim_p2_sva_integration")
    parser.add_argument("--out-dir", type=Path, required=True, help="Directory for both logs and canary_results.json")
    args = parser.parse_args()
    if not args.sim.is_file():
        parser.error(f"No such simulator: {args.sim}")
    sys.exit(0 if run_pair(args.sim.resolve(), args.out_dir) else 1)
