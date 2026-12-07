#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bounded leaf-only DXA completion receiver proof and reachability gate.

Runs separate Yosys SAT jobs on sealed copies of the receiver and its
scoreboard. The harness uses 1 and 3 CTAs, 2-bit tags and 2-bit LMEM
addresses. This is not liveness, full-width, stock, or device evidence.
"""
import argparse
import difflib
import json
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import time

sys.dont_write_bytecode = True
from run_dxa_v2_completion_receiver import (
    ABORT, CAP, FLOOR, POLL_SECONDS, ROOT, START,
    digest, disk_sample, executable, group_signal, stop_group,
)


DV = Path("hw/dv/hbm_de")
LEAF = Path("hw/rtl/dxa/v2/VX_dxa_v2_completion_receiver.sv")
TOP = "formal_dxa_v2_completion_receiver"
HARNESS = DV / f"{TOP}.sv"
SOURCES = (LEAF, HARNESS, DV / Path(__file__).name, DV / "run_dxa_v2_completion_receiver.py")
DEPTH, BASE_ASSERTIONS = 32, 26
MAX_SECONDS, ELAB_SECONDS, COVER_SECONDS, VERSION_SECONDS = 180, 60, 30, 10
COVERS = (
    "cover_success", "cover_preflight", "cover_partial_transfer", "cover_zero_transfer",
    "cover_full_transfer", "cover_held_success", "cover_held_error", "cover_stale_then_success",
    "cover_bad_arm_protocol", "cover_reuse", "cover_single_cta", "cover_simultaneous",
)
MUTANTS = {
    "ignore_terminal_tag": (
        "    wire owner_terminal = terminal_fire && owner_active && done_tag == tag_r;",
        "    wire owner_terminal = terminal_fire && owner_active;",
    ),
    "retire_while_armed": (
        "    assign retire_valid = !reset && state_r == HELD;",
        "    assign retire_valid = !reset && (state_r == HELD || state_r == ARMED);",
    ),
}
PROVED = "SAT proof finished - no model found: SUCCESS!"
DISPROVED = "SAT proof finished - model found: FAIL!"
MODEL = "SAT solving finished - model found:"
VERIFY_FAILURE = re.compile(r"ERROR: Called with -verify and proof did fail[!.]?(?=\s|$)")
SOLVER_RESULT = re.compile(r"SAT (?:proof|solving) finished\b")
DIAGNOSTIC = re.compile(r"(?<![\w\\])%?(?:warning|error|fatal)\s*:|^[ \t]*assertion failed\b",
                        re.IGNORECASE | re.MULTILINE)
IMPORT = re.compile(r"^[ \t]*Import proof for assert:[^\n]+$", re.MULTILINE)
ASSERT_CELL = re.compile(r"^  cell \$assert ", re.MULTILINE)
VERSION = re.compile(r"^Yosys ([0-9]+(?:\.[0-9]+)+(?:\+[0-9]+)?)(?: \(git sha1 ([0-9a-f]{7,40})\b)?")


class GateError(RuntimeError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def verdict(transcript, status, *, marker, imports=None, cover=None, mutant=False):
    # Check terminal records, not a substring or a diagnostic saying SAT ran.
    lines = [line.strip() for line in transcript.splitlines()]
    if mutant:
        # Yosys's stderr may interleave the intended error in a model row.
        # Excise exactly that one message, then reject any other diagnostic.
        failures = list(VERIFY_FAILURE.finditer(transcript))
        if (status != 1 or len(failures) != 1 or failures[0].start() < transcript.find(DISPROVED)
                or DIAGNOSTIC.search(VERIFY_FAILURE.sub("", transcript))):
            raise GateError("missing_counterexample_exit", "counterexample requires exactly the -verify failure")
    elif status != 0 or DIAGNOSTIC.search(transcript):
        raise GateError("unexpected_tool_diagnostic", "tool failed or reported a diagnostic")
    records = [line for line in lines if SOLVER_RESULT.match(line)]
    if records != ([marker] if marker else []):
        raise GateError("unexpected_solver_record", "missing or contradictory SAT terminal record")
    if imports is not None and len(IMPORT.findall(transcript)) != imports:
        raise GateError("wrong_assertion_imports", "SAT did not import the required assertion set at every step")
    if cover:
        witness = re.compile(rf"{DEPTH}\s+\\{re.escape(cover)}\s+1\s+1\s+1")
        # Verify a genuine table row at the bounded step, not the forced
        # constraint printed in the SAT setup transcript.
        rows = [line for line in lines if re.match(rf"{DEPTH}\s+\\{re.escape(cover)}(?:\s|$)", line)]
        if len(rows) != 1 or not witness.fullmatch(rows[0]):
            raise GateError("missing_cover_witness", "no concrete step-32 cover bit at decimal/hex/binary one")


def parser_controls():
    name = COVERS[0]
    row = f"    {DEPTH} \\{name} 1 1 1\n"
    trace = MODEL + "\n" + row
    proof = "Import proof for assert: \\test when 1'1.\n" + PROVED + "\n"
    negative = DISPROVED + "\nERROR: Called with -verify and proof did fail!\n"
    verdict(trace, 0, marker=MODEL, cover=name)
    verdict(proof, 0, marker=PROVED, imports=1)
    verdict(negative, 1, marker=DISPROVED, mutant=True)
    interleaved = DISPROVED + "\n    4 \\done_valid ERROR: Called with -verify and proof did fail!\n 1 1 1\n"
    verdict(interleaved, 1, marker=DISPROVED, mutant=True)
    cases = (
        ("", 0, {"marker": PROVED}),
        (PROVED + "\n" + DISPROVED, 0, {"marker": PROVED}),
        (proof, 0, {"marker": PROVED, "imports": 2}),
        (proof + "Warning: unexpected\n", 0, {"marker": PROVED, "imports": 1}),
        (trace.replace(row, ""), 0, {"marker": MODEL, "cover": name}),
        (trace.replace(row, row.replace("32", "31")), 0, {"marker": MODEL, "cover": name}),
        (trace.replace(row, row.replace("1 1 1", "1 1 0")), 0, {"marker": MODEL, "cover": name}),
        (trace + row, 0, {"marker": MODEL, "cover": name}),
        (trace.replace(name, COVERS[1]), 0, {"marker": MODEL, "cover": name}),
        (negative, 0, {"marker": DISPROVED, "mutant": True}),
        (negative + "ERROR: unrelated failure\n", 1, {"marker": DISPROVED, "mutant": True}),
        (interleaved + "    5 \\done_tag ERROR: unrelated failure\n", 1, {"marker": DISPROVED, "mutant": True}),
        (negative + negative, 1, {"marker": DISPROVED, "mutant": True}),
        (DISPROVED + "\n", 1, {"marker": DISPROVED, "mutant": True}),
    )
    for transcript, status, settings in cases:
        try:
            verdict(transcript, status, **settings)
        except GateError:
            continue
        raise GateError("parser_control_failed", "formal parser accepted a negative control")
    return len(cases)


def snapshot(path_map):
    """Hash using explicit logical names, never host tool/checkout paths."""
    return {label: digest(path) for label, path in path_map.items()}


class Gate:
    def __init__(self, args, out, receipt):
        self.args, self.out, self.receipt = args, out, receipt
        self.phase = "preflight"
        self.env = None

    def sample(self, required=ABORT):
        free, used = disk_sample(self.out)
        row = self.receipt["storage"]
        if self.phase == "preflight":
            row["initial_available_bytes"] = free
        row["minimum_sampled_available_bytes"] = min(row.get("minimum_sampled_available_bytes", free), free)
        row["peak_sampled_artifact_bytes"] = max(row.get("peak_sampled_artifact_bytes", used), used)
        row["last_sampled_available_bytes"] = free
        if free < required or used > CAP:
            raise GateError("storage_envelope_exceeded", f"{free} bytes available, {used} bytes allocated")

    def invoke(self, label, argv, cwd, *, limit=MAX_SECONDS, **check):
        self.phase = label
        self.sample()
        deadline = min(self.args.timeout, limit)
        log = self.out / f"{label}.log"
        began = time.monotonic()
        child = None
        try:
            with log.open("wb") as stream:
                child = subprocess.Popen([str(arg) for arg in argv], cwd=cwd, env=self.env, stdout=stream,
                                         stderr=subprocess.STDOUT, start_new_session=True)
                try:
                    while child.poll() is None:
                        self.sample()
                        remaining = deadline - (time.monotonic() - began)
                        if remaining <= 0:
                            raise GateError("tool_timeout", f"exceeded the {deadline}s tool deadline")
                        try:
                            child.wait(timeout=min(remaining, POLL_SECONDS))
                        except subprocess.TimeoutExpired:
                            pass
                    if group_signal(child.pid, 0):
                        raise GateError("live_process_group", "tool children outlived their leader")
                finally:
                    if child.poll() is None or group_signal(child.pid, 0):
                        stop_group(child)
            self.sample()
            if time.monotonic() - began > deadline:
                raise GateError("tool_timeout", f"exceeded the {deadline}s tool deadline")
        finally:
            if log.is_file():
                self.receipt["steps"][label] = {
                    "exit_code": child.returncode if child is not None else None,
                    "log_sha256": digest(log),
                    "seconds": round(time.monotonic() - began, 3), "limit_seconds": deadline,
                }
        transcript = log.read_bytes().decode("utf-8", errors="strict")
        verdict(transcript, child.returncode, marker=check.pop("marker", None), **check)
        return transcript

    def y(self, label, script, cwd, *, slang=False, **check):
        plugin = ["-m", self.plugin] if slang else []
        return self.invoke(label, [self.yosys, "-Q", "-T", *plugin, "-p", script], cwd, **check)

    def elaborate(self, label, path, *, expected=None):
        self.y(f"{label}.elaborate",
               f"read_slang -D SYNTHESIS --top {TOP} {LEAF.name} {HARNESS.name}; prep -top {TOP}; "
               "flatten; memory_map; async2sync; chformal -lower; select -assert-any t:$assert; "
               "opt -fast; check -assert; write_rtlil design.il", path, slang=True, limit=ELAB_SECONDS)
        netlist = path / "design.il"
        assertion_cells = len(ASSERT_CELL.findall(netlist.read_text(encoding="utf-8", errors="strict")))
        if not assertion_cells or (expected is not None and assertion_cells != expected):
            raise GateError("wrong_postopt_assertions", f"unexpected number of lowered assertion cells: {assertion_cells}")
        return netlist, assertion_cells

    def verify(self):
        self.sample(START)
        temp = self.out / "tmp"
        temp.mkdir()
        self.env = dict(os.environ, LC_ALL="C", TMPDIR=str(temp), PYTHONDONTWRITEBYTECODE="1")
        for key in ("YOSYS_DATDIR", "YOSYS_PLUGIN_DIR", "LD_PRELOAD"):
            self.env.pop(key, None)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        self.phase = "inputs"
        self.yosys = executable(self.args.yosys).resolve(strict=True)
        self.plugin = self.args.slang_plugin.resolve(strict=True)
        suite = self.yosys.parent.parent
        expected_plugin = (suite / "share/yosys/plugins/slang.so").resolve(strict=True)
        backend = (suite / "libexec/yosys").resolve(strict=True)
        if self.plugin != expected_plugin or self.yosys == backend:
            raise GateError("unpinned_tool_bundle", "use launcher, backend and slang from the same pinned OSS CAD suite")
        tool_paths = {"yosys_launcher": self.yosys, "yosys_backend": backend, "slang_plugin": self.plugin}
        tools = snapshot(tool_paths)
        source_paths = {path.as_posix(): ROOT / path for path in SOURCES}
        if any(path.resolve(strict=True) != path for path in source_paths.values()):
            raise GateError("unsealed_source_path", "verification inputs must be direct checkout paths")
        sources = snapshot(source_paths)
        self.receipt.update(source_sha256=sources, tool_sha256=tools, rejected_parser_controls=parser_controls())
        version = self.invoke("yosys.version", [self.yosys, "-V"], self.out, limit=VERSION_SECONDS)
        match = VERSION.match(version)
        if match is None:
            raise GateError("unrecognized_tool_version", "unrecognized Yosys version record")
        # Never publish the raw version string or local tool paths.
        self.receipt["yosys"] = {"version": match[1], "git_revision": match[2]}

        self.phase = "snapshots"
        original_bytes = (ROOT / LEAF).read_bytes()
        harness = (ROOT / HARNESS).read_bytes()
        original = original_bytes.decode("utf-8", errors="strict")
        if not original.endswith("\n") or "\r" in original:
            raise GateError("unexpected_source_encoding", "baseline requires LF-terminated RTL")

        def stage(case, leaf):
            path = self.out / case
            path.mkdir()
            (path / LEAF.name).write_bytes(leaf)
            (path / HARNESS.name).write_bytes(harness)
            return path

        case = stage("baseline", original_bytes)
        baseline_paths = {LEAF.as_posix(): case / LEAF.name, HARNESS.as_posix(): case / HARNESS.name}
        if snapshot(baseline_paths) != {label: sources[label] for label in baseline_paths}:
            raise GateError("snapshot_mismatch", "formal snapshot differs from sealed sources")
        netlist, n = self.elaborate("baseline", case, expected=BASE_ASSERTIONS)
        netlist_seal = digest(netlist)

        def read_design(n):
            return f"read_rtlil design.il; select -assert-count {n} t:$assert; "

        proof = f"sat -seq {DEPTH} -set-assumes -prove-asserts -verify -show-ports"
        self.y("baseline.proof", read_design(n) + proof, case, marker=PROVED, imports=n * DEPTH)
        self.receipt["proof"] = {"assertion_cells": n, "assertion_imports": n * DEPTH, "rtlil_sha256": netlist_seal}
        covers = self.receipt["covers"]
        for goal in COVERS:
            self.y(goal, read_design(n) + f"sat -seq {DEPTH} -set-assumes "
                   f"-set-at {DEPTH} {goal} 1 -show {goal}", case, marker=MODEL, cover=goal, limit=COVER_SECONDS)
            covers[goal] = {"step": DEPTH, "observed_bit": 1}
        if digest(netlist) != netlist_seal:
            raise GateError("changed_rtlil", "baseline netlist changed between proof and covers")

        for name, (from_line, to_line) in MUTANTS.items():
            self.phase = f"{name}.snapshot"
            lines = original.splitlines(keepends=True)
            needle = from_line + "\n"
            if lines.count(needle) != 1:
                raise GateError("mutation_anchor_changed", f"{name} requires exactly one causal source line")
            line_index = lines.index(needle)
            lines[line_index] = to_line + "\n"
            changed = "".join(lines)
            mutant = stage(name, changed.encode("utf-8"))
            diff_path = mutant / "mutation.diff"
            diff_path.write_text("".join(difflib.unified_diff(
                original.splitlines(keepends=True), lines, fromfile=f"a/{LEAF.as_posix()}",
                tofile=f"b/{LEAF.as_posix()}")), encoding="utf-8")
            diff_seal, rtl_seal = digest(diff_path), digest(mutant / LEAF.name)
            altered, m = self.elaborate(name, mutant, expected=BASE_ASSERTIONS)
            altered_seal = digest(altered)
            self.y(f"{name}.counterexample", read_design(m) + proof, mutant,
                   marker=DISPROVED, imports=m * DEPTH, mutant=True)
            if (digest(diff_path) != diff_seal or digest(mutant / LEAF.name) != rtl_seal
                    or digest(altered) != altered_seal or rtl_seal == sources[LEAF.as_posix()]):
                raise GateError("changed_mutation_artifact", "mutation receipt changed during its proof")
            self.receipt["negative_controls"][name] = {
                "outcome": "expected_counterexample", "source_line": line_index + 1,
                "assertion_cells": m, "assertion_imports": m * DEPTH, "mutated_rtl_sha256": rtl_seal,
                "diff_sha256": diff_seal, "rtlil_sha256": altered_seal,
            }
            if digest(mutant / HARNESS.name) != sources[HARNESS.as_posix()]:
                raise GateError("changed_harness_snapshot", "mutation did not use the original formal harness")

        self.phase = "postflight"
        self.sample()
        if (snapshot(source_paths) != sources or snapshot(tool_paths) != tools
                or snapshot(baseline_paths) != {label: sources[label] for label in baseline_paths}
                or digest(netlist) != netlist_seal):
            raise GateError("changed_sealed_inputs", "source, tool or baseline artifact changed during the gate")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="New or empty evidence directory outside the checkout")
    parser.add_argument("--yosys", required=True, help="Pinned OSS CAD suite bin/yosys launcher")
    parser.add_argument("--slang-plugin", required=True, type=Path, help="Slang plugin in that same suite")
    parser.add_argument("--timeout", type=int, default=MAX_SECONDS, help=f"Seconds per Yosys process (max {MAX_SECONDS})")
    args = parser.parse_args()
    out = args.out_dir.resolve()
    if out.is_relative_to(ROOT) or not 0 < args.timeout <= MAX_SECONDS:
        parser.error("requires an out-of-tree --out-dir and a bounded positive --timeout")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        parser.error("--out-dir must be empty")
    receipt = {
        "schema_version": 1,
        "scope": "bounded DXA completion receiver leaf; symbolic events, startup reset, no stock or device path",
        "geometry": {"cta_counts": [1, 3], "tag_bits": 2, "lmem_address_bits": 2},
        "depth": DEPTH,
        "basis": "lowered harness assertions; no liveness, full-width equivalence or generic synthesis claim",
        "steps": {}, "covers": {}, "negative_controls": {},
        "coverage_notes": {
            "cover_stale_then_success": "foreign traffic may coincide with the owned terminal",
            "cover_simultaneous": "same-owner arm and terminal; the arm need not otherwise be valid",
        },
        "storage": {
            "free_floor_bytes": FLOOR, "required_initial_free_bytes": START, "sampled_abort_bytes": ABORT,
            "artifact_cap_bytes": CAP, "sample_interval_seconds": POLL_SECONDS,
        },
        "tool_timeout_seconds": args.timeout,
    }
    gate = Gate(args, out, receipt)
    try:
        gate.verify()
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        receipt.update(outcome="fail", failure={
            "phase": gate.phase, "code": error.code if isinstance(error, GateError) else "io_or_tool_setup_failure",
        })
        print(f"{gate.phase}: {error}", file=sys.stderr)
    else:
        receipt["outcome"] = "pass"
    (out / "summary.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(f"DXA completion receiver bounded formal {receipt['outcome'].upper()}: summary.json")
    return int(receipt["outcome"] != "pass")


if __name__ == "__main__":
    sys.exit(main())
